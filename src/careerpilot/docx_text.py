"""The text of a Word document, and changes to it that leave everything else exactly as it was.

A document is never rebuilt. Only the letters of the changed paragraphs are replaced, inside the
original file, so fonts, spacing, order and everything unknown to CareerPilot stay untouched.
"""

from __future__ import annotations

import io
import re
import unicodedata
import zipfile
from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass

from lxml import etree

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"
_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_BODY = "word/document.xml"
# Everything a reader can see. Comments and tracked changes are refused instead.
_VISIBLE = re.compile(r"word/(document|header\d*|footer\d*|footnotes|endnotes)\.xml")
_MAX_BYTES = 100_000_000


class UnsupportedDocument(ValueError):
    """This document cannot be changed or opened safely, so the original has to be used."""


class CannotChange(ValueError):
    """This text cannot be replaced without touching its formatting."""


# --- Reading ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Paragraph:
    part: str
    index: int
    text: str
    # How it looks, to tell headings from text: style, bold, capitals, size, underlined.
    look: tuple
    # Consists of plain text only, so its words can be replaced.
    simple: bool

    @property
    def key(self) -> str:
        return f"{self.part}:{self.index}"


def _parse(data: bytes) -> etree._Element:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    root = etree.fromstring(data, parser)
    if root.getroottree().docinfo.doctype:
        raise UnsupportedDocument("The document contains something unusual")
    return root


def _open(content: bytes) -> dict[str, bytes]:
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if sum(i.file_size for i in archive.infolist()) > _MAX_BYTES:
                raise UnsupportedDocument("The document is too large")
            files = {i.filename: archive.read(i) for i in archive.infolist()}
    except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError) as error:
        raise UnsupportedDocument("This is not a Word document (.docx)") from error
    if _BODY not in files:
        raise UnsupportedDocument("This is not a Word document (.docx)")
    return files


def _paragraphs(root: etree._Element) -> list[etree._Element]:
    return [p for p in root.iter(_W + "p") if next(p.iterancestors(_FALLBACK), None) is None]


def _pieces(node: etree._Element) -> Iterator[etree._Element]:
    """Text, tabs and breaks of one paragraph, without paragraphs inside it (text boxes)."""
    for child in node:
        if child.tag in (_W + "p", _FALLBACK, _W + "pPr", _W + "rPr", _W + "del", _W + "moveFrom"):
            continue
        if child.tag in (_W + "t", _W + "tab", _W + "br", _W + "cr", _W + "noBreakHyphen"):
            yield child
        else:
            yield from _pieces(child)


def _text(paragraph: etree._Element) -> str:
    signs = {_W + "tab": "\t", _W + "br": "\n", _W + "cr": "\n", _W + "noBreakHyphen": "-"}
    return "".join(signs.get(p.tag, p.text or "") for p in _pieces(paragraph))


_PLAIN = {_W + t for t in ("pPr", "r", "proofErr", "bookmarkStart", "bookmarkEnd")}
_PLAIN_RUN = {_W + t for t in ("rPr", "t", "lastRenderedPageBreak")}


def _is_simple(paragraph: etree._Element) -> bool:
    inside = {a.tag for a in paragraph.iterancestors()}
    return (
        not inside & {_W + "sdtContent", _W + "txbxContent"}
        and all(c.tag in _PLAIN for c in paragraph)
        and all(c.tag in _PLAIN_RUN for r in paragraph.iter(_W + "r") for c in r)
    )


def _look(paragraph: etree._Element) -> tuple:
    style = paragraph.find(f"{_W}pPr/{_W}pStyle")
    run = next((r for r in paragraph.iter(_W + "r") if "".join(r.itertext()).strip()), None)
    properties = run.find(_W + "rPr") if run is not None else None

    def on(name):
        found = properties.find(_W + name) if properties is not None else None
        return found is not None and found.get(_W + "val") not in ("0", "false", "none")

    size = properties.find(_W + "sz") if properties is not None else None
    return (
        style.get(_W + "val") if style is not None else "",
        on("b"), on("caps") or on("smallCaps"), on("u"),
        size.get(_W + "val") if size is not None else "",
    )  # fmt: skip


def read_paragraphs(content: bytes) -> list[Paragraph]:
    """Every paragraph with text a reader sees, including tables, text boxes and headers."""
    found = []
    for name, data in _open(content).items():
        if _VISIBLE.fullmatch(name):
            for index, p in enumerate(_paragraphs(_parse(data))):
                if (text := _text(p)).strip():
                    simple = name == _BODY and _is_simple(p)
                    found.append(Paragraph(name, index, text, _look(p), simple))
    return found


_ACTIVE = re.compile(r"vbaProject|embeddings/|activeX|afchunk|oleObject", re.I)
_FETCHES = re.compile(r"\b(INCLUDETEXT|INCLUDEPICTURE|DDE|DDEAUTO|LINK|IMPORT|DATABASE)\b", re.I)


