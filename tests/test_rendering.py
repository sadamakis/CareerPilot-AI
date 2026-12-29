"""Pages, text and layout on paper. The tests marked `word` use the real program."""

import io
import subprocess

import pytest
from docx import Document
from executives import ANALYTICS, EVERYBODY, FINANCE, OPERATIONS, resume_of, with_tracked_change
from pdfs import pdf_of, simple_render

from careerpilot import rendering
from careerpilot.automation.documents import to_bytes
from careerpilot.docx_text import document_problem, read_paragraphs, replace_text
from careerpilot.rendering import (
    RenderingUnavailable,
    missing_text,
    read_pdf,
    render,
    rendering_problems,
    word_installed,
)


def problems(original, finished, first=None, second=None, limit=None):
    first = first or simple_render(original)
    second = second or simple_render(finished)
    return rendering_problems(original, finished, read_pdf(first), read_pdf(second), limit)


def test_an_unchanged_document_is_fine():
    for who in EVERYBODY:
        original = resume_of(who)
        assert problems(original, original) == [], who.layout


def test_pages_are_counted_in_the_pdf():
    original = resume_of(OPERATIONS)
    long = simple_render(original, lines_per_page=20)
    pages = read_pdf(long).pages
    assert pages > 1
    assert problems(original, original, second=long, limit=pages) == []
    assert problems(original, original, second=long, limit=pages - 1) == [
        f"It has {pages} pages; your limit is {pages - 1}"
    ]
    # Without a limit, not longer than the original.
    assert problems(original, original, second=long) == [f"It has {pages} pages; your limit is 1"]


def test_missing_text_and_other_documents_are_found():
    original = resume_of(OPERATIONS)
    lines = [p.text for p in read_paragraphs(original) if "18%" not in p.text]
    assert (
        "does not show: Cut the cost per shipment"
        in problems(original, original, second=pdf_of([lines]))[0]
    )
    other = simple_render(resume_of(FINANCE))
    assert "does not show" in problems(original, original, second=other)[0]


def test_changes_of_the_layout_are_found():
    original = resume_of(OPERATIONS)
    for style, expected in (
        ({"size": 9}, "An unchanged line looks different"),
        ({"left": 60}, "An unchanged line looks different"),
        ({"font": "Courier"}, "A different font appeared: Courier"),
        ({"paper": (595, 842)}, "The paper size has changed"),
    ):
        found = problems(original, original, second=simple_render(original, **style))
        assert any(expected in f for f in found), (style, found)


def test_the_pdf_of_the_original_is_not_accepted_for_the_new_version():
    original = resume_of(OPERATIONS)
    line = next(p for p in read_paragraphs(original) if p.text.startswith("Strategic planning"))
    names = line.text.split(", ")
    finished = replace_text(original, {line.key: ", ".join([names[-1], *names[:-1]])})
    same = simple_render(original)
    found = problems(original, finished, first=same, second=same)
    assert "Both PDFs show the same document" in found
    assert any("does not show: Six Sigma, Strategic planning" in f for f in found)


def test_a_damaged_pdf_is_refused():
    with pytest.raises(ValueError, match="cannot be read"):
        read_pdf(b"not a pdf")


def test_nothing_is_started_for_an_unsafe_document(tmp_path, monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("Something was started"))
    with pytest.raises(RenderingUnavailable, match="tracked changes"):
        render(with_tracked_change(resume_of(OPERATIONS)), tmp_path)
    monkeypatch.setattr(rendering, "word_installed", lambda: False)
    with pytest.raises(RenderingUnavailable, match="not installed"):
        render(resume_of(OPERATIONS), tmp_path)


def test_a_word_that_does_not_answer_is_reported(tmp_path, monkeypatch):
    calls = []

    def hangs(command, timeout, **values):
        calls.append(command)
        if len(calls) == 1:
            raise subprocess.TimeoutExpired("powershell", timeout)

    monkeypatch.setattr(rendering, "word_installed", lambda: True)
    monkeypatch.setattr(rendering, "_powershell", hangs)
    with pytest.raises(RenderingUnavailable, match="did not answer"):
        render(resume_of(OPERATIONS), tmp_path)
    assert calls == [rendering._EXPORT, rendering._CLEAN]
    assert list(tmp_path.iterdir()) == []


def test_no_setting_of_word_or_windows_is_touched():
    commands = (rendering._EXPORT + rendering._CLEAN).lower()
    for word in ("automationsecurity", "options", "trust", "registry", "hklm", "hkcu", "set-item",
                 "executionpolicy", "displayalerts", "runas", "acl"):  # fmt: skip
        assert word not in commands


def test_raised_letters_belong_to_their_line():
    parts = [
        (700, 50, 10, "F", "Ranked 1"),
        (703.5, 90, 6.5, "F", "st"),
        (700, 97, 10, "F", " of 9"),
    ]
    below = [(686, 50, 10, "F", "Next line")]
    rows = rendering._rows([*parts, *below])
    assert ["".join(p[4] for p in row) for row in rows] == ["Ranked 1st of 9", "Next line"]


# --- With the real Word ---


@pytest.mark.word
@pytest.mark.skipif(not word_installed(), reason="Word is not installed")
def test_word_with_raised_letters(tmp_path):
    d = Document(io.BytesIO(resume_of(OPERATIONS)))
    p = d.add_paragraph("Ranked 1")
    p.add_run("st").font.superscript = True
    p.add_run(" of all 12 regional teams for service quality three years in a row.")
    original = to_bytes(d)
    pdf = read_pdf(render(original, tmp_path))
    assert missing_text(original, pdf) == []


@pytest.mark.word
@pytest.mark.skipif(not word_installed(), reason="Word is not installed")
@pytest.mark.parametrize("who", EVERYBODY, ids=lambda w: w.layout)
def test_word_makes_a_readable_pdf(who, tmp_path):
    original = resume_of(who)
    assert document_problem(original) is None
    first = read_pdf(render(original, tmp_path))
    assert missing_text(original, first) == []
    assert rendering_problems(original, original, first, first, None) == []
    assert list(tmp_path.iterdir()) == []


@pytest.mark.word
@pytest.mark.skipif(not word_installed(), reason="Word is not installed")
def test_word_shows_when_a_document_becomes_longer(tmp_path):
    original = resume_of(ANALYTICS)
    summary = next(p for p in read_paragraphs(original) if p.text == ANALYTICS.summary)
    first = read_pdf(render(original, tmp_path))
    longer = replace_text(original, {summary.key: " ".join([ANALYTICS.summary] * 30)})
    second = read_pdf(render(longer, tmp_path))
    assert second.pages > first.pages
    found = rendering_problems(original, longer, first, second, first.pages)
    assert found == [f"It has {second.pages} pages; your limit is {first.pages}"]
