"""Which document may be used for which job. Only the candidate's own file or an approved version.

A version belongs to one job, is never changed, and counts after the candidate approved exactly this
file. The approval ends by itself if the resume it was made from, the posting, a fact in it or the
candidate's limits change. Then the original is used again.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import func, select

from careerpilot.db import AuditEvent, Document, Fact, Job, JobDocument, utcnow
from careerpilot.workspace import CandidateWorkspace, digest

NAMES = {"resume": "resume", "cover_letter": "cover letter"}
_CHOSEN = "resume.chosen"


# --- The candidate's own resume ---------------------------------------------------------


def uploaded_resumes(ws: CandidateWorkspace) -> list[Document]:
    """The candidate's own files, the newest first."""
    query = ws.query(Document).where(Document.kind == "resume").order_by(Document.id.desc())
    return list(ws.session.scalars(query))


def choose_resume(ws: CandidateWorkspace, document: Document | None) -> None:
    """The candidate's decision which file to send. None: one written from confirmed facts."""
    if document:
        ws.get(Document, document.id)  # Must belong to this candidate.
        if document.kind.startswith("generated_"):
            # Changes are always measured against the candidate's original.
            raise ValueError("CareerPilot made this file. Upload your own resume instead")
        made = ws.query(JobDocument).where(JobDocument.rendering_id == document.id)
        if ws.session.scalar(made.limit(1)):
            raise ValueError(
                "This is the PDF of a version for one job. Upload your own resume instead"
            )
        document.kind = "resume"
    ws.audit("candidate", _CHOSEN, document, {"document": document.id if document else None})
    ws.session.flush()


def chosen_resume(ws: CandidateWorkspace) -> Document | None:
    """The file to send: the one chosen last, otherwise the newest one."""
    event = ws.session.scalar(
        ws.query(AuditEvent)
        .where(AuditEvent.action == _CHOSEN)
        .order_by(AuditEvent.id.desc())
        .limit(1)
    )
    if event is None:
        return next(iter(uploaded_resumes(ws)), None)
    chosen = event.detail["document"]
    return ws.session.scalar(ws.query(Document).where(Document.id == chosen)) if chosen else None


# --- Versions ---------------------------------------------------------------------------


def job_fingerprint(job: Job) -> str:
    return digest(job.title, job.company, job.description)


def versions(ws: CandidateWorkspace, job: Job | None, kind: str) -> list[JobDocument]:
    """The newest first. Without a job: the general resume written from facts."""
    query = ws.query(JobDocument).where(
        JobDocument.kind == kind, JobDocument.job_id == (job.id if job else None)
    )
    return list(ws.session.scalars(query.order_by(JobDocument.version.desc())))


def save_version(
    ws: CandidateWorkspace,
    job: Job | None,
    kind: str,
    filename: str,
    content: bytes,
    details: dict,
    *,
    base: Document | None = None,
    fact_ids: list[int] = (),
) -> JobDocument:
    """Keep a finished document. It is not used before the candidate approves it."""
    document = ws.add_document(f"generated_{kind}", filename, content)
    if not document.kind.startswith("generated_"):
        raise ValueError("This is identical to a document of your own, so there is nothing to keep")
    facts = {str(f.id): f.fingerprint for f in ws.facts("verified") if f.id in set(fact_ids)}
    if len(facts) != len(set(fact_ids)):
        raise ValueError("Something this document relies on is not confirmed")
    details = details | {"facts": facts, "job": job_fingerprint(job) if job else None}
    newest = next(iter(versions(ws, job, kind)), None)
    if (
        newest and newest.ended_at is None and newest.document_id == document.id
        and newest.details == details and newest.base_document_id == (base.id if base else None)
    ):  # fmt: skip
        return newest
    last = ws.session.scalar(
        select(func.max(JobDocument.version)).where(
            JobDocument.candidate_id == ws.candidate.id,
            JobDocument.kind == kind,
            JobDocument.job_id == (job.id if job else None),
        )
    )
    row = JobDocument(
        candidate_id=ws.candidate.id, job_id=job.id if job else None, kind=kind,
        version=(last or 0) + 1, document_id=document.id, sha256=document.sha256, details=details,
        base_document_id=base.id if base else None, base_sha256=base.sha256 if base else None,
    )  # fmt: skip
    ws.session.add(row)
    ws.session.flush()
    ws.audit("agent", "document.prepared", row, {"kind": kind, "version": row.version})
    return row


