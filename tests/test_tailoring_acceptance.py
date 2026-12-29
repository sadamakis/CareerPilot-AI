"""Acceptance of tailoring and letters with the real Word program.

    pytest -m word -s tests/test_tailoring_acceptance.py          about 8 minutes

Five fictional executives and 22 fictional postings. The results are judged by separate code that
reads the files directly, so a mistake in CareerPilot's own checks would be noticed.
"""

import hashlib
import io
import re
import zipfile
from collections import Counter
from difflib import SequenceMatcher

import pytest
from docx import Document as open_docx
from executives import EVERYBODY, POSTINGS, resume_of
from pypdf import PdfReader
from test_versions import job_for, person

from careerpilot.db import Document, JobDocument
from careerpilot.job_documents import approve_version, make_resume, show_on_paper, suggest_for
from careerpilot.kit import prepare_kit, read_kit
from careerpilot.letters import letter_for, make_letter
from careerpilot.rendering import word_installed
from careerpilot.supporting import confirm_accomplishment, confirm_statement
from careerpilot.versions import usable_document
from careerpilot.workflow import shortlist

pytestmark = [
    pytest.mark.word,
    pytest.mark.skipif(not word_installed(), reason="Word is not installed"),
]
LIMIT, PAGES = 10, 2


# --- Independent reading ---


def visible_text(content):
    """Every text in the file, straight from its XML."""
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        parts = [n for n in archive.namelist() if re.match(r"word/(document|header|footer)", n)]
        xml = "\n".join(archive.read(n).decode("utf-8") for n in sorted(parts))
    paragraphs = re.split(r"</w:p>", xml)
    return ["".join(re.findall(r"<w:t(?: [^>]*)?>([^<]*)</w:t>", p)) for p in paragraphs]


def word_list(content):
    text = " ".join(visible_text(content))
    return [w for raw in text.split() if (w := raw.strip(" .,;:!?\"'()[]|/•-"))]


def upper_bound_of_changes(before, after):
    """Never lower than the true number: every word outside of common blocks, on both sides."""
    changed = 0
    for action, a, b, c, d in SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        if action != "equal":
            changed += (b - a) + (d - c)
    return changed


def looks(content):
    """Fonts, sizes, margins and styles of every paragraph, without the text."""
    d = open_docx(io.BytesIO(content))
    page = [(s.left_margin, s.right_margin, s.top_margin, s.bottom_margin) for s in d.sections]
    return page, [
        (p.style.name, p.alignment, p.paragraph_format.space_after,
         [(r.font.name, r.font.size, r.bold) for r in p.runs])
        for p in d.paragraphs
    ]  # fmt: skip


def file_of(ws, document_id):
    return ws.file_of(ws.get(Document, document_id)).read_bytes()


def squeezed(text):
    return re.sub(r"\s+", "", text)


