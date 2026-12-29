"""How an application may be sent: web form, official interface, or email.

Each route needs its own permission. Being allowed to use one says nothing about the others.
CareerPilot itself can only use the web form. For email it prepares a draft the candidate sends.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from careerpilot.db import Application, AuditEvent, Job
from careerpilot.letters import approved_text
from careerpilot.packages import content_of, latest_package
from careerpilot.sites import ROUTES, Route, route_permissions, site_rule
from careerpilot.sources.feeds import employer_key
from careerpilot.workspace import CandidateWorkspace


@dataclass(frozen=True)
class Invitation:
    """A sentence in a posting that asks for applications by email."""

    address: str
    quote: str


_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_ASKS = re.compile(r"\b(send|e-?mail|submit|forward|apply)\b", re.I)
_APPLICATION = re.compile(r"\b(resume|résumé|cv|application|cover letter|apply)\b", re.I)
# Addresses for other purposes, and sentences that say not to.
_OTHER_PURPOSE = re.compile(
    r"accommodat|disabilit|accessib|privacy|fraud|scam|phish|unsolicited|agenc|recruiting firm|"
    r"third[- ]part|\bnot\b|n.t\b|\bnever\b|question|withdraw|problem|trouble|difficult|unable|"
    r"assistance|\bhelp\b|data (protection|subject)|personal data",
    re.I,
)
_CONFIRMED = "route.invitation_confirmed"
_REVOKED = "route.invitation_revoked"


def find_invitations(description: str | None) -> list[Invitation]:
    """Candidates for the candidate to judge. Finding one is not permission."""
    found = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", description or ""):
        address = _ADDRESS.search(sentence)
        asks = _ASKS.search(sentence) and _APPLICATION.search(_ADDRESS.sub("", sentence))
        if address and asks and not _OTHER_PURPOSE.search(sentence):
            found.append(Invitation(address[0], " ".join(sentence.split())))
    return found


def confirm_invitation(
    ws: CandidateWorkspace, application_id: int, quote: str, *, confirmed: bool = True
) -> None:
    """The candidate has read this sentence and agrees that it invites applications by email."""
    application = ws.get(Application, application_id)
    invitations = find_invitations(ws.get(Job, application.job_id).description)
    invitation = next((i for i in invitations if i.quote == quote), None)
    if invitation is None:
        raise ValueError("The posting does not contain this invitation")
    action = _CONFIRMED if confirmed else _REVOKED
    ws.audit("candidate", action, application, {"quote": quote, "address": invitation.address})
    ws.session.flush()


def confirmed_invitation(
    ws: CandidateWorkspace, job: Job, application: Application | None
) -> Invitation | None:
    """The confirmed invitation, if the posting still contains it."""
    if application is None:
        return None
    last = ws.session.scalar(
        ws.query(AuditEvent)
        .where(
            AuditEvent.entity == f"application:{application.id}",
            AuditEvent.action.in_([_CONFIRMED, _REVOKED]),
        )
        .order_by(AuditEvent.id.desc())
        .limit(1)
    )
    if last is None or last.action == _REVOKED:
        return None
    return next(
        (i for i in find_invitations(job.description) if i.quote == last.detail["quote"]), None
    )


def authorized_routes(
    ws: CandidateWorkspace, job: Job, application: Application | None, today: date | None = None
) -> list[Route]:
    """Routes that the platform or the employer clearly permits for this position."""
    rule = site_rule(job.platform, employer_key(job.company), today)
    invited = confirmed_invitation(ws, job, application) is not None
    return [
        route
        for route in ROUTES
        if all(p.status == "authorized" for p in route_permissions(rule, route, invited=invited))
    ]


@dataclass(frozen=True)
class EmailDraft:
    to: str
    subject: str
    body: str
    attachments: list[str]


def draft_email(ws: CandidateWorkspace, application_id: int) -> EmailDraft:
    """Text for the candidate to send themselves. Never includes the kit."""
    application = ws.get(Application, application_id)
    job = ws.get(Job, application.job_id)
    invitation = confirmed_invitation(ws, job, application)
    if invitation is None:
        raise ValueError("Confirm first that the posting invites applications by email")
    package = latest_package(ws, application.id)
    if package is None:
        raise ValueError("Prepare the kit first")
    # Only an approved letter makes claims. Otherwise the email just accompanies the documents.
    note = f"Dear Hiring Team,\n\nPlease find attached my application for the {job.title} position."
    body = approved_text(ws, job) or f"{note}\n\n{ws.candidate.name}"
    return EmailDraft(
        to=invitation.address,
        subject=f"Application: {job.title}",
        body=body,
        attachments=[d.filename for d in content_of(package).documents],
    )
