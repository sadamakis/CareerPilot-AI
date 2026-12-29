"""What a document looks like on paper: a PDF, its pages, and a comparison with the original's.

The PDF is made by the Word program on this computer, only when the candidate asks for it, from a
temporary copy that has been checked first. No setting of Word or Windows is changed.
Without Word, the candidate can save the PDF with their own program and add it.
"""

from __future__ import annotations

import io
import os
import re
import subprocess
import sys
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

from pypdf import PdfReader

from careerpilot.docx_text import document_problem, read_paragraphs, without_template

TIMEOUT = 120
_one_at_a_time = Lock()


class RenderingUnavailable(RuntimeError):
    """No PDF could be made. Nothing may be approved without one."""


def word_installed() -> bool:
    if sys.platform != "win32":
        return False
    import winreg

    try:
        key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\winword.exe"
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key))
    except OSError:
        return False
    return True


# A new, invisible Word opens the copy for reading only and without listing it under recent files.
# If it ever turned out to be the candidate's own Word, with documents open, it is left alone.
_EXPORT = (
    "$ErrorActionPreference = 'Stop'; "
    "$word = New-Object -ComObject Word.Application; "
    "if ($word.Documents.Count -gt 0) { throw 'Word is busy' }; "
    "try { $doc = $word.Documents.Open($env:CP_SOURCE, $false, $true, $false); "
    "try { $doc.ExportAsFixedFormat($env:CP_TARGET, 17) } finally { $doc.Close([ref]0) } } "
    "finally { $word.Quit([ref]0); "
    "[void][Runtime.InteropServices.Marshal]::ReleaseComObject($word) }"
)
# After a failure, ends only a Word that was started for this purpose since then.
_CLEAN = (
    "Get-CimInstance Win32_Process -Filter \"Name='WINWORD.EXE'\" | Where-Object { "
    "$_.CommandLine -match '/Automation' -and "
    "$_.CreationDate -ge [datetime]::Parse($env:CP_SINCE) } | "
    "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
)


def _powershell(command: str, timeout: int, **values: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
        env=os.environ | values, capture_output=True, text=True, errors="replace", timeout=timeout,
        stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )  # fmt: skip


def render(content: bytes, folder: Path) -> bytes:
    """The document as a PDF. `folder` is where the temporary copy may be."""
    from datetime import datetime

    if problem := document_problem(content):
        raise RenderingUnavailable(problem)
    if not word_installed():
        raise RenderingUnavailable("Word is not installed on this computer")
    folder.mkdir(parents=True, exist_ok=True)
    with (
        _one_at_a_time,
        tempfile.TemporaryDirectory(dir=folder, prefix="pdf-", ignore_cleanup_errors=True) as place,
    ):
        source, target = Path(place) / "copy.docx", Path(place) / "copy.pdf"
        source.write_bytes(without_template(content))
        since = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        problem = "Word did not answer in time. It may be showing a question"
        try:
            done = _powershell(_EXPORT, TIMEOUT, CP_SOURCE=str(source), CP_TARGET=str(target))
            if done.returncode == 0 and target.is_file():
                return target.read_bytes()
            problem = " ".join(done.stderr.split())[:200] or "Word could not make the PDF"
        except subprocess.TimeoutExpired:
            pass
        except OSError as error:
            raise RenderingUnavailable(f"Word could not be started: {error}") from error
        try:
            _powershell(_CLEAN, 30, CP_SINCE=since)
        except (subprocess.TimeoutExpired, OSError):
            problem += ". A hidden Word may still be running"
        raise RenderingUnavailable(problem)


# --- Reading a PDF ----------------------------------------------------------------------


@dataclass(frozen=True)
class Line:
    page: int
    left: float
    size: float
    fonts: frozenset[str]
    text: str


@dataclass(frozen=True)
class Rendering:
    pages: int
    sizes: tuple[tuple[int, int], ...]
    lines: tuple[Line, ...]

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)


