"""Running an authorized application, one attempt at a time.

    authorized / failed / needs_verification
        --start_attempt--> applying --begin_submission--> submitting --> submitted
                              |                               |
        failed, exception or needs_verification       submission_unknown

`begin_submission` must return before the submit button is pressed. It commits the intention to
submit first, so a crash at any later moment is known to be uncertain rather than safe to retry.

These functions commit: another process, or a restart, must see each step.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from enum import StrEnum

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from careerpilot.db import (
    Application,
    ApplicationAttempt,
    ApplicationPackage,
    Candidate,
    Job,
    Submission,
    utcnow,
)
from careerpilot.history import Position, record_submission, void
from careerpilot.packages import content_of, latest_package
from careerpilot.policy import Decision, Problem
from careerpilot.safety import NOT_FAILURES, pause_if_needed
from careerpilot.workflow import AGENT, InvalidTransition, check, pending_submission, transition
from careerpilot.workspace import CandidateWorkspace

MAX_ATTEMPTS = 3
RETRY_DELAY = timedelta(minutes=15)
INTERRUPTED_AFTER = timedelta(minutes=10)
VALIDATION_LIFETIME = timedelta(minutes=2)


class Failure(StrEnum):
    # Temporary: retried automatically.
    BROWSER_CRASH = "browser_crash"
    TIMEOUT = "timeout"
    SITE_UNAVAILABLE = "site_unavailable"
    INTERRUPTED = "interrupted"
    STOPPED = "stopped"  # Automation was stopped or paused meanwhile.
    # Will not fix themselves.
    UNSUPPORTED_FORM = "unsupported_form"
    UPLOAD_REJECTED = "upload_rejected"
    REJECTED_BY_SITE = "rejected_by_site"
    # Need the candidate.
    CAPTCHA = "captcha"
    LOGIN_REQUIRED = "login_required"
    NEW_QUESTION = "new_question"


TEMPORARY = {
    Failure.BROWSER_CRASH, Failure.TIMEOUT, Failure.SITE_UNAVAILABLE, Failure.INTERRUPTED,
    Failure.STOPPED,
}  # fmt: skip
NEEDS_CANDIDATE = {Failure.LOGIN_REQUIRED, Failure.NEW_QUESTION}


class SubmissionBlocked(RuntimeError):
    """The application must not be sent."""

    def __init__(self, reasons: list[str]):
        super().__init__("; ".join(reasons))
        self.reasons = reasons


def _refresh(ws: CandidateWorkspace) -> None:
    """See changes made elsewhere, such as the candidate turning automation off."""
    ws.session.commit()
    ws.session.expire_all()


def attempts(ws: CandidateWorkspace, application_id: int) -> list[ApplicationAttempt]:
    query = ws.query(ApplicationAttempt).where(ApplicationAttempt.application_id == application_id)
    return list(ws.session.scalars(query.order_by(ApplicationAttempt.number)))


def retry_problem(
    ws: CandidateWorkspace, application: Application, package: ApplicationPackage, now: datetime
) -> str | None:
    """Why a failed application may not be retried now, or None if it may."""
    # Waiting for a person, or being stopped, is not a failed try.
    tried = [
        a
        for a in attempts(ws, application.id)
        if a.package_id == package.id and a.failure not in NOT_FAILURES
    ]
    if not tried:
        return None
    last = tried[-1]
    if last.failure not in TEMPORARY:
        return "The last failure needs your attention before another attempt"
    if len(tried) >= MAX_ATTEMPTS:
        return f"All {MAX_ATTEMPTS} attempts have been used"
    if now < last.finished_at + RETRY_DELAY:
        return "It is too soon to try again"
    return None


def _refuse(ws: CandidateWorkspace, application: Application, decision: Decision) -> None:
    application.decision = {**decision.model_dump(), "at": utcnow().isoformat()}
    # After a stop, it continues where it was once automation is allowed again.
    target = "authorized" if decision.only_stopped else "exception"
    transition(ws, application, target, AGENT, reasons=decision.reasons)


def start_attempt(
    ws: CandidateWorkspace,
    application_id: int,
    *,
    context: dict | None = None,
    now: datetime | None = None,
) -> ApplicationAttempt:
    _refresh(ws)
    application = ws.get(Application, application_id)
    package = latest_package(ws, application.id)
    if application.state not in ("authorized", "failed", "needs_verification"):
        raise InvalidTransition(f"Cannot start an application that is {application.state}")
    if package is None or package.authorized_at is None:
        raise InvalidTransition("The current application package has not been authorized")
    if application.state == "failed":
        if problem := retry_problem(ws, application, package, now or utcnow()):
            raise InvalidTransition(problem)

    transition(ws, application, "applying", AGENT)
    decision = check(ws, application, package)
    if decision.outcome != "authorized":
        _refuse(ws, application, decision)
        ws.session.commit()
        raise SubmissionBlocked(decision.reasons)
    previous = ws.session.scalar(
        select(func.max(ApplicationAttempt.number)).where(
            ApplicationAttempt.application_id == application.id
        )
    )
    attempt = ApplicationAttempt(
        candidate_id=ws.candidate.id,
        application_id=application.id,
        package_id=package.id,
        number=(previous or 0) + 1,
        context={
            "platform": ws.get(Job, application.job_id).platform,
            "mode": ws.profile.authorization.mode,
            **(context or {}),
        },
    )
    ws.session.add(attempt)
    ws.session.flush()
    ws.audit(AGENT, "attempt.started", attempt, {"number": attempt.number})
    ws.session.commit()
    return attempt


def _update_running(ws: CandidateWorkspace, attempt: ApplicationAttempt, **values) -> bool:
    """Change the attempt only if it is still running according to the database."""
    ws.session.flush()
    result = ws.session.execute(
        update(ApplicationAttempt)
        .where(
            ApplicationAttempt.id == attempt.id,
            ApplicationAttempt.candidate_id == ws.candidate.id,
            ApplicationAttempt.outcome == "running",
        )
        .values(last_seen_at=utcnow(), **values)
        .execution_options(synchronize_session=False)
    )
    ws.session.refresh(attempt)
    return result.rowcount == 1


def record_step(
    ws: CandidateWorkspace, attempt_id: int, step: str, context: dict | None = None
) -> None:
    """Note progress. Also shows that the attempt is alive, so call it regularly."""
    attempt = ws.get(ApplicationAttempt, attempt_id)
    values = {"context": {**attempt.context, **context}} if context else {}
    if not _update_running(ws, attempt, step=step, **values):
        ws.session.rollback()
        raise InvalidTransition("This attempt is no longer running")
    ws.session.commit()


def record_validation(ws: CandidateWorkspace, attempt_id: int) -> None:
    """State that the live form contains exactly the approved package, as checked just now.

    It belongs to this attempt and expires quickly, so it can never justify a later submission.
    """
    attempt = ws.get(ApplicationAttempt, attempt_id)
    package = ws.get(ApplicationPackage, attempt.package_id)
    validated = {"package": package.content_hash, "at": utcnow().isoformat()}
    record_step(ws, attempt_id, "validated", {"validated": validated})


def _validation_problem(attempt: ApplicationAttempt, package: ApplicationPackage) -> str | None:
    validated = attempt.context.get("validated")
    if not validated or validated["package"] != package.content_hash:
        return "The form was not checked against the approved package in this attempt"
    if utcnow() - datetime.fromisoformat(validated["at"]) > VALIDATION_LIFETIME:
        return "The last check of the form is too old"
    return None


def begin_submission(
    ws: CandidateWorkspace, attempt_id: int, *, verified_human: bool = False
) -> Submission:
    """The last gate. Press submit only if this returns. Needs a fresh `record_validation`.

    `verified_human` states that a person has just completed the site's human verification.
    """
    _refresh(ws)
    attempt = ws.get(ApplicationAttempt, attempt_id)
    # Take the write lock before checking, so nothing can change between check and commit.
    if not _update_running(ws, attempt, step="submitting", submitting_at=utcnow()):
        ws.session.rollback()
        raise SubmissionBlocked(["This attempt is no longer running"])
    ws.session.execute(
        select(Candidate.id).where(Candidate.id == ws.candidate.id).with_for_update()
    )
    ws.session.expire_all()
    application = ws.get(Application, attempt.application_id)
    if application.state != "applying":
        reason = f"The application was changed to {application.state}"
        _update_running(ws, attempt, outcome="stopped", detail=reason, finished_at=utcnow())
        ws.session.commit()
        raise SubmissionBlocked([reason])

    package = ws.get(ApplicationPackage, attempt.package_id)
    decision = check(ws, application, package, verified_human=verified_human)
    if problem := _validation_problem(attempt, package):
        found = [*decision.problems, Problem(category="form", text=problem)]
        reasons = [p.text for p in found]
        decision = Decision(outcome="exception", reasons=reasons, problems=found)
    if decision.outcome == "authorized":
        job = ws.get(Job, application.job_id)
        try:
            with ws.session.begin_nested():
                submission = record_submission(
                    ws,
                    Position.of_job(job),
                    origin="agent",
                    url=content_of(package).application_url,
                    application=application,
                    submitted_on=datetime.now().date(),
                )
        except IntegrityError:
            decision = Decision(outcome="exception", reasons=["Already applied to this position"])
    attempt.final_check = {**decision.model_dump(), "at": utcnow().isoformat()}
    if decision.outcome != "authorized":
        _update_running(
            ws, attempt, outcome="stopped", detail="; ".join(decision.reasons),
            submitting_at=None, finished_at=utcnow(),
        )  # fmt: skip
        _refuse(ws, application, decision)
        ws.session.commit()
        raise SubmissionBlocked(decision.reasons)

    for item in content_of(package).documents:
        if item.kind in ("resume", "cover_letter"):
            label = f"{item.filename} (package {package.version})"
            setattr(application, f"{item.kind}_version", label)
    transition(ws, application, "submitting", AGENT, attempt=attempt.number)
    ws.session.commit()
    return submission


def finish_attempt(
    ws: CandidateWorkspace,
    attempt_id: int,
    *,
    confirmation: str | None = None,
    failure: Failure | None = None,
    detail: str | None = None,
) -> Application:
    """Record how the attempt ended.

    Pass `confirmation` only when the site confirmed receipt. After the submit button was
    pressed, anything except a confirmation or an explicit rejection counts as unknown.
    """
    ws.session.commit()
    attempt = ws.get(ApplicationAttempt, attempt_id)
    application = ws.get(Application, attempt.application_id)
    ws.session.refresh(application)
    state = application.state
    if confirmation and state != "submitting":
        raise InvalidTransition("Only an application being submitted can be confirmed")
    if not confirmation and failure is None and state != "submitting":
        raise ValueError("Say why the attempt ended")

    if state == "submitting" and confirmation:
        outcome, target = "submitted", "submitted"
    elif state == "submitting" and failure is not Failure.REJECTED_BY_SITE:
        outcome, target = "unknown", "submission_unknown"
    elif state in ("applying", "submitting"):
        outcome = "failed"
        target = "exception" if failure in NEEDS_CANDIDATE else "failed"
        if failure is Failure.CAPTCHA:
            target = "needs_verification"
    else:
        # The candidate took over, for example by withdrawing.
        outcome, target = "stopped", None

    finished = _update_running(
        ws, attempt, outcome=outcome, failure=failure, detail=detail,
        confirmation=confirmation, finished_at=utcnow(),
    )  # fmt: skip
    if not finished:
        ws.session.rollback()
        raise InvalidTransition("This attempt is no longer running")
    if target:
        submission = pending_submission(ws, application)
        if outcome == "submitted":
            submission.status, submission.confirmation = "confirmed", confirmation
            application.submitted_at, application.confirmation = utcnow(), confirmation
        elif state == "submitting" and outcome == "failed":
            void(ws, submission, "the site rejected the form", AGENT)
        if target == "exception":
            reasons = [f"Needs you: {failure.replace('_', ' ')}"]
            application.decision = {"outcome": "exception", "reasons": reasons}
        try:
            transition(ws, application, target, AGENT, attempt=attempt.number, failure=failure)
        except InvalidTransition:
            ws.session.rollback()
            raise
    ws.session.flush()
    pause_if_needed(ws, outcome)
    ws.session.commit()
    return application


def recover_interrupted(ws: CandidateWorkspace, now: datetime | None = None) -> int:
    """Close attempts whose process died. Run this before starting new work."""
    _refresh(ws)
    cutoff = (now or utcnow()) - INTERRUPTED_AFTER
    stale = ws.query(ApplicationAttempt).where(
        ApplicationAttempt.outcome == "running", ApplicationAttempt.last_seen_at < cutoff
    )
    count = 0
    for attempt in list(ws.session.scalars(stale)):
        finish_attempt(
            ws, attempt.id, failure=Failure.INTERRUPTED, detail="The process stopped unexpectedly"
        )
        count += 1
    return count
