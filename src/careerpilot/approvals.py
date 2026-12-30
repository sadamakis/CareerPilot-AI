"""The candidate's approval of one exact application, used in supervised mode.

An approval covers everything the candidate saw: answers, documents, declarations, destination and
the rules in force. It lasts at most 24 hours, serves one submission, and ends as soon as any of
that changes. It is checked again immediately before sending. It never replaces another rule.

Approvals are entries in the audit log, which cannot be edited.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from careerpilot import modes
from careerpilot.db import (
    Application,
    ApplicationAttempt,
    ApplicationPackage,
    AuditEvent,
    Job,
    utcnow,
)
from careerpilot.packages import content_of
from careerpilot.sites import site_rule
from careerpilot.sources.feeds import employer_key
from careerpilot.workspace import CandidateWorkspace, digest

LIFETIME = timedelta(hours=24)
_APPROVED = "submission.approved"
_WITHDRAWN = "submission.approval_withdrawn"
_KIT_EXPORTED = "kit.exported"
MISSING = "Waiting for your approval of exactly this application"


def _terms(ws: CandidateWorkspace, job: Job, package: ApplicationPackage) -> str:
    """Fingerprint of everything the approval was given for."""
    return digest(
        package.content_hash,
        content_of(package).application_url,
        [job.platform, job.company, job.title, job.location],
        ws.profile.authorization.model_dump(mode="json"),
        ws.profile.scoring,
        site_rule(job.platform, employer_key(job.company)).model_dump(mode="json"),
        modes.current(),
    )


def _latest(ws: CandidateWorkspace, application: Application) -> AuditEvent | None:
    return ws.session.scalar(
        ws.query(AuditEvent)
        .where(
            AuditEvent.entity == f"application:{application.id}",
            AuditEvent.action.in_([_APPROVED, _WITHDRAWN]),
        )
        .order_by(AuditEvent.id.desc())
        .limit(1)
    )


def approval_problem(
    ws: CandidateWorkspace,
    application: Application | None,
    job: Job,
    package: ApplicationPackage | None,
    now: datetime | None = None,
) -> str | None:
    """Why there is no valid approval, or None if there is."""
    event = _latest(ws, application) if application and package else None
    if event is None:
        return MISSING
    if event.action == _WITHDRAWN:
        return "You withdrew your approval"
    age = (now or utcnow()) - event.at
    # A negative age means that the clock was changed, so the age cannot be trusted.
    if not timedelta(0) <= age < LIFETIME:
        return "Your approval has expired; approvals last 24 hours"
    if event.detail["terms"] != _terms(ws, job, package):
        return "Something changed since you approved this application"
    sent = ws.session.scalar(
        ws.query(ApplicationAttempt)
        .where(
            ApplicationAttempt.application_id == application.id,
            ApplicationAttempt.outcome != "running",
            ApplicationAttempt.submitting_at > event.at,
        )
        .limit(1)
    )
    return "Your approval has already been used for one submission" if sent else None


def record_approval(
    ws: CandidateWorkspace, application: Application, job: Job, package: ApplicationPackage
) -> None:
    """Only for `workflow.approve`, which checks everything else first."""
    ws.audit("candidate", _APPROVED, application, {
        "version": package.version,
        "destination": content_of(package).application_url,
        "terms": _terms(ws, job, package),
    })  # fmt: skip
    ws.session.flush()


def record_withdrawal(ws: CandidateWorkspace, application: Application) -> None:
    ws.audit("candidate", _WITHDRAWN, application)
    ws.session.flush()


def record_kit_approval(
    ws: CandidateWorkspace, package: ApplicationPackage, detail: dict
) -> None:
    ws.get(ApplicationPackage, package.id)
    ws.audit("candidate", _KIT_EXPORTED, package, {
        **detail, "package_hash": package.content_hash,
    })
    ws.session.flush()


def kit_approval(ws: CandidateWorkspace, package: ApplicationPackage) -> AuditEvent | None:
    ws.get(ApplicationPackage, package.id)
    event = ws.session.scalar(
        ws.query(AuditEvent)
        .where(
            AuditEvent.entity == f"applicationpackage:{package.id}",
            AuditEvent.action == _KIT_EXPORTED,
            AuditEvent.actor == "candidate",
        )
        .order_by(AuditEvent.id.desc())
        .limit(1)
    )
    if event and event.detail.get("package_hash") == package.content_hash:
        return event
    return None


def approved_until(ws: CandidateWorkspace, application: Application) -> datetime | None:
    event = _latest(ws, application)
    return event.at + LIFETIME if event and event.action == _APPROVED else None
