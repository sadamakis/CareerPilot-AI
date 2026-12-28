"""What happens after applying: recruiter messages the candidate saved, and when to follow up.

Nothing here reads a mailbox or sends anything. The candidate saves an email as a file; fixed rules
suggest what it means and which application it is about, and quote the sentence they rely on.
Messages are untrusted: anyone can write "you have been rejected". So a suggestion changes nothing
until the candidate accepts it, and anything ambiguous is left open.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from email import message_from_bytes, policy
from email.utils import parseaddr, parsedate_to_datetime
from importlib.resources import files
from string import Template

from careerpilot.answers import names_employer
from careerpilot.db import Application, Job, RecruiterMessage, utcnow
from careerpilot.routes import EmailDraft
from careerpilot.text import contains_term, html_to_text
from careerpilot.workflow import CANDIDATE, move, next_states
from careerpilot.workspace import CandidateWorkspace

MAX_BYTES = 5_000_000
MAX_TEXT = 5_000
FOLLOW_UP_AFTER = timedelta(days=10)
# States in which an answer from the employer can be expected.
OPEN = ("submitted", "submission_unknown", "handed_over", "under_review", "interviewing", "offer")
KINDS = {
    "received": "Your application arrived",
    "interview": "Invitation to an interview or call",
    "offer": "An offer",
    "rejection": "A rejection",
    "unclear": "Not clear; please read it",
}
_STATUS = {"interview": "interviewing", "offer": "offer", "rejection": "rejected"}
_RULES = {
    "rejection": r"unfortunately\b.{0,120}\b(not|unable|other candidates?|decided)\b|"
    r"regret to inform|"
    r"\bnot (be )?(moving|move|proceed|proceeding) (forward|further|with your)|"
    r"(decided|chosen) to (proceed|pursue|move forward) with (an)?other|"
    r"position has been filled|(were|was|been) not selected|not been selected",
    "offer": r"(pleased|delighted|happy|excited) to (offer you|extend)|"
    r"\boffer letter\b|formal offer",
    "interview": r"(schedule|arrange|set up|invite you (to|for))\b"
    r".{0,80}\b(interview|call|meeting)\b|"
    r"\binterview invitation\b|availability for (an? |the )?(interview|call)",
    "received": r"received your application|"
    r"thank(s| you) for (applying|your application|submitting)",
}


@dataclass(frozen=True)
class Reading:
    sender: str
    subject: str
    sent_at: datetime | None
    text: str
    kind: str
    # The sentence the kind is based on.
    evidence: str


def _classify(text: str) -> tuple[str, str]:
    found = {}
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        for kind, pattern in _RULES.items():
            if kind not in found and re.search(pattern, sentence, re.I):
                found[kind] = " ".join(sentence.split())[:300]
    # Every letter starts with thanks; that only counts if nothing else is said.
    others = [k for k in found if k != "received"]
    if len(others) > 1 or not found:
        return "unclear", ""
    kind = others[0] if others else "received"
    return kind, found[kind]


def read_message(raw: bytes) -> Reading:
    """Understand a saved .eml file. Links and images in it are never opened."""
    if len(raw) > MAX_BYTES:
        raise ValueError("The file is too large")
    message = message_from_bytes(raw, policy=policy.default)
    body = message.get_body(preferencelist=("plain", "html"))
    if body is None or not message.get("From"):
        raise ValueError("This is not a saved email")
    text = body.get_content()
    if body.get_content_type() == "text/html":
        text = html_to_text(text)
    # Older messages quoted below the answer are not news.
    quoted = re.compile(r"^(>|On .{5,120} wrote:|-+ ?Original Message)", re.M)
    text = quoted.split(text, maxsplit=1)[0]
    try:
        sent_at = parsedate_to_datetime(message["Date"]) if message["Date"] else None
    except ValueError:
        sent_at = None
    subject = " ".join(str(message["Subject"] or "").split())[:300]
    kind, evidence = _classify(f"{subject}\n{text}")
    name, address = parseaddr(str(message["From"]))
    sender = f"{name} <{address}>" if name else address
    return Reading(sender[:300], subject, sent_at, text.strip()[:MAX_TEXT], kind, evidence)


def match_application(ws: CandidateWorkspace, reading: Reading) -> Application | None:
    """The one open application this can only be about, or None."""
    text = f"{reading.sender}\n{reading.subject}\n{reading.text}"
    found = [
        (application, job)
        for application, job in _open_applications(ws)
        if job.company and names_employer(text, job.company)
    ]
    if len(found) > 1:
        found = [(a, job) for a, job in found if contains_term(job.title, text)]
    return found[0][0] if len(found) == 1 else None


def _open_applications(ws: CandidateWorkspace) -> list[tuple[Application, Job]]:
    query = ws.query(Application).where(Application.state.in_(OPEN)).order_by(Application.id)
    return [(a, ws.get(Job, a.job_id)) for a in ws.session.scalars(query)]


# --- Messages ---------------------------------------------------------------------------


def add_message(ws: CandidateWorkspace, raw: bytes) -> tuple[RecruiterMessage, bool]:
    """Keep a message with what it seems to mean. Returns (message, created)."""
    reading = read_message(raw)
    sha256 = hashlib.sha256(raw).hexdigest()
    known = ws.session.scalar(ws.query(RecruiterMessage).where(RecruiterMessage.sha256 == sha256))
    if known:
        return known, False
    application = match_application(ws, reading)
    row = RecruiterMessage(
        candidate_id=ws.candidate.id,
        application_id=application.id if application else None,
        sha256=sha256,
        sender=reading.sender,
        subject=reading.subject,
        sent_at=reading.sent_at,
        text=reading.text,
        kind=reading.kind,
        evidence=reading.evidence,
        status="pending",
    )
    ws.session.add(row)
    ws.session.flush()
    ws.audit("candidate", "message.added", row, {"kind": row.kind})
    return row, True


def messages(ws: CandidateWorkspace, status: str | None = None) -> list[RecruiterMessage]:
    query = ws.query(RecruiterMessage).order_by(RecruiterMessage.id.desc())
    if status:
        query = query.where(RecruiterMessage.status == status)
    return list(ws.session.scalars(query))


def assign(ws: CandidateWorkspace, message_id: int, application_id: int) -> None:
    """The candidate says which application a message is about."""
    message, application = ws.get(RecruiterMessage, message_id), ws.get(Application, application_id)
    if message.status != "pending":
        raise ValueError("This message has already been dealt with")
    message.application_id = application.id
    ws.session.flush()


def suggested_changes(ws: CandidateWorkspace, message: RecruiterMessage) -> list[str]:
    """The status changes accepting this message would make, in order."""
    if message.application_id is None or message.kind == "unclear":
        return []
    application, changes = ws.get(Application, message.application_id), []
    if application.state in ("submission_unknown", "handed_over"):
        changes.append("submitted")  # An answer proves that it arrived.
    target = _STATUS.get(message.kind)
    if target and target != application.state:
        if changes or target in next_states(application):
            changes.append(target)
    return changes


def accept(ws: CandidateWorkspace, message_id: int) -> list[str]:
    """Only for the candidate's own action. Returns the changes that were made."""
    message = ws.get(RecruiterMessage, message_id)
    if message.status != "pending":
        raise ValueError("This message has already been dealt with")
    if message.application_id is None:
        raise ValueError("Say first which application it is about")
    changes = suggested_changes(ws, message)
    for target in changes:
        move(ws, message.application_id, target, CANDIDATE, f"Message from {message.sender}"[:300])
    message.status = "accepted"
    ws.session.flush()
    ws.audit("candidate", "message.accepted", message, {"changes": changes})
    return changes


