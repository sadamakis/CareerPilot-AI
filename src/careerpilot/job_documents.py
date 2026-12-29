"""Making, checking and approving documents for one job.

Every step only adds something: a version, its PDF, its approval. The candidate's original is read
and never written.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from careerpilot import rendering
from careerpilot.automation.documents import build_resume
from careerpilot.db import Document, Fact, Job, JobDocument
from careerpilot.docx_text import CannotChange, UnsupportedDocument, read_paragraphs, words
from careerpilot.rendering import missing_text, read_pdf, rendering_problems
from careerpilot.tailoring import Change, Proposal, apply, check, cost_of, suggest
from careerpilot.versions import (
    chosen_resume,
    job_fingerprint,
    mark_approved,
    record_result,
    save_version,
    version_problem,
)
from careerpilot.workspace import CandidateWorkspace, digest

_PDF = "rendering"
FALLBACK = "Your original is used."


@dataclass(frozen=True)
class ResumeRecommendation:
    outcome: Literal["original", "tailoring", "unsafe"]
    reason: str
    proposal: Proposal
    changed_percent: float = 0.0
    fingerprint: str = ""


def _bytes(ws: CandidateWorkspace, document_id: int) -> bytes:
    return ws.file_of(ws.get(Document, document_id)).read_bytes()


def original_resume(ws: CandidateWorkspace) -> tuple[Document, bytes]:
    base = chosen_resume(ws)
    if base is None:
        raise ValueError("Upload your resume first, on the page My resume")
    if not base.filename.lower().endswith(".docx"):
        raise ValueError(
            f"Only Word files (.docx) can be adapted without damaging how they look. {FALLBACK}"
        )
    return base, _bytes(ws, base.id)


def suggest_for(ws: CandidateWorkspace, job: Job) -> Proposal:
    try:
        _, original = original_resume(ws)
    except ValueError as error:
        return Proposal(reason=str(error))
    return suggest(original, job, ws.facts("verified"), ws.profile.tailoring)


def recommendation_fingerprint(ws: CandidateWorkspace, job: Job) -> str:
    """One cheap key for cached job recommendations."""
    base = chosen_resume(ws)
    facts = tuple(sorted((f.id, f.fingerprint) for f in ws.facts("verified")))
    return digest(
        base.sha256 if base else "",
        job_fingerprint(job),
        repr(facts),
        ws.profile.tailoring.model_dump_json(),
    )


def recommend_for(ws: CandidateWorkspace, job: Job) -> ResumeRecommendation:
    """Evaluate a job without rendering or preparing a resume document."""
    proposal = suggest_for(ws, job)
    fingerprint = recommendation_fingerprint(ws, job)
    if not proposal.changes:
        reason = proposal.reason or "No meaningful safe improvement was identified."
        unsafe = any(
            phrase in reason.lower()
            for phrase in ("layout", "section", "word file", "cannot", "unsupported")
        )
        return ResumeRecommendation(
            "unsafe" if unsafe else "original",
            reason,
            proposal,
            fingerprint=fingerprint,
        )
    try:
        _, original = original_resume(ws)
        paragraphs = read_paragraphs(original)
        total = sum(len(words(p.text)) for p in paragraphs)
        changed = cost_of(paragraphs, proposal.changes)
        percent = 100 * changed / total if total else 0.0
    except (CannotChange, UnsupportedDocument, ValueError):
        return ResumeRecommendation(
            "unsafe",
            f"The document cannot be changed safely. {FALLBACK}",
            proposal,
            fingerprint=fingerprint,
        )
    return ResumeRecommendation(
        "tailoring",
        (
            "The posting contains relevant wording that can be made more visible "
            "with conservative changes."
        ),
        proposal,
        percent,
        fingerprint,
    )


def without_replaced(changes: Iterable[Change]) -> list[Change]:
    """The candidate's own wording takes the place of suggestions for the same statement."""
    changes = list(changes)
    own = {c.paragraph for c in changes if c.kind == "own"}
    return [c for c in changes if c.kind == "own" or c.paragraph not in own]


def make_resume(ws: CandidateWorkspace, job: Job, changes: Iterable[Change]) -> JobDocument:
    """The original with the changes the candidate accepted. Refused if anything is not certain."""
    changes = without_replaced(changes)
    if not changes:
        raise ValueError(f"No change was accepted. {FALLBACK}")
    (base, original), rules = original_resume(ws), ws.profile.tailoring
    facts = ws.facts("verified")
    finished = apply(original, changes)
    checked = check(original, finished, changes, facts, rules)
    if checked.problems:
        raise ValueError(f"This version cannot be used: {'; '.join(checked.problems)}. {FALLBACK}")
    level = 2 if any(c.kind in ("skill", "own") for c in changes) else 1
    details = {
        "changes": [c.model_dump(mode="json") for c in changes],
        "changed": checked.measure.changed,
        "total": checked.measure.total,
        "level": level,
        "altered": checked.altered,
    }
    used = sorted({i for c in changes for i in c.fact_ids})
    return save_version(
        ws, job, "resume", base.filename, finished, details, base=base, fact_ids=used
    )


