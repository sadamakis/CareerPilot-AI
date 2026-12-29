"""A stand-in for Word in tests: a simple PDF with the words of the document."""

import io
import textwrap

from careerpilot.db import Document
from careerpilot.docx_text import read_paragraphs, replace_text
from careerpilot.job_documents import (
    add_own_pdf,
    approve_version,
    make_general_resume,
    make_resume,
    suggest_for,
)
from careerpilot.letters import make_letter, standard_letter
from careerpilot.versions import chosen_resume


def pdf_of(pages, *, size=10, left=50, font="Helvetica", paper=(612, 792)):
    """A minimal PDF. `pages` is a list of pages, each a list of lines."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", None,
               f"<< /Type /Font /Subtype /Type1 /BaseFont /{font} /Encoding /WinAnsiEncoding >>"]  # fmt: skip
    kids = []
    for lines in pages:
        rows = []
        for n, line in enumerate(lines):
            text = line.encode("cp1252", "replace").decode("latin-1")
            for sign in "\\()":
                text = text.replace(sign, "\\" + sign)
            rows.append(
                f"BT /F1 {size} Tf 1 0 0 1 {left} {paper[1] - 50 - 14 * n} Tm ({text}) Tj ET"
            )
        stream = "\n".join(rows)
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {paper[0]} {paper[1]}] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {len(objects)} 0 R >>"
        )
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out, places = io.BytesIO(), []
    out.write(b"%PDF-1.4\n")
    for number, body in enumerate(objects, start=1):
        places.append(out.tell())
        out.write(f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1"))
    start = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for place in places:
        out.write(f"{place:010} 00000 n \n".encode())
    out.write(
        f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF".encode()
    )
    return out.getvalue()


def simple_render(content, folder=None, *, lines_per_page=48, **style):
    lines = [
        row
        for p in read_paragraphs(content)
        for row in textwrap.wrap(p.text, 95, break_long_words=False)
    ]
    pages = [lines[i : i + lines_per_page] for i in range(0, len(lines), lines_per_page)]
    return pdf_of(pages or [[]], **style)


def approve(ws, row):
    """What the candidate does in the dashboard, with a simple PDF instead of Word's."""

    def pdf(document_id):
        return simple_render(ws.file_of(ws.get(Document, document_id)).read_bytes())

    add_own_pdf(
        ws, row.id, pdf(row.document_id), row.base_document_id and pdf(row.base_document_id)
    )
    approve_version(ws, row.id)
    ws.session.commit()
    return row


def approve_letter(ws, job):
    return approve(ws, make_letter(ws, job, standard_letter(job, ws.facts("verified")).text))


def approve_general_resume(ws):
    return approve(ws, make_general_resume(ws))


def approve_tailored_resume(ws, job):
    """None if there is nothing to suggest."""
    changes = suggest_for(ws, job).changes
    return approve(ws, make_resume(ws, job, changes)) if changes else None


def resume_with_skills(ws, last):
    """The candidate's resume, with one skill at the end of the list, where nobody reads it."""
    content = ws.file_of(chosen_resume(ws)).read_bytes()
    line = next(
        p for p in read_paragraphs(content) if last in p.text and ", " in p.text and p.simple
    )
    names = [n for n in line.text.split(", ") if n != last]
    return replace_text(content, {line.key: ", ".join(["Mentoring", "Budgets", *names, last])})