def document_problem(content: bytes) -> str | None:
    """Why this file must not be changed or opened in Word by CareerPilot, or None."""
    try:
        files = _open(content)
        if any(_ACTIVE.search(name) for name in files):
            return "The document contains embedded files or programs"
        for name, data in files.items():
            if not name.endswith((".xml", ".rels")):
                continue
            root = _parse(data)
            if name.endswith(".rels"):
                for link in root:
                    kind = (link.get("Type") or "").rsplit("/", 1)[-1]
                    if link.get("TargetMode") == "External" and kind not in (
                        "hyperlink", "attachedTemplate",
                    ):  # fmt: skip
                        return "The document loads something from another place"
            elif name.startswith("word/"):
                if any(_FETCHES.search(e.text or "") for e in root.iter(_W + "instrText")):
                    return "The document loads something from another place"
                marks = ("ins", "del", "moveFrom", "moveTo")
                if next(root.iter(*(_W + m for m in marks)), None) is not None:
                    return "The document contains tracked changes. Accept or reject them in Word"
                if name == "word/comments.xml" and len(root):
                    return "The document contains comments. Remove them in Word"
    except (UnsupportedDocument, etree.XMLSyntaxError) as error:
        return str(error) if isinstance(error, UnsupportedDocument) else "The document is damaged"
    return None


# --- Changing ---------------------------------------------------------------------------


def _format_of(node: etree._Element) -> bytes:
    properties = node.getparent().find(_W + "rPr")
    if properties is None:
        return b""
    copy = etree.fromstring(etree.tostring(properties))
    for ignored in ("lang", "noProof"):
        for item in copy.findall(_W + ignored):
            copy.remove(item)
    return etree.tostring(copy, method="c14n") if len(copy) else b""


def _replace(paragraph: etree._Element, new: str) -> None:
    old = _text(paragraph)
    start = 0
    while start < min(len(old), len(new)) and old[start] == new[start]:
        start += 1
    tail = 0
    while tail < min(len(old), len(new)) - start and old[-1 - tail] == new[-1 - tail]:
        tail += 1
    end, middle = len(old) - tail, new[start : len(new) - tail]

    spans, position = [], 0
    for node in paragraph.iter(_W + "t"):
        spans.append((node, position, position + len(node.text or "")))
        position = spans[-1][2]
    if start == end:  # Only something added: it continues the text before it.
        touched = [s for s in spans if s[1] < start <= s[2]][:1] or spans[:1]
    else:
        touched = [s for s in spans if s[2] > start and s[1] < end]
    if len({_format_of(node) for node, _, _ in touched}) != 1:
        raise CannotChange("This text is formatted in more than one way")
    for number, (node, left, right) in enumerate(touched):
        before = node.text[: max(start - left, 0)] if node.text else ""
        after = node.text[end - left :] if node.text and right > end else ""
        node.text = before + (middle if number == 0 else "") + after
        node.set(_SPACE, "preserve")


def replace_text(content: bytes, changes: Mapping[str, str]) -> bytes:
    """A copy of the document in which these paragraphs have new words. The rest is identical."""
    if problem := document_problem(content):
        raise UnsupportedDocument(problem)
    files = _open(content)
    root = _parse(files[_BODY])
    paragraphs = _paragraphs(root)
    for key, new in changes.items():
        part, _, index = key.rpartition(":")
        paragraph = paragraphs[int(index)]
        if part != _BODY or not _is_simple(paragraph):
            raise CannotChange("This text is part of a special element")
        if re.search(r"[\t\n\r]", new) or not new.strip():
            raise CannotChange("The new text must be one line")
        _replace(paragraph, new)
    files[_BODY] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    return _packed(content, files)


def _packed(content: bytes, files: Mapping[str, bytes]) -> bytes:
    """The same container with these contents. Equal contents give an identical file."""
    target = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(content)) as source,
        zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as copy,
    ):
        for info in source.infolist():
            entry = zipfile.ZipInfo(info.filename, info.date_time)
            entry.compress_type, entry.external_attr = zipfile.ZIP_DEFLATED, info.external_attr
            copy.writestr(entry, files[info.filename])
    return target.getvalue()


def without_template(content: bytes) -> bytes:
    """A copy for making a PDF. Word would otherwise look for the template the file was made from,
    possibly on another computer. The template has no influence on how the document looks.
    """
    files = _open(content)
    links = files.get("word/_rels/settings.xml.rels")
    if not links or b"attachedTemplate" not in links:
        return content
    relations, settings = _parse(links), _parse(files["word/settings.xml"])
    for link in list(relations):
        if link.get("Type", "").endswith("/attachedTemplate"):
            relations.remove(link)
    for item in settings.findall(_W + "attachedTemplate"):
        settings.remove(item)
    for name, root in (
        ("word/_rels/settings.xml.rels", relations),
        ("word/settings.xml", settings),
    ):
        files[name] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    return _packed(content, files)