def make_general_resume(ws: CandidateWorkspace) -> JobDocument:
    """For candidates without a resume: a simple one from their facts, the same for every job."""
    facts = ws.facts("verified")
    if not {"contact", "experience"} <= {f.kind for f in facts}:
        raise ValueError("Confirm your contact details and at least one job first")
    content, used = build_resume(facts)
    name = "-".join(ws.candidate.name.split())
    return save_version(ws, None, "resume", f"{name}-Resume.docx", content, {}, fact_ids=used)


# --- On paper ---------------------------------------------------------------------------


def _known_original_pdf(ws: CandidateWorkspace, row: JobDocument) -> Document | None:
    """The original's PDF, if Word has already made it for an earlier version."""
    query = ws.query(JobDocument).where(
        JobDocument.base_document_id == row.base_document_id,
        JobDocument.base_rendering_id.is_not(None),
    )
    made = [r for r in ws.session.scalars(query) if (r.result or {}).get("made_by") == "word"]
    return ws.get(Document, made[-1].base_rendering_id) if made else None


def _compare(
    ws: CandidateWorkspace, row: JobDocument, pdf: bytes, base_pdf: bytes | None, made_by: str
) -> None:
    finished, paper = _bytes(ws, row.document_id), read_pdf(pdf)
    result = {"made_by": made_by, "pages": paper.pages, "problems": []}
    stored = None
    if row.base_document_id is not None:
        original, before = _bytes(ws, row.base_document_id), read_pdf(base_pdf)
        limit = ws.profile.tailoring.maximum_pages
        result["original_pages"] = before.pages
        result["problems"] = rendering_problems(original, finished, before, paper, limit)
        stored = ws.add_document(_PDF, "original.pdf", base_pdf)
    elif missing := missing_text(finished, paper):
        result["problems"] = [f"The PDF does not show: {missing[0][:80]}"]
    document = ws.add_document(_PDF, "preview.pdf", pdf)
    record_result(ws, row, document, stored, result)


def show_on_paper(ws: CandidateWorkspace, row_id: int) -> JobDocument:
    """Make the PDF with Word, only because the candidate asked for it."""
    row = ws.get(JobDocument, row_id)
    base_pdf = None
    ws.session.commit()  # Word takes a while, and others must be able to save meanwhile.
    if row.base_document_id is not None:
        known = _known_original_pdf(ws, row)
        base_pdf = (
            ws.file_of(known).read_bytes()
            if known
            else rendering.render(_bytes(ws, row.base_document_id), ws.settings.data_dir)
        )
    pdf = rendering.render(_bytes(ws, row.document_id), ws.settings.data_dir)
    _compare(ws, row, pdf, base_pdf, "word")
    return row


def add_own_pdf(
    ws: CandidateWorkspace, row_id: int, pdf: bytes, original_pdf: bytes | None = None
) -> JobDocument:
    """Without Word here: PDFs the candidate saved with their own program."""
    row = ws.get(JobDocument, row_id)
    if row.base_document_id is not None and original_pdf is None:
        raise ValueError("Add both PDFs, so that they can be compared")
    _compare(ws, row, pdf, original_pdf, "candidate")
    return row


# --- Approval ---------------------------------------------------------------------------


def approval_problems(ws: CandidateWorkspace, row: JobDocument) -> list[str]:
    """Why this version cannot be approved. Everything is checked again on the stored files."""
    problems = list(filter(None, [version_problem(ws, row)]))
    if row.result is None:
        problems.append("Nobody has seen yet what it looks like on paper")
    else:
        problems += row.result["problems"]
    if row.base_document_id is not None and not problems:
        changes = [Change.model_validate(c) for c in row.details["changes"]]
        facts: list[Fact] = ws.facts("verified")
        problems += check(
            _bytes(ws, row.base_document_id), _bytes(ws, row.document_id), changes, facts,
            ws.profile.tailoring,
        ).problems  # fmt: skip
    return problems


def has_protected_changes(row: JobDocument) -> bool:
    return any(c["protected"] for c in row.details.get("changes", ()))


def approve_version(ws: CandidateWorkspace, row_id: int, *, protected_too: bool = False) -> None:
    """The candidate has read this finished document and wants to use it for this job.

    Only for the candidate's own action. `protected_too` is their separate consent to changes in a
    protected statement.
    """
    row = ws.get(JobDocument, row_id)
    if row.approved_at is not None:
        raise ValueError("This version has already been approved")
    if problems := approval_problems(ws, row):
        raise ValueError(f"It cannot be approved: {'; '.join(problems)}")
    if has_protected_changes(row) and not protected_too:
        raise ValueError("A protected statement was changed. Confirm that separately")
    mark_approved(ws, row)
