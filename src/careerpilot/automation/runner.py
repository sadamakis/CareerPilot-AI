"""Carries applications through a real browser, from an evaluated job to a recorded result.

The runner never decides whether something may be sent. `policy.py` does, through
`request_authorization`, `start_attempt` and `begin_submission`.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import Browser, Frame, Locator, Page, Playwright, sync_playwright
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from careerpilot import modes
from careerpilot.ai import Interpreter, drop_ai_answers, make_interpreter
from careerpilot.ai_providers import Provider
from careerpilot.answers import JobContext
from careerpilot.attempts import (
    Failure,
    SubmissionBlocked,
    begin_submission,
    finish_attempt,
    record_step,
    record_validation,
    recover_interrupted,
    retry_problem,
    start_attempt,
)
from careerpilot.automation.documents import get_document
from careerpilot.automation.forms import (
    CannotFill,
    Plan,
    differences,
    expected_values,
    fill_fields,
    form_errors,
    list_options,
    next_page,
    plan_answers,
    read_form,
)
from careerpilot.db import Application, ApplicationPackage, Fact, Job, utcnow
from careerpilot.history import find_duplicates
from careerpilot.packages import (
    NOT_APPROVED,
    PackageContent,
    accepts,
    application_url,
    content_of,
    latest_package,
)
from careerpilot.policy import FormField, FormReport
from careerpilot.safety import stop_problem
from careerpilot.workflow import (
    AGENT,
    InvalidTransition,
    check,
    prepare_package,
    request_authorization,
    shortlist,
)
from careerpilot.workspace import CandidateWorkspace

TIMEOUT_MS = 15_000


@dataclass(frozen=True)
class Site:
    """What the runner must know about an application platform."""

    platform: str
    # The browser may contact these hosts and no others.
    hosts: frozenset[str]
    # Shown only when the site has received the application.
    confirmation: str
    # Shown only when the site has refused the application.
    rejection: str
    # Where the site's forms send files while they are being filled in. Only for that.
    upload_hosts: frozenset[str] = frozenset()
    # Addresses that store a page of the form without submitting the application.
    draft_path: str | None = None


# Phase B: the local test website only. Real platforms are added after they have been assessed.
TEST_SITE = Site(
    platform="testsite",
    hosts=frozenset({"127.0.0.1"}),
    confirmation="[data-application-reference]",
    rejection="[data-application-rejected]",
    upload_hosts=frozenset({"127.0.0.2"}),
    draft_path=r"^/jobs/\d+/save/\d+/\d+$",
)
SITES = {TEST_SITE.platform: TEST_SITE}


class StopAttempt(Exception):
    def __init__(self, failure: Failure, detail: str):
        super().__init__(detail)
        self.failure, self.detail = failure, detail


@dataclass
class Result:
    application_id: int
    title: str
    state: str
    detail: str = ""


Observer = Callable[[str, Page], None]


# --- Browser ----------------------------------------------------------------------------


LOCAL_ONLY = frozenset({"127.0.0.1"})


def _launch(
    playwright: Playwright, *, visible: bool = False, hosts: frozenset[str] = LOCAL_ONLY
) -> Browser:
    """Use a browser that is already installed, so nothing has to be downloaded.

    The browser process itself can look up no host except these. That also covers its own
    background traffic, which page rules do not see.
    """
    modes.require_hosts(hosts)
    rules = ", ".join(["MAP * ~NOTFOUND", *(f"EXCLUDE {host}" for host in sorted(hosts))])
    arguments = [f"--host-resolver-rules={rules}"]
    if all(host.startswith("127.") for host in hosts):
        arguments.append("--no-proxy-server")
    launch = partial(playwright.chromium.launch, headless=not visible, args=arguments)
    if chosen := os.environ.get("CAREERPILOT_BROWSER"):
        return launch(channel=None if chosen == "chromium" else chosen)
    try:
        return launch(channel="chrome")
    except PlaywrightError:
        return launch(channel="msedge")


@contextmanager
def _open_page(
    site: Site,
    timeout: int,
    *,
    visible: bool = False,
    rehearsal: bool = False,
    save_drafts: bool = False,
) -> Iterator[Page]:
    """A fresh browser that can only reach this site.

    In a rehearsal it can also only read: sending data or leaving the form is blocked, so the form
    can be filled in to discover later questions before anything has been approved. The exception
    is storing a page as a draft, if the candidate allows it.

    Submitting a form is always blocked here. Only `_send_only_once` can do that.
    """
    opened = False

    def only_this_site(route) -> None:
        request, address = route.request, urlsplit(route.request.url)
        sends = request.method not in ("GET", "HEAD", "OPTIONS")
        if address.hostname in site.upload_hosts:
            uploads = request.resource_type in ("fetch", "xhr") and request.method in (
                "OPTIONS", "POST", "PUT",
            )  # fmt: skip
            return route.continue_() if uploads and not rehearsal else route.abort()
        if address.hostname not in site.hosts:
            return route.abort()
        leaves = request.is_navigation_request()
        if sends and site.draft_path and re.search(site.draft_path, address.path):
            return route.continue_() if save_drafts else route.abort("aborted")
        if sends and leaves:
            return route.abort("aborted")
        if rehearsal and opened and (sends or leaves):
            return route.abort("aborted")
        return route.continue_()

    def loaded(_) -> None:
        nonlocal opened
        opened = True

    with sync_playwright() as playwright:
        hosts = site.hosts | site.upload_hosts
        browser = _launch(playwright, visible=visible, hosts=hosts)
        try:
            context = browser.new_context(service_workers="block", accept_downloads=False)
            context.set_default_timeout(timeout)
            context.route("**/*", only_this_site)
            page = context.new_page()
            page.on("load", loaded)
            yield page
        finally:
            with suppress(PlaywrightError):
                browser.close()


def _send_only_once(page: Page, site: Site) -> None:
    """Take over sending, because browsers repeat a POST themselves if the connection drops.

    One click could otherwise submit two applications. Each address is sent to once, without
    retries, and any repetition is refused.
    """
    sent = set()

    def handle(route) -> None:
        request = route.request
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return route.fallback()
        if urlsplit(request.url).hostname not in site.hosts or request.url in sent:
            return route.abort()
        sent.add(request.url)
        try:
            response = route.fetch(max_retries=0, max_redirects=0)
            target = urljoin(request.url, response.headers.get("location", ""))
            # 307 and 308 ask for the form to be sent again, possibly somewhere else.
            if response.status in (307, 308) or urlsplit(target).hostname not in site.hosts:
                return route.abort()
            route.fulfill(response=response)
        except PlaywrightError:
            with suppress(PlaywrightError):
                route.abort()

    page.route("**/*", handle)


def _windows(page: Page, site: Site) -> list[Frame]:
    """The page itself and pages of this site embedded in it."""
    return [
        frame
        for frame in page.frames
        if frame == page.main_frame or urlsplit(frame.url).hostname in site.hosts
    ]


def _find_form(page: Page, site: Site) -> tuple[FormReport, Frame]:
    """The application form is the largest one, wherever it is."""
    forms = [(read_form(frame), frame) for frame in _windows(page, site)]
    form, frame = max(forms, key=lambda f: len(f[0].fields) + len(f[0].unsupported_fields) / 100)
    # A check on the surrounding page counts as well.
    for level in ("invisible", "challenge"):
        if any(f.human_verification == level for f, _ in forms):
            form.human_verification = level
            break
    return form, frame


def _load_form(page: Page, site: Site, url: str) -> tuple[FormReport, Frame]:
    if urlsplit(url).hostname not in site.hosts:
        raise StopAttempt(Failure.UNSUPPORTED_FORM, "The link is not on the expected website")
    response = page.goto(url, wait_until="load")
    status = response.status if response else 0
    if status >= 500 or status == 429:
        raise StopAttempt(Failure.SITE_UNAVAILABLE, f"The site answered HTTP {status}")
    if status >= 400:
        raise StopAttempt(Failure.UNSUPPORTED_FORM, f"The form is not available (HTTP {status})")
    form, frame = _find_form(page, site)
    for address in filter(None, (page.url, form.action)):
        if urlsplit(address).hostname not in site.hosts:
            raise StopAttempt(Failure.UNSUPPORTED_FORM, "The form belongs to another website")
    return form, frame


def _failure_of(error: PlaywrightError) -> Failure:
    if isinstance(error, PlaywrightTimeout):
        return Failure.TIMEOUT
    if "net::ERR_" in str(error):
        return Failure.SITE_UNAVAILABLE
    return Failure.BROWSER_CRASH


def _first_line(error: Exception) -> str:
    # Later lines can repeat what was typed into the form.
    return (str(error).splitlines() or [type(error).__name__])[0][:200]


# --- One application --------------------------------------------------------------------


MAX_PAGES = 12
MAX_ROUNDS = 12  # How often answering a page may reveal more questions on it.


def _plan_fields(
    ws: CandidateWorkspace,
    page: Frame,
    fields: list[FormField],
    job: Job,
    facts: list[Fact],
    interpret: Interpreter | None,
) -> Plan:
    """Decide the answers for these fields, and which documents to attach."""
    for item in fields:
        if item.kind == "lookup" and not item.options:
            item.options = list_options(page, item)
    context = JobContext(job.company or "", job.location or "")
    plan = plan_answers(FormReport(fields=fields), facts, context, interpret)
    by_name = {f.name: f for f in plan.form.fields}
    for name, kind in plan.uploads.items():
        document = get_document(ws, kind, job, name)
        if document is None:
            # Optional: stays empty. Required: the candidate has to approve one first.
            if by_name[name].required:
                plan.form.unanswered_questions.append(f"{by_name[name].label} {NOT_APPROVED}")
        elif accepts(by_name[name], document.filename):
            plan.documents.append(document)
        elif by_name[name].required:
            plan.form.unanswered_questions.append(
                f"{by_name[name].label} (accepts {by_name[name].accept})"
            )
    ws.session.commit()  # New documents. Nobody else can write until they are saved.
    return plan


def _rehearse_page(
    ws: CandidateWorkspace,
    page: Frame,
    form: FormReport,
    job: Job,
    facts: list[Fact],
    interpret: Interpreter | None,
) -> tuple[Plan, FormReport]:
    """Fill in one page, following any questions that appear because of the answers."""
    parts: list[Plan] = []
    known: set[str] = set()
    for _ in range(MAX_ROUNDS):
        new = [f for f in form.fields if f.name not in known]
        if not new:
            break
        part = _plan_fields(ws, page, new, job, facts, interpret)
        values, documents = expected_values(part), {d.field: d for d in part.documents}
        for item in part.form.fields:
            try:
                picked = fill_fields(page, ws, [item], values, documents)
            except CannotFill:
                part.answers = [a for a in part.answers if a.field != item.name]
                part.form.unanswered_questions.append(item.label)
                continue
            for answer in part.answers:
                # Approve the entry that will really be chosen.
                answer.answer = picked.get(answer.field, answer.answer)
        parts.append(part)
        known |= {f.name for f in new}
        form = read_form(page)

    shown = {f.name for f in form.fields}
    whole = Plan(FormReport(unsupported_fields=form.unsupported_fields))
    for part in parts:
        labels = {f.label for f in part.form.fields if f.name in shown}
        whole.form.fields += [f for f in part.form.fields if f.name in shown]
        whole.form.unanswered_questions += [
            q
            for q in part.form.unanswered_questions
            if q in labels or "(accepts" in q or q.endswith(NOT_APPROVED)
        ]
        whole.form.declarations += [d for d in part.form.declarations if d in labels]
        whole.answers += [a for a in part.answers if a.field in shown]
        whole.declarations += [d for d in part.declarations if d.field in shown]
        whole.documents += [d for d in part.documents if d.field in shown]
    return whole, form


def _may_save_drafts(ws: CandidateWorkspace, application: Application) -> bool:
    """May earlier pages be stored on the site to read the later ones, before approval?

    Only if the candidate allows it and everything except the unread form already speaks for
    applying. Otherwise the employer could receive details for an application that is never sent.
    """
    rules = ws.profile.authorization
    if rules.mode != "auto" or not rules.allow_saving_drafts:
        return False
    return {p.category for p in check(ws, application, None).problems} <= {"form", "package"}


def prepare(
    ws: CandidateWorkspace,
    application_id: int,
    site: Site,
    timeout: int = TIMEOUT_MS,
    provider: Provider | None = None,
) -> ApplicationPackage:
    """Rehearse the whole form, page by page, and freeze the result. Sends nothing."""
    application = ws.get(Application, application_id)
    job = ws.get(Job, application.job_id)
    facts = ws.facts("verified")
    interpret = make_interpreter(ws, provider, facts, job)
    drafts = site.draft_path is not None and _may_save_drafts(ws, application)
    # The browser takes seconds, and an unsaved change would keep everyone else from writing.
    ws.session.commit()
    with _open_page(site, timeout, rehearsal=True, save_drafts=drafts) as page:
        form, frame = _load_form(page, site, application_url(job) or "")
        whole = Plan(form.model_copy(update={"fields": [], "unsupported_fields": []}))
        hidden: dict[str, str] = {}
        for _ in range(MAX_PAGES):
            if form.requires_account:
                whole.form.requires_account = True
                break
            if not form.fields and form.unsupported_fields:
                whole.form.unsupported_fields += form.unsupported_fields
                break
            part, form = _rehearse_page(ws, frame, form, job, facts, interpret)
            earlier = {f.name for f in whole.form.fields}
            whole.form.unsupported_fields += [
                f"Name used on two pages: {f.label}" for f in part.form.fields if f.name in earlier
            ]
            hidden |= form.hidden_required
            if form.human_verification != "none":
                whole.form.human_verification = form.human_verification
            whole.answers += part.answers
            whole.declarations += part.declarations
            whole.documents += part.documents
            for name in ("fields", "unsupported_fields", "unanswered_questions", "declarations"):
                getattr(whole.form, name).extend(getattr(part.form, name))
            if form.last_page:
                break
            if not form.has_next:
                whole.form.unsupported_fields.append("No single button to continue or submit")
                break
            form = next_page(frame, form, timeout)
            if form is None:
                whole.form.incomplete = True
                break
        else:
            whole.form.incomplete = True
    seen = {f.name for f in whole.form.fields}
    if not whole.form.incomplete:
        whole.form.unsupported_fields += [
            f"Hidden required field: {label}" for name, label in hidden.items() if name not in seen
        ]
    whole.answers = drop_ai_answers(whole.form, whole.answers)
    # Only what matters for approval; the rest describes a moment in the browser.
    final = whole.form.model_copy(
        update={"hidden_required": {}, "last_page": True, "has_next": False}
    )
    return prepare_package(
        ws,
        application.id,
        documents=whole.documents,
        answers=whole.answers,
        declarations=whole.declarations,
        form=final,
        inspected=True,
    )


def _same_question(now: FormField, approved: FormField) -> bool:
    if now.kind == "lookup":  # Its options are only known after opening it.
        now = now.model_copy(update={"options": approved.options})
    return now == approved


def _fill_approved(
    ws: CandidateWorkspace,
    page: Frame,
    form: FormReport,
    content: PackageContent,
    timeout: int,
    verify: Callable[[FormReport], None],
) -> FormReport:
    """Fill in every page with exactly what was approved. Stops at anything unexpected.

    `verify` is called on earlier pages that ask for human verification.
    """
    approved = {f.name: f for f in content.form.fields}
    values, documents = expected_values(content), {d.field: d for d in content.documents}
    done: set[str] = set()
    for _ in range(MAX_PAGES):
        on_page: set[str] = set()
        for _ in range(MAX_ROUNDS):
            new = [f for f in form.fields if f.name not in on_page]
            if not new:
                break
            unknown = [f for f in new if f.name not in approved]
            if unknown or not all(_same_question(f, approved[f.name]) for f in new):
                raise StopAttempt(Failure.NEW_QUESTION, "The form changed after it was approved")
            fill_fields(page, ws, [approved[f.name] for f in new], values, documents)
            on_page |= {f.name for f in new}
            form = read_form(page)
        if form.unsupported_fields:
            raise StopAttempt(Failure.NEW_QUESTION, "The form changed after it was approved")
        done |= on_page
        _check_page(page, values, [approved[n] for n in on_page])
        if form.last_page:
            if done != set(approved):
                raise StopAttempt(Failure.NEW_QUESTION, "The form changed after it was approved")
            return form
        verify(form)
        following = next_page(page, form, timeout) if form.has_next else None
        if following is None:
            raise StopAttempt(Failure.UNSUPPORTED_FORM, "The form does not go to its next page")
        form = following
    raise StopAttempt(Failure.UNSUPPORTED_FORM, "The form has too many pages")


def _check_page(page: Frame, values: dict, fields: list[FormField], *, final: bool = False) -> None:
    uploads, others = form_errors(page)
    if uploads:
        raise StopAttempt(Failure.UPLOAD_REJECTED, f"Refused: {', '.join(uploads)}")
    if others:
        detail = f"The form reports: {'; '.join(others)[:200]}"
        raise StopAttempt(Failure.UNSUPPORTED_FORM, detail)
    if wrong := differences(page, values, fields, everything=final):
        raise StopAttempt(Failure.UNSUPPORTED_FORM, f"Not as approved: {', '.join(wrong)[:200]}")


# Filled in by the common verification services once a person has passed the check.
_VERIFIED = """() => ['g-recaptcha-response', 'h-captcha-response', 'cf-turnstile-response']
  .some(name => [...document.getElementsByName(name)].some(e => e.value))"""


def _wait_for_person(page: Page, site: Site, step: Callable, limit: float) -> None:
    """Pause until a person has completed the verification in the open browser window."""
    step("waiting_for_human", page)
    started = reported = time.monotonic()
    while not any(frame.evaluate(_VERIFIED) for frame in _windows(page, site)):
        now = time.monotonic()
        if now - started > limit:
            raise StopAttempt(Failure.CAPTCHA, "Nobody completed the human verification in time")
        if now - reported > 30:
            step("waiting_for_human", page)
            reported = now
        page.wait_for_timeout(300)


def execute(
    ws: CandidateWorkspace,
    application_id: int,
    site: Site,
    *,
    timeout: int = TIMEOUT_MS,
    observe: Observer | None = None,
    attended: bool = False,
    visible: bool | None = None,
    wait_for_person: float = 600,
) -> Application:
    """Fill in and submit an authorized application, once.

    With `attended`, a person is at the computer. If the site asks for human verification, the
    browser waits for them to complete it, then every rule is checked again before sending.
    Without, the application is put aside as `needs_verification`.
    """
    attempt = start_attempt(ws, application_id, context={"platform": site.platform})
    application = ws.get(Application, application_id)
    content = content_of(ws.get(ApplicationPackage, attempt.package_id))

    def stop_if_told_to() -> None:
        if reason := stop_problem(ws):
            raise StopAttempt(Failure.STOPPED, reason)

    def step(name: str, page: Page, **context) -> None:
        record_step(ws, attempt.id, name, context)
        if observe:
            observe(name, page)
        stop_if_told_to()

    def verify(form: FormReport) -> None:
        """Let a person pass the site's check, if this page has one."""
        stop_if_told_to()  # The next page may be stored on the site.
        if form.human_verification == "none":
            return
        if form.human_verification != content.form.human_verification:
            raise StopAttempt(Failure.NEW_QUESTION, "The form changed after it was approved")
        if not attended:
            raise StopAttempt(Failure.CAPTCHA, "Waiting for a person to verify")
        _wait_for_person(page, site, step, wait_for_person)
        record_step(ws, attempt.id, "verified_by_person", {"person": True})

    try:
        with _open_page(
            site,
            timeout,
            visible=attended if visible is None else visible,
            save_drafts=ws.profile.authorization.allow_saving_drafts,
        ) as page:
            form, frame = _load_form(page, site, content.application_url)
            step("opened", page)
            if form.requires_account:
                raise StopAttempt(Failure.LOGIN_REQUIRED, "The site asks for a login")
            form = _fill_approved(ws, frame, form, content, timeout, verify)
            step("filled", page)
            values, fields = expected_values(content), content.form.fields
            _check_page(frame, values, fields, final=True)
            folder = ws.documents_dir / "attempts"
            folder.mkdir(parents=True, exist_ok=True)
            picture = folder / f"{attempt.id}.png"
            page.screenshot(path=picture, full_page=True)
            step("verified", page, screenshot=str(picture))

            verify(form)
            # Last look at the form itself, as late as possible.
            _check_page(frame, values, fields, final=True)
            record_validation(ws, attempt.id)

            _send_only_once(page, site)
            # Reaching this point means that verify() returned on every page that has a check.
            begin_submission(ws, attempt.id, verified_human=True)
            # From here on, every ending except a clear answer from the site is "unknown".
            if observe:
                observe("submitting", page)
            frame.locator("[data-cp-form] [data-cp-submit]").click()
            _record_answer(ws, attempt.id, page, site, timeout)
    except SubmissionBlocked:
        pass  # Already recorded, with the reasons.
    except StopAttempt as stop:
        finish_attempt(ws, attempt.id, failure=stop.failure, detail=stop.detail)
    except CannotFill as problem:
        finish_attempt(ws, attempt.id, failure=Failure.UNSUPPORTED_FORM, detail=str(problem))
    except PlaywrightError as error:
        finish_attempt(ws, attempt.id, failure=_failure_of(error), detail=_first_line(error))
    except BaseException as error:
        with suppress(InvalidTransition):
            finish_attempt(ws, attempt.id, failure=Failure.INTERRUPTED, detail=type(error).__name__)
        raise
    ws.session.refresh(application)
    return application