def dismiss(ws: CandidateWorkspace, message_id: int) -> None:
    """Keep the message, but change nothing."""
    message = ws.get(RecruiterMessage, message_id)
    if message.status != "pending":
        raise ValueError("This message has already been dealt with")
    message.status = "dismissed"
    ws.audit("candidate", "message.dismissed", message)
    ws.session.flush()


# --- Following up -----------------------------------------------------------------------


def due_follow_ups(
    ws: CandidateWorkspace, today: date | None = None
) -> list[tuple[Application, str]]:
    """Applications to ask about, with the reason. The candidate's own date comes first."""
    today, due = today or date.today(), []
    heard = {m.application_id for m in messages(ws) if m.application_id}
    for application, _ in _open_applications(ws):
        if application.state in ("handed_over", "submission_unknown", "offer"):
            continue  # These wait for something else than a reminder to the employer.
        if application.follow_up_on:
            if application.follow_up_on <= today:
                due.append((application, f"You planned this for {application.follow_up_on}"))
            continue
        sent = application.submitted_at
        if application.state == "submitted" and sent and application.id not in heard:
            days = (today - sent.astimezone().date()).days
            if days >= FOLLOW_UP_AFTER.days:
                due.append((application, f"Submitted {days} days ago, without an answer"))
    return due


def draft_follow_up(ws: CandidateWorkspace, application_id: int) -> EmailDraft:
    """A short polite question for the candidate to send themselves."""
    application = ws.get(Application, application_id)
    if application.submitted_at is None:
        raise ValueError("This application has not been submitted")
    job = ws.get(Job, application.job_id)
    contact = next((f for f in ws.facts("verified") if f.kind == "contact"), None)
    if contact is None:
        raise ValueError("Confirm your contact details first")
    last = next((m for m in messages(ws) if m.application_id == application.id), None)
    template = files("careerpilot").joinpath("defaults", "follow_up.txt").read_text("utf-8")
    body = Template(template).substitute(
        title=job.title,
        company=job.company or "your company",
        date=f"{application.submitted_at.astimezone():%B %d, %Y}",
        name=contact.content["name"],
    )
    # The address comes from an untrusted message, so the candidate must check it.
    to = parseaddr(last.sender)[1] if last else ""
    return EmailDraft(to=to, subject=f"My application: {job.title}", body=body, attachments=[])


def set_follow_up(ws: CandidateWorkspace, application_id: int, day: date | None) -> None:
    application = ws.get(Application, application_id)
    application.follow_up_on = day
    ws.audit(
        CANDIDATE, "application.follow_up_set", application, {"on": str(day), "at": str(utcnow())}
    )
    ws.session.flush()
