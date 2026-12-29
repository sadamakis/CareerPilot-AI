"""Documents for an application, and a simple resume for candidates who have none.

Every statement in it comes from a confirmed fact, and the facts are listed.
"""

from __future__ import annotations

import io
import zipfile
from datetime import date

from docx import Document as new_docx

from careerpilot.db import Fact, Job
from careerpilot.packages import PackageDocument, describe_document
from careerpilot.versions import usable_document
from careerpilot.workspace import CandidateWorkspace

_FIXED_DATE = (2000, 1, 1, 0, 0, 0)


def to_bytes(document) -> bytes:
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


def build_resume(facts: list[Fact]) -> tuple[bytes, list[int]]:
    """The same for every job. Adapting it to one is a separate step, which needs approval."""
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
    return to_bytes(document), used


def get_document(
    ws: CandidateWorkspace, kind: str, job: Job, field: str | None = None
) -> PackageDocument | None:
    """The document for this application, or None if the candidate has not approved any."""
    usable = usable_document(ws, kind, job)
    if usable is None:
        return None
    return describe_document(usable.document, field=field, fact_ids=usable.fact_ids)