def _shown(page: Page, site: Site, selector: str) -> list[Locator]:
    """Where this is visible, on the page or in an embedded one."""
    found = [frame.locator(selector).first for frame in _windows(page, site)]
    return [item for item in found if item.is_visible()]


def _record_answer(
    ws: CandidateWorkspace, attempt_id: int, page: Page, site: Site, timeout: int
) -> None:
    accepted: list[Locator] = []
    refused: list[Locator] = []
    end = time.monotonic() + timeout / 1000
    while not (accepted or refused):
        if time.monotonic() > end:
            finish_attempt(
                ws, attempt_id, failure=Failure.TIMEOUT, detail="No confirmation appeared"
            )
            return
        page.wait_for_timeout(100)
        try:
            accepted = _shown(page, site, site.confirmation)
            refused = _shown(page, site, site.rejection)
        except PlaywrightError as error:
            if not re.search(r"context was destroyed|navigat|detached", str(error)):
                raise
    if accepted and not refused:
        text = " ".join(accepted[0].inner_text().split())[:300]
        finish_attempt(ws, attempt_id, confirmation=text or "Confirmed by the site")
    elif refused and not accepted:
        detail = " ".join(refused[0].inner_text().split())[:300]
        finish_attempt(ws, attempt_id, failure=Failure.REJECTED_BY_SITE, detail=detail)
    else:
        finish_attempt(ws, attempt_id, detail="The site's answer was contradictory")