def _rows(parts: list[tuple]) -> list[list[tuple]]:
    """Pieces (y, x, size, ...) of one line together, including raised ones as in 1st."""
    rows: list[list[tuple]] = []
    for part in sorted(parts, key=lambda p: -p[0]):
        size = max(part[2], rows[-1][0][2]) if rows else 0
        if rows and abs(rows[-1][0][0] - part[0]) <= 0.45 * size:
            rows[-1].append(part)
        else:
            rows.append([part])
    return [sorted(row, key=lambda p: p[1]) for row in rows]


def read_pdf(content: bytes) -> Rendering:
    try:
        reader = PdfReader(io.BytesIO(content))
        sizes, lines = [], []
        for number, page in enumerate(reader.pages, start=1):
            sizes.append((round(page.mediabox.width), round(page.mediabox.height)))
            parts: list[tuple] = []

            def visit(text, cm, tm, font, size, parts=parts):
                if not text.strip():
                    return
                x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
                y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
                name = str((font or {}).get("/BaseFont", "")).lstrip("/").split("+")[-1]
                scale = abs(tm[3] * cm[3]) or 1
                parts.append((y, x, size * scale, name, text))

            page.extract_text(visitor_text=visit)
            for row in _rows(parts):
                lines.append(Line(
                    number, round(row[0][1], 1), round(max(p[2] for p in row), 1),
                    frozenset(p[3] for p in row), "".join(p[4] for p in row).strip(),
                ))  # fmt: skip
        return Rendering(len(sizes), tuple(sizes), tuple(lines))
    except Exception as error:  # Many kinds, depending on what is wrong with the file.
        raise ValueError("The PDF cannot be read") from error


# --- Comparing --------------------------------------------------------------------------


def _squeezed(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"[\s\u00ad\u200b\ufffd]+", "", text)


def _contains(page_text: str, paragraph: str) -> bool:
    """Is every word there, in this order? Lines, columns and page breaks may interrupt it."""
    rest, pieces, position = [_squeezed(w) for w in paragraph.split()], 0, 0
    limit = max(3, len(rest) // 3)
    while rest:
        for size in range(len(rest), 0, -1):
            place = page_text.find(piece := "".join(rest[:size]), position)
            if place >= 0:
                break
        else:
            return False
        pieces += 1
        if pieces > limit:
            return False
        rest, position = rest[size:], place + len(piece)
    return True


def missing_text(document: bytes, rendering: Rendering) -> list[str]:
    """Paragraphs of the document that are not on paper."""
    text = _squeezed(rendering.text)
    return [p.text for p in read_paragraphs(document) if not _contains(text, p.text)]


def rendering_problems(
    original: bytes,
    finished: bytes,
    original_pdf: Rendering,
    finished_pdf: Rendering,
    maximum_pages: int | None,
) -> list[str]:
    """Why the finished document may not be used, judged by what is on paper."""
    problems = []
    if original != finished and original_pdf.text == finished_pdf.text:
        problems.append("Both PDFs show the same document")
    for name, document, pdf in (
        ("original", original, original_pdf),
        ("new version", finished, finished_pdf),
    ):
        if missing := missing_text(document, pdf):
            problems.append(f"The PDF of the {name} does not show: {missing[0][:80]}")
        expected = sum(len(_squeezed(p.text)) for p in read_paragraphs(document))
        if len(_squeezed(pdf.text)) > expected * 1.3 + 300:
            problems.append(f"The PDF of the {name} contains other text")
    limit = maximum_pages or original_pdf.pages
    if finished_pdf.pages > limit:
        problems.append(f"It has {finished_pdf.pages} pages; your limit is {limit}")
    if set(finished_pdf.sizes) != set(original_pdf.sizes):
        problems.append("The paper size has changed")
    fonts = {f for line in original_pdf.lines for f in line.fonts}
    if new := {f for line in finished_pdf.lines for f in line.fonts} - fonts:
        problems.append(f"A different font appeared: {', '.join(sorted(new))}")
    places: dict[str, set] = {}
    for line in original_pdf.lines:
        places.setdefault(line.text, set()).add((line.left, line.size))
    moved = [
        line.text
        for line in finished_pdf.lines
        if line.text in places
        and not any(
            abs(line.left - left) <= 1 and abs(line.size - size) <= 0.2
            for left, size in places[line.text]
        )
    ]
    if moved:
        problems.append(f"An unchanged line looks different: {moved[0][:80]}")
    return problems
