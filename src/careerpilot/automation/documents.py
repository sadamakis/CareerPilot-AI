"""Template documents. Every statement comes from a confirmed fact, and the facts are listed."""

from __future__ import annotations

import hashlib
import io
import zipfile
from datetime import date
from importlib.resources import files
from string import Template

from docx import Document as new_docx

from careerpilot.automation.forms import posting_skills
from careerpilot.db import AuditEvent, Document, Fact, Job
from careerpilot.packages import PackageDocument, describe_document
from careerpilot.workspace import CandidateWorkspace

_FIXED_DATE = (2000, 1, 1, 0, 0, 0)


def _to_bytes(document) -> bytes:
    """Save without timestamps, so unchanged content gives an identical file."""
    raw, fixed = io.BytesIO(), io.BytesIO()
    document.save(raw)
    with zipfile.ZipFile(raw) as source, zipfile.ZipFile(fixed, "w") as target:
        for name in source.namelist():
            info = zipfile.ZipInfo(name, _FIXED_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            target.writestr(info, source.read(name))
    return fixed.getvalue()


def _month(value: str | None) -> str:
    return date.fromisoformat(value).strftime("%b %Y") if value else "Present"


def _of_kind(facts: list[Fact], kind: str) -> list[Fact]:
    return [f for f in facts if f.kind == kind]


def _roles(facts: list[Fact]) -> list[Fact]:
    return sorted(
        _of_kind(facts, "experience"),
        key=lambda f: (f.content["end"] or "9999", f.content["start"]),
        reverse=True,
    )


def build_resume(facts: list[Fact], job: Job | None = None) -> tuple[bytes, list[int]]:
    """With a job, the skills its posting mentions come first. Nothing is added or left out."""
    asked = {f.id for f in posting_skills(job, facts)} if job else set()
    facts = sorted(facts, key=lambda f: f.kind == "skill" and f.id not in asked)
    document, used = new_docx(), []
    for fact in _of_kind(facts, "contact"):
        c = fact.content
        document.add_heading(c["name"], 0)
        details = [c["email"], c["phone"], c["location"], *c["links"]]
        document.add_paragraph(" | ".join(filter(None, details)))
        used.append(fact.id)
    if roles := _roles(facts):
        document.add_heading("Experience", 1)
    for fact in roles:
        c = fact.content
        document.add_heading(f"{c['title']}, {c['company']}", 2)
        document.add_paragraph(f"{_month(c['start'])} - {_month(c['end'])}")
        for highlight in c["highlights"]:
            document.add_paragraph(highlight, style="List Bullet")
        used.append(fact.id)
    for kind, heading in (("skill", "Skills"), ("certification", "Certifications")):
        if items := _of_kind(facts, kind):
            document.add_heading(heading, 1)
            document.add_paragraph(", ".join(f.content["name"] for f in items))
            used += [f.id for f in items]
    if education := _of_kind(facts, "education"):
        document.add_heading("Education", 1)
    for fact in education:
        c = fact.content
        subject = f" in {c['field']}" if c["field"] else ""
        document.add_paragraph(f"{c['level'].capitalize()}{subject}, {c['institution']}")
        used.append(fact.id)
    return _to_bytes(document), used


def cover_letter_paragraphs(job: Job, facts: list[Fact]) -> tuple[list[str], list[int]]:
    values = {"title": job.title, "company": job.company or "your company"}
    used = []
    for fact in _of_kind(facts, "contact"):
        values["name"] = fact.content["name"]
        used.append(fact.id)
    current = next((f for f in _roles(facts) if f.content["end"] is None), None)
    if current:
        values["current_title"] = current.content["title"]
        values["current_company"] = current.content["company"]
        used.append(current.id)
    if skills := posting_skills(job, facts)[:6]:
        values["skills"] = ", ".join(f.content["name"] for f in skills)
        used += [f.id for f in skills]

    template = files("careerpilot").joinpath("defaults", "cover_letter.txt")
    paragraphs = []
    for paragraph in template.read_text(encoding="utf-8").split("\n\n"):
        try:
            paragraphs.append(Template(" ".join(paragraph.split())).substitute(values))
        except KeyError:
            continue  # No confirmed fact supports this paragraph.
    return paragraphs, used


def build_cover_letter(job: Job, facts: list[Fact]) -> tuple[bytes, list[int]]:
    paragraphs, used = cover_letter_paragraphs(job, facts)
    document = new_docx()
    for paragraph in paragraphs:
        document.add_paragraph(paragraph)
    return _to_bytes(document), used


_CHOSEN = "resume.chosen"


def uploaded_resumes(ws: CandidateWorkspace) -> list[Document]:
    """The candidate's own files, the newest first."""
    query = ws.query(Document).where(Document.kind == "resume").order_by(Document.id.desc())
    return list(ws.session.scalars(query))


def choose_resume(ws: CandidateWorkspace, document: Document | None) -> None:
    """The candidate's decision which file to send. None: one written from confirmed facts."""
    if document:
        ws.get(Document, document.id)  # Must belong to this candidate.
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


def _generate(kind: str, job: Job, facts: list[Fact]) -> tuple[bytes, list[int]]:
    return build_resume(facts, job) if kind == "resume" else build_cover_letter(job, facts)


def current_hash(ws: CandidateWorkspace, kind: str, job: Job, facts: list[Fact]) -> str:
    """The fingerprint `get_document` would give now, without storing anything."""
    if kind == "resume" and (uploaded := chosen_resume(ws)):
        return uploaded.sha256
    return hashlib.sha256(_generate(kind, job, facts)[0]).hexdigest()


def current_filename(ws: CandidateWorkspace, kind: str) -> str:
    if kind == "resume" and (uploaded := chosen_resume(ws)):
        return uploaded.filename
    name = "-".join(ws.candidate.name.split())
    return f"{name}-{'Resume' if kind == 'resume' else 'Cover-Letter'}.docx"


def get_document(
    ws: CandidateWorkspace, kind: str, job: Job, facts: list[Fact], field: str | None
) -> PackageDocument:
    """The candidate's own resume if they uploaded one; otherwise a document from the template."""
    if kind == "resume" and (uploaded := chosen_resume(ws)):
        return describe_document(uploaded, field=field)
    content, used = _generate(kind, job, facts)
    document = ws.add_document(f"generated_{kind}", current_filename(ws, kind), content)
    return describe_document(document, field=field, fact_ids=used)