# --- Everything that is ready -----------------------------------------------------------


def _shortlist_matches(ws: CandidateWorkspace, sites: dict[str, Site]) -> None:
    rules = ws.profile.authorization
    for job in ws.jobs():
        suitable = (
            job.platform in sites
            and job.application is None
            and job.evaluation is not None
            and job.evaluation.recommendation != "reject"
            and job.evaluation.score >= rules.minimum_score
        )
        if suitable and not find_duplicates(ws, job).same:
            shortlist(ws, job.id, AGENT)


def _must_be_prepared_again(package: ApplicationPackage) -> bool:
    """It was not tried in the real form, or it contains a date that is no longer today."""
    content, today = content_of(package), datetime.now()
    return content.provenance != "inspected" or any(
        a.date_format and today.strftime(a.date_format) != a.answer for a in content.answers
    )


def _process(
    ws: CandidateWorkspace,
    application: Application,
    site: Site,
    timeout: int,
    provider: Provider | None,
    **options,
) -> str:
    """Returns an explanation if the application did not get as far as an attempt."""
    package = latest_package(ws, application.id)
    if application.state == "failed":
        if problem := retry_problem(ws, application, package, utcnow()):
            return problem
    if application.state == "shortlisted" or _must_be_prepared_again(package):
        prepare(ws, application.id, site, timeout, provider)
        decision = request_authorization(ws, application.id)
        ws.session.commit()
        if decision.outcome != "authorized":
            return "; ".join(decision.reasons)
    execute(ws, application.id, site, timeout=timeout, **options)
    if application.state == "needs_verification":
        return "Ready except for human verification. Use --attended to complete it."
    return ""