def test_twenty_two_postings(session, settings):
    figures, shares, letters, problems = Counter(), [], Counter(), []
    everybody = {}
    for who in EVERYBODY:
        ws = person(session, settings, who, maximum_change=LIMIT, maximum_pages=PAGES)
        for company, text in who.results:
            confirm_accomplishment(ws, text, company)
        for text in who.letter:
            confirm_statement(ws, text, "letter")
        everybody[who.slug] = (who, ws)
    session.commit()

    for posting in POSTINGS:
        who, ws = everybody[posting["who"]]
        job, original = job_for(ws, posting["source_job_id"]), resume_of(who)
        fingerprint = hashlib.sha256(original).hexdigest()
        figures["postings"] += 1

        proposal = suggest_for(ws, job)
        if proposal.changes:
            row = make_resume(ws, job, proposal.changes)
            # Made, but not approved: the kit still contains the original.
            application = shortlist(ws, job.id)
            prepare_kit(ws, application.id)
            assert [d.sha256 for d in read_kit(ws, application.id).documents] == [fingerprint]
            show_on_paper(ws, row.id)
            if row.result["problems"]:
                figures["refused on paper"] += 1
                problems.append((posting["source_job_id"], row.result["problems"]))
            else:
                approve_version(ws, row.id)
                figures["tailored"] += 1
                finished = file_of(ws, row.document_id)
                before, after = word_list(original), word_list(finished)
                share = 100 * upper_bound_of_changes(before, after) / len(before)
                shares.append((100 * row.details["changed"] / row.details["total"], share))

                # Every achievement, figure, employer, title, date and qualification is still there.
                text = visible_text(finished)
                for title, company, start, end, bullets in who.roles:
                    for bullet in bullets:
                        assert any(bullet in t for t in text), bullet
                    for detail in (title, company, start, end):
                        assert any(detail in t for t in text), detail
                assert any(who.education in t for t in text)
                assert any(who.certification in t for t in text)
                numbers = [Counter(re.findall(r"\d[\d,.]*", " ".join(visible_text(c))))
                           for c in (original, finished)]  # fmt: skip
                assert numbers[0] == numbers[1]
                # One paragraph per paragraph, looking the same.
                assert looks(original) == looks(finished)

                pages = [PdfReader(io.BytesIO(file_of(ws, i))).pages
                         for i in (row.base_rendering_id, row.rendering_id)]  # fmt: skip
                assert len(pages[1]) <= PAGES
                figures[f"{len(pages[0])} -> {len(pages[1])} pages"] += 1
                paper = squeezed("".join(p.extract_text() for p in pages[1]))
                for *_, bullets in who.roles:
                    for bullet in bullets:
                        assert squeezed(bullet) in paper, bullet
        else:
            figures["original: " + proposal.reason.rstrip(".")] += 1
            application = shortlist(ws, job.id)

        draft = letter_for(job, ws.facts("verified"))
        letter = make_letter(ws, job, draft.text)
        prepare_kit(ws, application.id)
        assert "cover_letter" not in {d.kind for d in read_kit(ws, application.id).documents}
        show_on_paper(ws, letter.id)
        assert letter.result["problems"] == [] and letter.result["pages"] == 1
        approve_version(ws, letter.id)
        letters["made"] += 1
        letters["with results"] += "\n- " in draft.text
        confirmed = " ".join(str(f.content) for f in ws.facts("verified"))
        for number in re.findall(r"\d[\d,.]*\d|\d", draft.text):
            assert number in confirmed or number in job.title, number
        others = {e.name for e in EVERYBODY} - {who.name}
        assert not any(name in draft.text for name in others)

        # The package now holds exactly what was approved for this job.
        prepare_kit(ws, application.id)
        used = usable_document(ws, "resume", job).document
        assert {d.sha256 for d in read_kit(ws, application.id).documents} == {
            used.sha256, letter.sha256,
        }  # fmt: skip
        [own] = [d for d in ws.session.scalars(ws.query(Document)) if d.kind == "resume"]
        assert hashlib.sha256(ws.file_of(own).read_bytes()).hexdigest() == fingerprint

    # Nothing belongs to two people.
    for row in session.query(JobDocument):
        assert session.get(Document, row.document_id).candidate_id == row.candidate_id

    counted = [c for c, _ in shares]
    tailored, total = figures["tailored"], figures["postings"]
    print(f"\nPostings: {total}")
    print(f"Useful tailoring: {tailored} ({100 * tailored / total:.0f}%)")
    print(f"Original used: {total - tailored} ({100 * (total - tailored) / total:.0f}%)")
    print(f"Words changed: average {sum(counted) / len(counted):.1f}%, most {max(counted):.1f}%")
    print(f"Counted most strictly, both sides: most {max(s for _, s in shares):.1f}%")
    print(f"Details: {dict(figures)}\nLetters: {dict(letters)}\nRefused on paper: {problems}")
    assert total >= 20 and len(EVERYBODY) >= 5 and tailored
    assert max(counted) <= LIMIT
