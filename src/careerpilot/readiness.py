"""How close is each application to being submitted without help, and what is in the way?

Generic definitions, calculated separately for each candidate. The central figure is the Autonomous
Application Readiness Rate:

    AARR = eligible applications ready for autonomous submission / eligible applications evaluated

An application is ready only if every condition is shown to hold. Anything unknown counts against
it. The reasons come from the same rules that decide about real submissions (policy.py), so these
figures cannot disagree with what the agent would do.

Assisted readiness is separate: could the candidate submit it now with a complete kit? What a
website allows software to do, or what the browser cannot handle, does not matter for that.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from datetime import timedelta
from enum import StrEnum

import httpx
from sqlalchemy import select

from careerpilot import modes
from careerpilot.ai import pending
from careerpilot.answers import JobContext, OpenQuestion, categorize, plain_words
from careerpilot.automation.forms import plan_answers
from careerpilot.db import (
    Application,
    ApplicationAttempt,
    Job,
    JobDocument,
    ReadinessRecord,
    ReadinessSnapshot,
    Submission,
    utcnow,
)
from careerpilot.history import find_duplicates
from careerpilot.kit import missing_answers
from careerpilot.packages import NOT_APPROVED, application_url, content_of, latest_package
from careerpilot.policy import FormReport, Problem
from careerpilot.routes import authorized_routes, confirmed_invitation
from careerpilot.safety import stop_problem
from careerpilot.schemas import EvaluationResult, Importance, Match, Model
from careerpilot.sites import SIMULATED, registry_text
from careerpilot.sources.feeds import GreenhouseBoard
from careerpilot.versions import chosen_resume, usable_document
from careerpilot.workflow import review
from careerpilot.workspace import CandidateWorkspace, digest

FORM_LIFETIME = timedelta(days=7)
# States in which there is still something to submit.
OPEN_STATES = {None, "shortlisted", "exception", "authorized", "failed", "needs_verification"}


class Status(StrEnum):
    EXECUTABLE = "Ready for autonomous submission"
    TO_PREPARE = "Ready to prepare"
    VERIFICATION = "Needs human verification"
    INFORMATION = "Needs the candidate"
    UNSUPPORTED = "Technically unsupported"
    PERMISSION = "Website permission not confirmed"
    MODE = "Stopped by the execution mode"
    STOPPED = "Automation is stopped or paused"
    NOT_ASSESSED = "Form not read yet"


# The first category present decides the status: what must be solved before anything else matters.
_STATUS_ORDER = (
    ("unsupported", Status.UNSUPPORTED),
    ("information", Status.INFORMATION),
    ("eligibility", Status.INFORMATION),
    ("duplicate", Status.INFORMATION),
    ("declaration", Status.INFORMATION),
    ("authorization", Status.INFORMATION),
    ("limit", Status.INFORMATION),
    ("form", Status.NOT_ASSESSED),
    ("permission", Status.PERMISSION),
    ("mode", Status.MODE),
    ("stopped", Status.STOPPED),
    ("verification", Status.VERIFICATION),
    ("package", Status.TO_PREPARE),
)
CATEGORY_NAMES = {
    "eligibility": "Eligibility not confirmed",
    "information": "Question without a confirmed answer",
    "declaration": "Declaration not approved",
    "authorization": "Candidate's rules do not allow it",
    "duplicate": "Possible duplicate",
    "unsupported": "Not supported technically",
    "verification": "Human verification or login",
    "permission": "Website permission not confirmed",
    "limit": "Employer's application limit reached",
    "mode": "Execution mode does not allow it",
    "stopped": "Automation is stopped or paused",
    "form": "Form not read yet",
    "package": "Package not prepared",
}
# CareerPilot can deal with these by itself.
_NO_CANDIDATE = {"form", "package", "mode"}
# What stands in the way, in three groups. An application can be in several.
_INFORMATION = {"information", "declaration"}
_TECHNOLOGY = {"unsupported"}
_PLATFORM = {"permission", "verification"}
# Raise this when the calculation changes, so that stored results are not reused.
_CALCULATION = 5


class Readiness(Model):
    status: Status
    ready_to_prepare: bool
    ready_to_submit: bool
    # The candidate could submit it now with a complete kit.
    assisted_ready: bool = False
    # Ways to send it that the platform or the employer clearly permits.
    routes: list[str] = []
    blockers: list[Problem]
    # "page": the real form was read. "published": only the questions are known.
    form_source: str | None = None
    required_questions: int = 0
    answered_questions: int = 0
    required_fields: int = 0
    fillable_fields: int = 0
    open_questions: list[dict] = []

    @property
    def needs_candidate(self) -> bool:
        return any(b.category not in _NO_CANDIDATE for b in self.blockers)


# --- One application --------------------------------------------------------------------


def exclusion(ws: CandidateWorkspace, job: Job) -> str | None:
    """Why this job is not an eligible application, or None if it is."""
    state = job.application.state if job.application else None
    if state == "handed_over":
        return "Handed over to the candidate"
    if state not in OPEN_STATES:
        return "Already applied or closed"
    if not job.description_complete or job.evaluation is None:
        return "Not evaluated yet"
    result = EvaluationResult.model_validate(job.evaluation.result)
    if result.blockers:
        return "Does not fit the candidate's preferences"
    mandatory = [r for r in result.requirements if r.importance is Importance.MANDATORY]
    if any(r.match is Match.MISSING for r in mandatory):
        return "A mandatory requirement is not met"
    if result.score < ws.profile.authorization.minimum_score:
        return "Score below the candidate's minimum"
    if find_duplicates(ws, job, job.application).same:
        return "Already applied or closed"
    return None


def assess(ws: CandidateWorkspace, job: Job, published: FormReport | None) -> Readiness:
    """Check every condition for an eligible job."""
    package = latest_package(ws, job.application.id) if job.application else None
    content = content_of(package) if package else None
    read = content.form if content and content.provenance == "inspected" else None
    known = published or (content.form if content else None)
    form, source = (read, "page") if read else (known, "published" if known else None)

    blockers: list[Problem] = []
    counts = {}
    if form is not None:
        context = JobContext(job.company or "", job.location or "")
        fields_only = FormReport(fields=form.fields, unsupported_fields=form.unsupported_fields)
        plan = plan_answers(fields_only, ws.facts("verified"), context)
        required = [f for f in form.fields if f.required]
        declared = {d.field for d in plan.declarations}
        questions = [f for f in required if f.kind != "file" and f.name not in declared]
        unanswered = plan.form.unanswered_questions
        by_name = {f.name: f for f in form.fields}
        unanswered += [
            f"{by_name[name].label} {NOT_APPROVED}"
            for name, kind in plan.uploads.items()
            if by_name[name].required and usable_document(ws, kind, job) is None
        ]
        if read:
            # Known only from trying it in the browser: no matching entry, or a refused file type.
            retry = {f.label for f in form.fields if f.kind != "lookup"}
            unanswered += [
                q for q in read.unanswered_questions
                if q not in {*retry, *unanswered} and not q.endswith(NOT_APPROVED)
            ]  # fmt: skip
            if ws.profile.authorization.allow_ai_matched_answers:
                by_ai = {a.question for a in content.answers if a.source == "ai"}
                unanswered = [q for q in unanswered if q not in by_ai]
        open_labels = set(unanswered)
        still_open = [f for f in questions if f.label in open_labels]
        unsupported = len(form.unsupported_fields)
        counts = {
            "required_questions": len(questions) + unsupported,
            "answered_questions": len(questions) - len(still_open),
            "required_fields": len(required) + unsupported,
            "fillable_fields": len(required),
            "open_questions": [{"label": f.label, "options": f.options} for f in still_open],
        }
        # Judge what could be answered now, not what was open when the package was made.
        form = form.model_copy(
            update={
                "unanswered_questions": unanswered,
                "declarations": plan.form.declarations,
            }
        )

    decision = review(ws, job, job.application, package, form)
    blockers += decision.problems
    if form is not None and form.human_verification == "challenge":
        blockers.append(
            Problem(category="verification", text="A person must pass the site's verification")
        )
    result = EvaluationResult.model_validate(job.evaluation.result)
    if not any(b.category == "eligibility" for b in blockers):
        # The candidate may accept unclear requirements, but that does not make them satisfied.
        unclear = [
            r
            for r in result.requirements
            if r.importance is Importance.MANDATORY and r.match is not Match.MET
        ]
        if unclear:
            text = f"{len(unclear)} mandatory requirement(s) accepted without confirmation"
            blockers.append(Problem(category="eligibility", text=text))
    if decision.outcome == "dry_run":
        blockers.append(Problem(category="authorization", text="The rules only allow a dry run"))
    if ws.profile.authorization.mode == "supervised":
        # It may be ready to send, but not without a person.
        text = "You approve each application yourself"
        blockers.append(Problem(category="authorization", text=text))

    present = {b.category for b in blockers}
    status = next((s for category, s in _STATUS_ORDER if category in present), Status.EXECUTABLE)
    assisted = (
        form is not None
        and not form.incomplete
        and not missing_answers(form)
        and not present & {"duplicate", "limit"}
        and application_url(job) is not None
        and any(f.kind == "contact" for f in ws.facts("verified"))
    )
    return Readiness(
        status=status,
        ready_to_prepare=form is not None and not present & {"information", "unsupported"},
        ready_to_submit=not blockers and decision.outcome == "authorized",
        assisted_ready=assisted,
        routes=list(authorized_routes(ws, job, job.application)),
        blockers=blockers,
        form_source=source,
        **counts,
    )


# --- Keeping results current ------------------------------------------------------------


def _record(ws: CandidateWorkspace, job: Job) -> ReadinessRecord:
    query = ws.query(ReadinessRecord).where(ReadinessRecord.job_id == job.id)
    record = ws.session.scalar(query)
    if record is None:
        record = ReadinessRecord(candidate_id=ws.candidate.id, job_id=job.id)
        ws.session.add(record)
        ws.session.flush()
    return record


def _basis(ws: CandidateWorkspace) -> str:
    """Everything outside the job itself that readiness depends on."""
    history = ws.session.execute(
        select(Submission.id, Submission.status).where(Submission.candidate_id == ws.candidate.id)
    )
    states = ws.session.execute(
        select(Application.id, Application.state, Application.updated_at).where(
            Application.candidate_id == ws.candidate.id
        )
    )
    facts = sorted((f.fingerprint, f.status) for f in ws.facts())
    documents = ws.session.execute(
        select(JobDocument.id, JobDocument.approved_at, JobDocument.ended_at).where(
            JobDocument.candidate_id == ws.candidate.id
        )
    )
    own = chosen_resume(ws)
    return digest(
        ws.candidate.profile, facts, [tuple(r) for r in history], [tuple(r) for r in states],
        utcnow().date(), registry_text(), _CALCULATION, modes.current(), stop_problem(ws),
        [tuple(r) for r in documents], own.sha256 if own else None,
    )  # fmt: skip


def refresh(ws: CandidateWorkspace) -> dict[int, Readiness | str]:
    """Current readiness of every job: a result, or why it is not an eligible application.

    Recalculated only if the candidate, the rules, the job, the form or the history changed.
    """
    basis, results = _basis(ws), {}
    for job in ws.jobs():
        if reason := exclusion(ws, job):
            results[job.id] = reason
            continue
        record = _record(ws, job)
        package = latest_package(ws, job.application.id) if job.application else None
        seen = package and (package.version, package.content_hash, package.authorized_at)
        invited = confirmed_invitation(ws, job, job.application) is not None
        inputs = digest(basis, job.evaluation.result, record.published_form, seen, job.platform,
                        job.apply_url, invited)  # fmt: skip
        if record.result is None or record.inputs != inputs:
            form = record.published_form
            result = assess(ws, job, FormReport.model_validate(form) if form else None)
            record.result = result.model_dump(mode="json")
            record.inputs, record.assessed_at = inputs, utcnow()
        results[job.id] = Readiness.model_validate(record.result)
    ws.session.flush()
    return results


def read_published_forms(ws: CandidateWorkspace, client: httpx.Client, limit: int) -> int:
    """Fetch the questions employers publish for eligible jobs. Read-only. Returns how many."""
    count = 0
    for job in sorted(ws.jobs(), key=lambda j: -(j.evaluation.score if j.evaluation else 0)):
        system, _, board = job.source.partition(":")
        if count >= limit or system != "greenhouse" or exclusion(ws, job):
            continue
        record = _record(ws, job)
        if record.form_read_at and utcnow() - record.form_read_at < FORM_LIFETIME:
            continue
        try:
            _, form = GreenhouseBoard(client, board).fetch_form(job.source_job_id)
        except (httpx.HTTPError, KeyError, TypeError):
            continue
        record.published_form = form.model_dump(mode="json")
        record.form_read_at = utcnow()
        count += 1
    ws.session.flush()
    return count


# --- Metrics ----------------------------------------------------------------------------


class Rate(Model):
    count: int
    total: int

    @property
    def share(self) -> float | None:
        """None if there is nothing to measure. That is not the same as 0%."""
        return round(self.count / self.total, 4) if self.total else None


_NONE = Rate(count=0, total=0)


class Metrics(Model):
    """See docs/ARCHITECTURE.md for the definitions."""

    readiness: Rate  # AARR
    ready_to_prepare: Rate
    answerability: Rate
    form_coverage: Rate
    human_intervention: Rate
    submission_success: Rate
    assisted_readiness: Rate = _NONE
    blocked_by_information: Rate = _NONE
    blocked_by_technology: Rate = _NONE
    blocked_by_platform: Rate = _NONE
    authorized_routes: Rate = _NONE
    # `submission_success` counts simulated applications only, these two real ones only.
    autonomous_submissions: Rate = _NONE
    supervised_submissions: Rate = _NONE
    statuses: dict[str, int] = {}
    # Category -> number of eligible applications it stops.
    blockers: dict[str, int] = {}
    excluded: dict[str, int] = {}


def measure(ws: CandidateWorkspace, results: dict[int, Readiness | str] | None = None) -> Metrics:
    results = refresh(ws) if results is None else results
    eligible = [r for r in results.values() if isinstance(r, Readiness)]
    known = [r for r in eligible if r.form_source]
    # What the browser can do is only known for pages it has read.
    read = [r for r in known if r.form_source == "page"]
    tried = [
        a
        for a in ws.session.scalars(
            ws.query(ApplicationAttempt).where(ApplicationAttempt.submitting_at.is_not(None))
        )
        if not a.context.get("person")
    ]
    real = [a for a in tried if a.context.get("platform") not in (None, *SIMULATED)]
    simulated = [a for a in tried if a not in real]

    def confirmed(found: list[ApplicationAttempt], mode: str) -> Rate:
        mine = [a for a in found if a.context.get("mode", "auto") == mode]
        return Rate(count=sum(a.outcome == "submitted" for a in mine), total=len(mine))

    blocked = Counter(c for r in eligible for c in {b.category for b in r.blockers})

    def of_eligible(condition: Callable[[Readiness], object]) -> Rate:
        return Rate(count=sum(bool(condition(r)) for r in eligible), total=len(eligible))

    def stopped_by(group: set[str]) -> Rate:
        return of_eligible(lambda r: group & {b.category for b in r.blockers})

    return Metrics(
        assisted_readiness=of_eligible(lambda r: r.assisted_ready),
        blocked_by_information=stopped_by(_INFORMATION),
        blocked_by_technology=stopped_by(_TECHNOLOGY),
        blocked_by_platform=stopped_by(_PLATFORM),
        authorized_routes=of_eligible(lambda r: r.routes),
        autonomous_submissions=confirmed(real, "auto"),
        supervised_submissions=confirmed(real, "supervised"),
        readiness=of_eligible(lambda r: r.ready_to_submit),
        ready_to_prepare=of_eligible(lambda r: r.ready_to_prepare),
        answerability=Rate(
            count=sum(r.answered_questions for r in known),
            total=sum(r.required_questions for r in known),
        ),
        form_coverage=Rate(
            count=sum(r.fillable_fields for r in read), total=sum(r.required_fields for r in read)
        ),
        human_intervention=Rate(count=sum(r.needs_candidate for r in known), total=len(known)),
        submission_success=confirmed(simulated, "auto"),
        statuses=dict(Counter(r.status.value for r in eligible)),
        blockers={CATEGORY_NAMES[c]: n for c, n in blocked.most_common()},
        excluded=dict(Counter(r for r in results.values() if isinstance(r, str))),
    )


def snapshots(ws: CandidateWorkspace) -> list[ReadinessSnapshot]:
    return list(ws.session.scalars(ws.query(ReadinessSnapshot).order_by(ReadinessSnapshot.id)))


def record_snapshot(ws: CandidateWorkspace, metrics: Metrics, label: str = "") -> bool:
    """Keep the figures for later comparison, unless nothing changed since the last time."""
    data = metrics.model_dump(mode="json")
    earlier = snapshots(ws)
    if earlier and earlier[-1].metrics == data and label in ("", earlier[-1].label):
        return False
    label = label or (earlier[-1].label if earlier else "")
    ws.session.add(ReadinessSnapshot(candidate_id=ws.candidate.id, label=label, metrics=data))
    ws.session.flush()
    return True


def open_questions(
    ws: CandidateWorkspace, results: dict[int, Readiness | str]
) -> list[OpenQuestion]:
    """Questions to answer once, most useful first."""
    grouped: dict[str, OpenQuestion] = {}
    names = dict(
        ws.session.execute(
            select(Job.id, Job.company).where(Job.candidate_id == ws.candidate.id)
        ).all()
    )
    suggested = {plain_words(s.label) for s in pending(ws)}
    for job_id, result in results.items():
        if not isinstance(result, Readiness):
            continue
        for item in result.open_questions:
            key = plain_words(item["label"])
            if key in suggested:
                continue
            category = categorize(item["label"])
            question = grouped.setdefault(
                key, OpenQuestion(item["label"], category.name if category else "Other")
            )
            question.count += 1
            question.employers.add(names.get(job_id) or "unknown")
            question.options = question.options or item["options"]
    return sorted(grouped.values(), key=lambda q: (-q.count, q.label))


def show(rate: Rate | dict) -> str:
    rate = rate if isinstance(rate, Rate) else Rate.model_validate(rate)
    return "n/a" if rate.share is None else f"{rate.share:.1%} ({rate.count} of {rate.total})"


METRIC_NAMES = {
    "readiness": "Autonomous readiness (AARR)",
    "assisted_readiness": "Assisted readiness (you submit)",
    "ready_to_prepare": "Ready to prepare",
    "answerability": "Question answerability",
    "form_coverage": "Form automation coverage",
    "human_intervention": "Human intervention",
    "blocked_by_information": "Blocked: information from you",
    "blocked_by_technology": "Blocked: technical limits",
    "blocked_by_platform": "Blocked: platform restrictions",
    "authorized_routes": "With an authorized route",
    "autonomous_submissions": "Real: autonomous submissions",
    "supervised_submissions": "Real: supervised submissions",
    "submission_success": "Simulated: autonomous submissions",
}