def version_problem(ws: CandidateWorkspace, row: JobDocument) -> str | None:
    """Why this version cannot be used now, or None."""
    name = NAMES[row.kind]
    if row.ended_at is not None:
        return f"This {name} is not used any more"
    verified = {
        str(id_): fingerprint
        for id_, fingerprint in ws.session.execute(
            select(Fact.id, Fact.fingerprint).where(
                Fact.candidate_id == ws.candidate.id, Fact.status == "verified"
            )
        )
    }
    if any(verified.get(i) != f for i, f in row.details["facts"].items()):
        return f"Something in this {name} is not confirmed any more"
    if row.job_id is not None and row.details["job"] != job_fingerprint(ws.get(Job, row.job_id)):
        return f"The posting has changed since this {name} was made"
    if row.base_document_id is not None:
        base, limits = chosen_resume(ws), ws.profile.tailoring
        if base is None or base.sha256 != row.base_sha256:
            return "Your resume has changed since this version was made"
        changed, total = row.details["changed"], row.details["total"]
        if row.details["level"] > limits.level or changed * 100 > limits.maximum_change * total:
            return "This version changes more than your limits allow now"
        # Without a limit of their own, the candidate accepts what the original has.
        if row.result and row.result["pages"] > (
            limits.maximum_pages or row.result["original_pages"]
        ):
            return "This version has more pages than your limit allows now"
    return None


def record_result(
    ws: CandidateWorkspace, row: JobDocument, pdf: Document, base_pdf: Document | None, result: dict
) -> None:
    """What the finished document looks like on paper."""
    if row.approved_at is not None:
        raise ValueError("This version has already been approved")
    row.rendering_id, row.result = pdf.id, result
    row.base_rendering_id = base_pdf.id if base_pdf else None
    ws.session.flush()


def mark_approved(ws: CandidateWorkspace, row: JobDocument) -> None:
    """Only for `job_documents.approve_version`, which checks everything else first."""
    for other in versions(ws, ws.get(Job, row.job_id) if row.job_id else None, row.kind):
        if other.id != row.id and other.approved_at and other.ended_at is None:
            other.ended_at = utcnow()
    row.approved_at = utcnow()
    ws.audit("candidate", "document.approved", row, {
        "kind": row.kind, "version": row.version, "job": row.job_id, "sha256": row.sha256,
    })  # fmt: skip
    ws.session.flush()


def withdraw_version(ws: CandidateWorkspace, row_id: int) -> None:
    """The candidate does not want it any more. The original is used instead."""
    row = ws.get(JobDocument, row_id)
    if row.ended_at is None:
        row.ended_at = utcnow()
        ws.audit("candidate", "document.withdrawn", row, {"kind": row.kind, "version": row.version})
        ws.session.flush()


def approved_version(ws: CandidateWorkspace, job: Job | None, kind: str) -> JobDocument | None:
    """The version in use, if its approval still holds."""
    row = next((v for v in versions(ws, job, kind) if v.approved_at and v.ended_at is None), None)
    return row if row and version_problem(ws, row) is None else None


# --- What may be sent -------------------------------------------------------------------


@dataclass(frozen=True)
class Usable:
    document: Document
    fact_ids: list[int]


def usable_document(ws: CandidateWorkspace, kind: str, job: Job) -> Usable | None:
    """The document for this application, or None if the candidate has approved none.

    A resume the candidate uploaded or chose is approved by that. Whatever CareerPilot wrote needs
    the approval of exactly this version, for exactly this job.
    """
    if kind == "resume" and ws.profile.resume_strategy == "original":
        own = chosen_resume(ws)
        return Usable(own, []) if own else None

    row = approved_version(ws, job, kind)
    if row is None and kind == "resume":
        if own := chosen_resume(ws):
            return Usable(own, [])
        row = approved_version(ws, None, kind)
    if row is None:
        return None
    return Usable(ws.get(Document, row.document_id), [int(i) for i in row.details["facts"]])