# --- Counting words ---------------------------------------------------------------------

_EDGES = " .,;:!?\"'()[]{}…–—-−•·|/\\“”‘’«»*_"


def words(text: str) -> list[str]:
    """What is between spaces, without surrounding punctuation. Signs alone are not words."""
    found = []
    for raw in unicodedata.normalize("NFC", text).split():
        raw = raw.replace("’", "'").replace("\u00ad", "").replace("\u200b", "")
        core = raw.strip(_EDGES)
        if core:
            negative = re.match(r"[-−](?=[\d$€£.])", raw)
            found.append("-" + core if negative else core)
    return found


def _kept(old: list[str], new: list[str]) -> list[tuple[int, int]]:
    """The longest sequence of words both have in common, as pairs of positions."""
    size = [[0] * (len(new) + 1) for _ in range(len(old) + 1)]
    for i in reversed(range(len(old))):
        for j in reversed(range(len(new))):
            size[i][j] = (
                size[i + 1][j + 1] + 1 if old[i] == new[j] else max(size[i + 1][j], size[i][j + 1])
            )
    pairs, i, j = [], 0, 0
    while i < len(old) and j < len(new):
        if old[i] == new[j]:
            pairs.append((i, j))
            i, j = i + 1, j + 1
        elif size[i + 1][j] >= size[i][j + 1]:
            i += 1
        else:
            j += 1
    return pairs


def changed_words(before: str, after: str) -> int:
    """Inserted, deleted and replaced words count once. A moved word is deleted and inserted: two.

    Capital letters matter, punctuation does not.
    """
    old, new = words(before), words(after)
    pairs = [(-1, -1), *_kept(old, new), (len(old), len(new))]
    gaps = [
        (old[a + 1 : c], new[b + 1 : d]) for (a, b), (c, d) in zip(pairs, pairs[1:], strict=False)
    ]
    removed = Counter(w for r, _ in gaps for w in r)
    added = Counter(w for _, a in gaps for w in a)
    moved = removed & added
    left, total = [Counter(moved), Counter(moved)], 2 * moved.total()
    for sides in gaps:
        remaining = [0, 0]
        for side, gap in enumerate(sides):
            for word in gap:
                if left[side][word]:
                    left[side][word] -= 1
                else:
                    remaining[side] += 1
        total += max(remaining)  # One word in the place of another is one replacement.
    return total


@dataclass(frozen=True)
class Measure:
    changed: int
    total: int

    @property
    def percent(self) -> float:
        return 100 * self.changed / self.total if self.total else 0.0

    def within(self, maximum: float) -> bool:
        return self.changed * 100 <= maximum * self.total


def measure(original: bytes, other: bytes) -> Measure:
    """How many words differ from the original, in percent of all its words."""
    before, after = read_paragraphs(original), read_paragraphs(other)
    old, new = {p.key: p.text for p in before}, {p.key: p.text for p in after}
    changed = sum(changed_words(old.get(k, ""), new.get(k, "")) for k in old.keys() | new.keys())
    return Measure(changed, sum(len(words(t)) for t in old.values()))


# --- Proving that nothing else changed --------------------------------------------------


def _skeleton(root: etree._Element) -> bytes:
    """The document without its letters: structure and formatting only."""
    copy = etree.fromstring(etree.tostring(root))
    for node in copy.iter(_W + "t"):
        node.text = None
        node.attrib.pop(_SPACE, None)
    return etree.tostring(copy, method="c14n")


def differences(original: bytes, other: bytes, allowed: Mapping[str, str]) -> list[str]:
    """Everything that differs, apart from `allowed`: paragraph -> its approved new text.

    Compares the files themselves and knows nothing about how the changes were made.
    """
    try:
        first, second = _open(original), _open(other)
        problems = []
        if list(first) != list(second):
            problems.append("Parts of the document were added, removed or moved")
        for name in first.keys() & second.keys():
            if first[name] == second[name]:
                continue
            if name != _BODY:
                problems.append(f"A part of the document has changed: {name}")
                continue
            old, new = _parse(first[name]), _parse(second[name])
            if _skeleton(old) != _skeleton(new):
                problems.append("The structure or the formatting has changed")
            before, after = _paragraphs(old), _paragraphs(new)
            if len(before) != len(after):
                problems.append("Paragraphs were added or removed")
                continue
            for index, (a, b) in enumerate(zip(before, after, strict=True)):
                expected = allowed.get(f"{name}:{index}", _text(a))
                if _text(b) != expected:
                    problems.append(f"Unexpected text: {_text(b)[:80] or 'nothing'}")
        return problems
    except (UnsupportedDocument, etree.XMLSyntaxError) as error:
        return [f"The document cannot be checked: {error}"]