def run(
    ws: CandidateWorkspace,
    *,
    sites: dict[str, Site] = SITES,
    timeout: int = TIMEOUT_MS,
    observe: Observer | None = None,
    attended: bool = False,
    provider: Provider | None = None,
    **options,
) -> list[Result]:
    """Take every ready application as far as the candidate's rules allow.

    With `attended`, also resume those that wait for a person to pass a verification.
    """
    recover_interrupted(ws)
    if ws.profile.authorization.mode == "off" or stop_problem(ws):
        return []
    _shortlist_matches(ws, sites)
    ws.session.commit()
    results = []
    states = ["shortlisted", "authorized", "failed"]
    if attended:
        states.append("needs_verification")
    ready = ws.query(Application).where(Application.state.in_(states))
    found = ws.session.scalars(ready.order_by(Application.id))
    pairs = [(application, ws.get(Job, application.job_id)) for application in found]
    # Best first, because a daily or employer limit may stop the rest.
    pairs.sort(key=lambda p: -(p[1].evaluation.score if p[1].evaluation else 0))
    for application, job in pairs:
        if job.platform not in sites:
            continue
        if stop_problem(ws):
            break
        try:
            detail = _process(
                ws, application, sites[job.platform], timeout, provider,
                observe=observe, attended=attended, **options,
            )  # fmt: skip
        except StopAttempt as stop:
            detail = stop.detail  # The form could not be read. Nothing was started.
        except PlaywrightError as error:
            ws.session.rollback()
            detail = _first_line(error)
        except (SubmissionBlocked, InvalidTransition) as error:
            ws.session.rollback()
            detail = str(error)
        ws.session.refresh(application)
        results.append(Result(application.id, job.title, application.state, detail))
    return results
