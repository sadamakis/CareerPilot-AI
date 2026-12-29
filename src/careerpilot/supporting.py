"""Additional documents: evidence the candidate can draw on, never a resume that is sent.

Nothing in them is used by itself. The candidate confirms single statements, which become facts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from careerpilot.db import Document, Fact
from careerpilot.resume import draft_profile, read_resume, text_lines
from careerpilot.schemas import Accomplishment, Statement
from careerpilot.workspace import CandidateWorkspace

LETTER = "supporting_letter"
KINDS = {
    "supporting_resume": "Extended resume",
    "supporting_results": "Accomplishments at one employer",
    LETTER: "Earlier cover letter",
    "supporting_other": "Other professional evidence",
}
_BULLET = re.compile(r"^[-\u2022*\u00b7\u25aa\u25cf\u2023\u25e6\u2219\uf0b7]\s*")
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"“])")


@dataclass(frozen=True)
class Claim:
    """Something a document says. It means nothing until the candidate confirms it."""

    text: str
    company: str | None = None


def supporting_documents(ws: CandidateWorkspace) -> list[Document]:
    query = ws.query(Document).where(Document.kind.in_(KINDS)).order_by(Document.id.desc())
    return list(ws.session.scalars(query))


def add_supporting(ws: CandidateWorkspace, kind: str, filename: str, content: bytes) -> Document:
    if kind not in KINDS:
        raise ValueError(f"Unknown kind of document: {kind}")
    read_resume(filename, content)  # Refuse now what could not be read later.
    document = ws.add_document(kind, filename, content)
    if document.kind == "resume":
        raise ValueError("This file is already one of your resumes, so it stays there")
    if document.kind not in KINDS:
        raise ValueError("CareerPilot made this file itself, so it is not evidence")
    if document.kind != kind:
        document.kind = kind  # The candidate describes it differently now.
        ws.audit("candidate", "document.kind_changed", document, {"kind": kind})
    ws.session.flush()
    return document


def remove_supporting(ws: CandidateWorkspace, document_id: int) -> None:
    """Forget the file. Statements the candidate confirmed remain facts."""
    document = ws.get(Document, document_id)
    if document.kind not in KINDS:
        raise ValueError("Only additional documents can be removed")
    path = ws.file_of(document)
    ws.audit("candidate", "document.removed", document, {"kind": document.kind})
    ws.session.delete(document)
    ws.session.flush()
    path.unlink(missing_ok=True)


def text_of(ws: CandidateWorkspace, document: Document) -> str:
    return read_resume(document.filename, ws.file_of(document).read_bytes())


def sentences(text: str) -> list[str]:
    """Complete sentences, without greetings, addresses and headings."""
    found = []
    for line in text_lines(text):
        found += [s.strip() for s in _SENTENCE.split(line)]
    return [s for s in dict.fromkeys(found) if len(s.split()) >= 5 and s[-1] in ".!?"]


def _known(facts: list[Fact]) -> set[str]:
    texts = [f.content["text"] for f in facts if f.kind in ("accomplishment", "statement")]
    texts += [h for f in facts if f.kind == "experience" for h in f.content["highlights"]]
    return {" ".join(t.split()).casefold() for t in texts}


def find_claims(ws: CandidateWorkspace, document: Document) -> list[Claim]:
    """Statements in the document that are not known yet, for the candidate to judge."""
    text = text_of(ws, document)
    if document.kind == "supporting_resume":
        found = [Claim(h, e.company) for e in draft_profile(text).experience for h in e.highlights]
    elif document.kind == LETTER:
        found = [Claim(s) for s in sentences(text)]
    else:
        employers = {f.content["company"] for f in ws.facts() if f.kind == "experience"}
        named = [e for e in sorted(employers) if e.casefold() in text.casefold()]
        company = named[0] if len(named) == 1 else None
        lines = [(line, _BULLET.sub("", line)) for line in text_lines(text)]
        # A heading is neither a bullet nor a sentence.
        lines = [text for line, text in lines if text != line or line[-1] in ".!"]
        found = [Claim(line, company) for line in lines if len(line.split()) >= 4]
    known, unique = _known(ws.facts()), {}
    for claim in found:
        key = " ".join(claim.text.split()).casefold()
        if key not in known and len(claim.text) <= 600:
            unique.setdefault(key, claim)
    return list(unique.values())


def confirm_accomplishment(
    ws: CandidateWorkspace, text: str, company: str | None, document: Document | None = None
) -> Fact:
    """The candidate states that this is true."""
    text = " ".join(text.split())
    if not text:
        raise ValueError("Write down what you achieved")
    content = Accomplishment(text=text, company=(company or "").strip() or None)
    return ws.confirm_fact(content, _source(document))


def confirm_statement(
    ws: CandidateWorkspace, text: str, use: str, document: Document | None = None
) -> Fact:
    """A sentence the candidate wants to reuse, for any employer."""
    text = " ".join(text.split())
    if not text or text[-1] not in ".!?":
        raise ValueError("Write one complete sentence that ends with a full stop")
    return ws.confirm_fact(Statement(text=text, use=use), _source(document))


def _source(document: Document | None) -> str:
    return f"document: {document.filename}"[:200] if document else "additional-page"
