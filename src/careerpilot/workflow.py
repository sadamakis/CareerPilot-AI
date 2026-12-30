"""The application lifecycle as an explicit state machine.

Four rules matter most:
  * `authorized` can only be reached through `request_authorization`.
  * `applying` and `submitting` can only be reached through `attempts.py`.
  * While an application is `handed_over`, the candidate deals with it and the agent stays away.
    It does not mean submitted. Only the candidate's word ends it, never time or an opened link.
  * If a submission's outcome is unknown, only the candidate can resolve it. The agent never
    retries, because a retry could send a second application.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select, update

from careerpilot import modes
from careerpilot.approvals import approval_problem, record_approval, record_withdrawal
from careerpilot.db import Application, ApplicationPackage, Job, Submission, utcnow
from careerpilot.history import (
    Duplicates,
    Position,
    employer_limits,
    find_duplicates,
    record_submission,
    void,
)
from careerpilot.matching.config import load_scoring
from careerpilot.packages import (
    PackageAnswer,
    PackageDeclaration,
    PackageDocument,
    build_content,
    content_of,
    latest_package,
    package_problems,
    save_package,
)
from careerpilot.policy import Decision, FormReport, decide
from careerpilot.safety import stop_problem
from careerpilot.schemas import EvaluationResult
from careerpilot.services import evaluate_jobs
from careerpilot.sources.feeds import employer_key
from careerpilot.workspace import CandidateWorkspace

CANDIDATE, AGENT = "candidate", "agent"
_BOTH, _CANDIDATE, _AGENT = {CANDIDATE, AGENT}, {CANDIDATE}, {AGENT}

_OUTCOMES = {
    "under_review": _BOTH, "interviewing": _BOTH, "offer": _BOTH,
    "rejected": _BOTH, "withdrawn": _CANDIDATE,
}  # fmt: skip

# Changes a person, or the agent reading an outcome, may make: state -> {next state: who}.
# Steps that send an application are not listed; they have their own guarded functions.
_TAKE_OVER = {"submitted": _CANDIDATE, "withdrawn": _CANDIDATE}
_HAND_OVER = {"handed_over": _CANDIDATE, **_TAKE_OVER}
TRANSITIONS: dict[str, dict[str, set[str]]] = {
    "shortlisted": {"exception": _BOTH, **_HAND_OVER},
    "exception": {"shortlisted": _CANDIDATE, **_HAND_OVER},
    "authorized": {"exception": _BOTH, **_HAND_OVER},
    # Not to be handed over: the agent is working on it now.
    "applying": _TAKE_OVER,
    "failed": {"shortlisted": _CANDIDATE, **_HAND_OVER},
    # Approved and complete except for a check that only a person can do.
    "needs_verification": {"shortlisted": _CANDIDATE, **_HAND_OVER},
    # Back to shortlisted releases it: the candidate states that it was not submitted.
    "handed_over": {
        "submitted": _CANDIDATE,
        "submission_unknown": _CANDIDATE,
        "shortlisted": _CANDIDATE,
        "withdrawn": _CANDIDATE,
    },
    "submitting": {},
    "submission_unknown": {"submitted": _CANDIDATE, "exception": _CANDIDATE},
    "submitted": _OUTCOMES,
    "under_review": _OUTCOMES,
    "interviewing": _OUTCOMES,
    "offer": {"accepted": _CANDIDATE, "rejected": _BOTH, "withdrawn": _CANDIDATE},
    "rejected": {"under_review": _CANDIDATE},
    "accepted": {},
    "withdrawn": {"shortlisted": _CANDIDATE},
}


class InvalidTransition(ValueError):
    pass


def shortlist(ws: CandidateWorkspace, job_id: int, actor: str = CANDIDATE) -> Application:
    job = ws.get(Job, job_id)
    if job.application:
        return job.application
    application = Application(candidate_id=ws.candidate.id, job_id=job.id, state="shortlisted")
    job.application = application
    ws.session.flush()
    ws.audit(actor, "application.shortlisted", application)
    return application


def next_states(application: Application, actor: str = CANDIDATE) -> list[str]:
    return [s for s, actors in TRANSITIONS[application.state].items() if actor in actors]


def transition(
    ws: CandidateWorkspace, application: Application, target: str, actor: str, **detail
) -> None:
    """Change state only if nobody else has changed it since it was read."""
    ws.session.flush()
    before = application.state
    result = ws.session.execute(
        update(Application)
        .where(
            Application.id == application.id,
            Application.candidate_id == ws.candidate.id,
            Application.state == before,
        )
        .values(state=target, updated_at=utcnow())
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        raise InvalidTransition("The application was changed in the meantime")
    ws.session.refresh(application, ["state", "updated_at"])
    ws.audit(actor, "application.moved", application, {"from": before, "to": target, **detail})


def pending_submission(ws: CandidateWorkspace, application: Application) -> Submission | None:
    return ws.session.scalar(
        ws.query(Submission).where(
            Submission.application_id == application.id, Submission.status == "pending"
        )
    )


def _hand_over(ws: CandidateWorkspace, application: Application) -> None:
    """The candidate takes over. Refused if this could lead to a second application."""
    job = ws.get(Job, application.job_id)
    try:
        with ws.session.begin_nested():
            # Changing the state first takes the write lock, so the check below stays true.
            transition(ws, application, "handed_over", CANDIDATE)
            found = find_duplicates(ws, job, application)
            certain = Duplicates(same=found.same, in_progress=found.in_progress).reasons()
            if certain:
                raise InvalidTransition("; ".join(certain))
    except InvalidTransition:
        ws.session.refresh(application)
        raise


def _submitted_at(day: date | None) -> datetime:
    if day is None or day == date.today():
        return utcnow()
    return datetime.combine(day, time(12)).astimezone()


def _record_manual(
    ws: CandidateWorkspace,
    application: Application,
    *,
    uncertain: bool,
    submitted_on: date | None,
    note: str | None,
) -> None:
    job = ws.get(Job, application.job_id)
    record_submission(
        ws,
        Position.of_job(job),
        origin="manual",
        uncertain=uncertain,
        url=job.apply_url or job.url,
        application=application,
        submitted_on=submitted_on or date.today(),
        confirmation=None if uncertain else note,
        note=note if uncertain else None,
    )


def move(
    ws: CandidateWorkspace,
    application_id: int,
    target: str,
    actor: str,
    note: str | None = None,
    submitted_on: date | None = None,
) -> Application:
    """Carry out a change of status. `submitted_on` is when the candidate sent it themselves."""
    application = ws.get(Application, application_id)
    if target not in next_states(application, actor):
        raise InvalidTransition(f"{actor} cannot move {application.state} to {target}")
    if submitted_on and target not in ("submitted", "submission_unknown"):
        raise ValueError("A submission date only belongs to an application that was sent")
    if submitted_on and submitted_on > date.today():
        raise ValueError("The submission date is in the future")
    if target == "handed_over":
        _hand_over(ws, application)
        ws.session.flush()
        return application

    pending = pending_submission(ws, application)
    new_date = pending and submitted_on and submitted_on != pending.submitted_on
    if new_date and pending.origin == "agent":
        raise ValueError(f"CareerPilot sent this on {pending.submitted_on}; leave the date empty")
    transition(ws, application, target, actor, **({"note": note} if note else {}))
    if target == "submitted":
        application.submitted_at = _submitted_at(
            submitted_on or (pending.submitted_on if pending else None)
        )
        application.confirmation = note or application.confirmation
        if new_date:
            # History is never rewritten, so a corrected date is a new entry.
            void(ws, pending, f"replaced by an entry dated {submitted_on}")
            pending = None
        if pending:
            pending.status, pending.confirmation = "confirmed", note
        else:
            _record_manual(ws, application, uncertain=False, submitted_on=submitted_on, note=note)
    elif target == "submission_unknown":
        _record_manual(ws, application, uncertain=True, submitted_on=submitted_on, note=note)
    elif pending and target == "exception":
        void(ws, pending, note or "the candidate checked that it was not received")
        application.decision = {
            "outcome": "exception",
            "reasons": ["You confirmed that the last submission was not received"],
        }
    ws.session.flush()
    return application


def void_submission(ws: CandidateWorkspace, submission_id: int, reason: str) -> None:
    """Undo a history entry the candidate made by mistake. The entry itself is kept."""
    submission = ws.get(Submission, submission_id)
    if submission.origin == "agent":
        raise ValueError("CareerPilot sent this application, so it stays in the history")
    if submission.status == "void":
        return
    if not reason.strip():
        raise ValueError("Say why the entry is wrong")
    void(ws, submission, reason.strip())
    if submission.application_id:
        application = ws.get(Application, submission.application_id)
        if application.state in ("submitted", "submission_unknown"):
            application.submitted_at = application.confirmation = None
            transition(ws, application, "shortlisted", CANDIDATE, reason=reason)


HANDOFF_REMINDER = timedelta(days=3)


def waiting_handoffs(ws: CandidateWorkspace, now: datetime | None = None) -> list[Application]:
    """Handed over a while ago without news. For reminding only: nothing is changed."""
    query = ws.query(Application).where(
        Application.state == "handed_over",
        Application.updated_at <= (now or utcnow()) - HANDOFF_REMINDER,
    )
    return list(ws.session.scalars(query.order_by(Application.id)))


_CAN_PREPARE = ("shortlisted", "exception", "authorized", "failed", "needs_verification")


def prepare_package(
    ws: CandidateWorkspace,
    application_id: int,
    *,
    documents: list[PackageDocument],
    answers: list[PackageAnswer],
    form: FormReport | None,
    declarations: list[PackageDeclaration] | None = None,
    inspected: bool = False,
) -> ApplicationPackage:
    """Freeze application materials and review-only information.

    Candidate information is never included in the submission payload. A new version always needs
    a new authorization.

    `inspected` states that these answers were tried in the real form. Without it, the package can
    only become a kit for the candidate, which may also be renewed while they are dealing with it.
    """
    application = ws.get(Application, application_id)
    renewing_kit = application.state == "handed_over" and not inspected
    if application.state not in _CAN_PREPARE and not renewing_kit:
        raise InvalidTransition(f"Cannot prepare an application that is {application.state}")
    content = build_content(
        ws,
        application,
        documents=documents,
        answers=answers,
        declarations=declarations or [],
        form=form,
        inspected=inspected,
    )
    package = save_package(ws, application, content)
    if application.state in ("authorized", "failed", "needs_verification"):
        transition(ws, application, "shortlisted", AGENT, reason="A new package was prepared")
    return package


def _sent_today(ws: CandidateWorkspace, application: Application | None) -> int:
    """Submissions made through CareerPilot today, plus those already approved to go."""
    midnight = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    sent = ws.session.scalar(
        select(func.count(Submission.id)).where(
            Submission.candidate_id == ws.candidate.id,
            Submission.application_id.is_not(None),
            Submission.status != "void",
            Submission.created_at >= midnight,
        )
    )
    approved = ws.session.scalar(
        select(func.count(Application.id)).where(
            Application.candidate_id == ws.candidate.id,
            Application.id != (application.id if application else 0),
            Application.state.in_(["authorized", "applying"]),
        )
    )
    return sent + approved


def check(
    ws: CandidateWorkspace,
    application: Application,
    package: ApplicationPackage | None,
    *,
    verified_human: bool | None = None,
) -> Decision:
    """Apply every rule to current data. Used for approval and again just before sending."""
    job = ws.get(Job, application.job_id)
    # Judge current facts and rules, never a stale score.
    evaluate_jobs(ws, [job], load_scoring(ws.profile.scoring))
    form = content_of(package).form if package else None
    return review(ws, job, application, package, form, verified_human=verified_human)


def review(
    ws: CandidateWorkspace,
    job: Job,
    application: Application | None,
    package: ApplicationPackage | None,
    form: FormReport | None,
    *,
    verified_human: bool | None = None,
) -> Decision:
    """What the rules say about this job as evaluated, with whatever is known about its form."""
    duplicates = find_duplicates(ws, job, application).reasons()
    if not Position.of_job(job).keys:
        duplicates.append("The position has no ID or link that would reveal a duplicate")
    return decide(
        ws.profile.authorization,
        EvaluationResult.model_validate(job.evaluation.result),
        platform=job.platform,
        employer=employer_key(job.company),
        package_problems=package_problems(ws, package, job) if package else None,
        form=form,
        form_inspected=package is not None and content_of(package).provenance == "inspected",
        submitted_today=_sent_today(ws, application),
        duplicates=duplicates,
        employer_limits=employer_limits(ws, job, application),
        today=datetime.now().date(),
        execution_mode=modes.current(),
        approval_problem=approval_problem(ws, application, job, package),
        stopped=stop_problem(ws),
        verified_human=verified_human,
        ai_answers=sum(a.source == "ai" for a in content_of(package).answers) if package else 0,
    )


def approve(ws: CandidateWorkspace, application_id: int, version: int) -> Decision:
    """The candidate approves this version of the application for submission by CareerPilot.

    Only for the candidate's own action, never for the agent. `version` shows which one they read.
    """
    application = ws.get(Application, application_id)
    job, package = ws.get(Job, application.job_id), latest_package(ws, application_id)
    if ws.profile.authorization.mode != "supervised":
        raise ValueError("Approval is only used in supervised mode")
    if application.state not in ("shortlisted", "exception"):
        raise InvalidTransition(f"Cannot approve an application that is {application.state}")
    if package is None or package.version != version:
        raise ValueError("This is not the current version of the application; read it again first")
    decision = check(ws, application, package)
    if decision.outcome == "exception":
        raise ValueError(f"It cannot be approved: {'; '.join(decision.reasons)}")
    record_approval(ws, application, job, package)
    return request_authorization(ws, application_id)


def withdraw_approval(ws: CandidateWorkspace, application_id: int) -> None:
    """Works until the final check. An attempt that is already running stops there."""
    application = ws.get(Application, application_id)
    record_withdrawal(ws, application)
    if application.state == "authorized":
        transition(ws, application, "shortlisted", CANDIDATE, reason="Approval withdrawn")


def awaiting_approval(ws: CandidateWorkspace) -> list[Application]:
    query = ws.query(Application).where(Application.state.in_(["shortlisted", "exception"]))
    return [
        a
        for a in ws.session.scalars(query.order_by(Application.id))
        if a.decision and a.decision.get("outcome") == "needs_approval"
    ]


def request_authorization(ws: CandidateWorkspace, application_id: int) -> Decision:
    """Check the latest package and, if every rule holds, approve exactly that version."""
    application = ws.get(Application, application_id)
    if application.state not in ("shortlisted", "exception"):
        raise InvalidTransition(f"Cannot authorize an application that is {application.state}")
    package = latest_package(ws, application.id)
    decision = check(ws, application, package)
    application.decision = {**decision.model_dump(), "at": utcnow().isoformat()}
    if decision.outcome == "authorized":
        if package.authorized_at:
            # Each approval gets its own version, so earlier approvals stay on record.
            package = save_package(ws, application, content_of(package))
        package.decision = decision.model_dump()
        package.rules = {
            "authorization": ws.profile.authorization.model_dump(mode="json"),
            "scoring": ws.profile.scoring,
        }
        package.authorized_at = utcnow()
        transition(ws, application, "authorized", AGENT, package=package.version)
    elif decision.only_stopped:
        ws.audit(AGENT, "authorization.stopped", application, {"reasons": decision.reasons})
    elif decision.outcome == "exception" and application.state != "exception":
        transition(ws, application, "exception", AGENT, reasons=decision.reasons)
    else:
        ws.audit(AGENT, f"authorization.{decision.outcome}", application, decision.model_dump())
    ws.session.flush()
    return decision
