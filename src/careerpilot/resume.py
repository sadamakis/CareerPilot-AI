"""Turn a resume into a draft profile for the candidate to correct.

Layout-based extraction is a head start, not an authority: every fact it produces stays
unverified until the candidate confirms it.
"""

from __future__ import annotations

import io
import itertools
import re
import unicodedata
from collections.abc import Collection
from datetime import date
from pathlib import Path

import yaml
from docx import Document as open_docx
from pypdf import PdfReader

from careerpilot.matching.config import load_scoring, load_taxonomy
from careerpilot.schemas import Contact, Education, Experience, FactContent, ProfileFile, Skill
from careerpilot.text import contains_term
from careerpilot.workspace import PLACEHOLDER

MAX_RESUME_BYTES = 10_000_000


class UnreadableResume(ValueError):
    pass


def read_resume(filename: str, content: bytes) -> str:
    if len(content) > MAX_RESUME_BYTES:
        raise UnreadableResume("The file is larger than 10 MB")
    suffix = Path(filename).suffix.lower()
    try:
        if suffix == ".docx":
            document = open_docx(io.BytesIO(content))
            lines = []
            for block in document.iter_inner_content():
                if hasattr(block, "rows"):
                    for row in block.rows:
                        cells = dict.fromkeys(c.text.strip() for c in row.cells)
                        lines.append("\n".join(filter(None, cells)))
                else:
                    bullet = "- " if block.style and "List" in (block.style.name or "") else ""
                    lines.append(bullet + block.text)
            text = "\n".join(lines)
        elif suffix == ".pdf":
            text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(content)).pages)
        elif suffix in (".txt", ".md"):
            text = content.decode("utf-8-sig", errors="replace")
        else:
            raise UnreadableResume("Use a .docx, .pdf, .txt or .md file")
    except UnreadableResume:
        raise
    except Exception as error:
        raise UnreadableResume(f"Could not read {suffix} file: {error}") from error
    if not text.strip():
        raise UnreadableResume("No text found; a scanned resume needs OCR first")
    return text


_SECTIONS = {
    "experience": r"(?:professional |work |relevant |career )?(?:experience|history)"
    r"|employment(?: history)?",
    "skills": r"(?:technical |core |key )?(?:skills|competencies)(?: (?:&|and) \w+)?|technologies",
    "education": r"education(?: (?:&|and) \w+)?",
    "other": r"summary|profile|objective|certifications?(?: .*)?|projects|publications|awards"
    r"|languages|interests|references|volunteer(?:ing)?(?: .*)?",
}
_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_POINT = (
    r"(?:(?:(?P<{0}m>[A-Za-z]{{3,9}})\.?,?\s+|(?P<{0}n>\d{{1,2}})/)?(?P<{0}y>(?:19|20)\d{{2}}))"
)
_RANGE = re.compile(
    _POINT.format("a")
    + r"\s*(?:-|–|—|to)\s*(?:"
    + _POINT.format("b")
    + r"|(?P<now>present|current|now))",
    re.I,
)
_SEPARATOR = re.compile(r"\s+(?:\||–|—|-|at|@)\s+|\s*[|•·\t]\s*|,\s+")


def _month(match: re.Match, side: str) -> date | None:
    name, number = match[f"{side}m"], match[f"{side}n"]
    month = 1
    if name:
        if name[:3].lower() not in _MONTHS:
            return None
        month = _MONTHS.index(name[:3].lower()) + 1
    elif number:
        month = int(number)
    return date(int(match[f"{side}y"]), month, 1) if 1 <= month <= 12 else None


def _split_sections(text: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {"header": []}
    current = "header"
    for line in (" ".join(raw.split()) for raw in text.splitlines()):
        if not line:
            continue
        name = next(
            (
                n
                for n, p in _SECTIONS.items()
                if re.fullmatch(rf"(?:{p}):?", line.strip("# *"), re.I)
            ),
            None,
        )
        if name:
            current = name
            sections.setdefault(current, [])
        else:
            sections.setdefault(current, []).append(line)
    return sections


# The last one is what Word's own bullet becomes in a PDF.
_BULLET = r"[-•*·▪●‣◦∙\uf0b7]\s*"


def _is_bullet(line: str) -> bool:
    return bool(re.match(_BULLET, line))


def _is_sentence(line: str) -> bool:
    """A duty rather than a title or an employer. PDFs often lose the bullets."""
    words = line.split()
    return "|" not in line and (len(words) > 9 or (len(words) > 4 and line.endswith(".")))


def doubts(content: FactContent) -> list[str]:
    """Signs that the resume was misread, for the candidate to look at."""
    found = []
    if PLACEHOLDER in content.model_dump_json():
        found.append("Something was not found in your resume. Please fill it in")
    if content.kind == "experience":
        if any(_is_sentence(t) or len(t) > 80 for t in (content.title, content.company)):
            found.append("The job title or the employer looks like a sentence")
        if content.title.lower() == content.company.lower():
            found.append("The job title and the employer are the same")
    if content.kind == "skill" and len(content.name.split()) > 4:
        found.append("This looks too long for a skill")
    return found


def _parse_experience(lines: list[str]) -> list[Experience]:
    title_like = [t.pattern for t in load_scoring().title_levels] + [
        r"\b(analyst|engineer|developer|consultant|specialist|scientist|coordinator|administrator)\b"
    ]
    roles: list[Experience] = []
    pending: list[str] = []
    for line in lines:
        match = _RANGE.search(line)
        if match and not _is_bullet(line):
            start = _month(match, "a")
            end = None if match["now"] else _month(match, "b")
            remainder = (line[: match.start()] + " " + line[match.end() :]).strip(" ,|()–—-")
            parts = [
                p.strip(" ,|()") for chunk in [*pending[-2:], remainder]
                for p in _SEPARATOR.split(chunk) if p and p.strip(" ,|()")
            ]  # fmt: skip
            pending = []
            if not start or not parts:
                continue
            title = next(
                (p for p in parts if any(re.search(t, p, re.I) for t in title_like)), parts[0]
            )
            company = next((p for p in parts if p != title), f"{PLACEHOLDER}: employer not found")
            if end and end < start:
                end = None
            roles.append(Experience(title=title, company=company, start=start, end=end))
        elif _is_bullet(line) and roles:
            roles[-1].highlights.append(re.sub(rf"^{_BULLET}", "", line))
            pending = []
        elif roles and _is_sentence(line):
            roles[-1].highlights.append(line)
            pending = []
        else:
            pending.append(line)
    return roles


def _parse_education(lines: list[str]) -> list[Education]:
    degrees = load_scoring().degrees
    found = []
    for i, line in enumerate(lines):
        level = next(
            (lvl for lvl in reversed(degrees) if re.search(degrees[lvl], line, re.I)), None
        )
        if level is None:
            continue
        nearby = [line, *lines[i + 1 : i + 2], *lines[max(i - 1, 0) : i]]
        school = next(
            (
                part.strip()
                for candidate in nearby
                for part in re.split(r"[,|–—]| - ", candidate)
                if re.search(r"\b(university|college|institute|school|academy)\b", part, re.I)
            ),
            f"{PLACEHOLDER}: institution not found",
        )
        subject = re.search(r"\b(?:in|of) (?!(?i:science|arts)\b)([A-Z][\w &]+)", line)
        found.append(
            Education(
                level=level, field=subject[1].strip() if subject else None, institution=school
            )
        )
    return found


def _parse_skills(lines: list[str], text: str) -> list[Skill]:
    taxonomy = load_taxonomy()
    names: dict[str, None] = {}
    for line in lines:
        line = re.sub(r"^[^:]{1,40}:\s*", "", re.sub(rf"^{_BULLET}", "", line))
        for item in re.split(r"[,;|•·]", line):
            if 1 <= len(item.split()) <= 5:
                names[taxonomy.canonical(item.strip(" ."))] = None
    for name, terms in taxonomy.terms.items():
        if any(contains_term(t, text, case_sensitive=t in taxonomy.case_sensitive) for t in terms):
            names[name] = None
    return [Skill(name=n) for n in names if n]


def make_slug(name: str, taken: Collection[str] = ()) -> str:
    """A short name for files and commands, different from all that are taken."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")[:44].strip("-")
    slug = slug if len(slug) >= 2 else "candidate"
    numbers = (f"{slug}-{n}" for n in itertools.count(2))
    return next(s for s in itertools.chain([slug], numbers) if s not in taken)


def draft_profile(text: str) -> ProfileFile:
    sections = _split_sections(text)
    header = sections["header"]
    email = re.search(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", text)
    phone = re.search(r"(?:\+?\d{1,3}[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}\b", text)
    name = next(
        (h.strip("# *") for h in header if re.fullmatch(r"[^\d@|:/]{3,60}", h.strip("# *"))),
        f"{PLACEHOLDER} Name",
    )
    experience = _parse_experience(sections.get("experience", []))
    education = _parse_education(sections.get("education", []))
    # Working for "Example Logistics" is not a skill in logistics.
    for owner in {*(e.company for e in experience), *(e.institution for e in education)}:
        text = text.replace(owner, " ")
    return ProfileFile(
        slug=make_slug(name),
        name=name.title() if name.isupper() else name,
        contact=Contact(email=email[0] if email else None, phone=phone[0] if phone else None),
        experience=experience,
        skills=_parse_skills(sections.get("skills", []), text),
        education=education,
    )


def profile_to_yaml(profile: ProfileFile) -> str:
    data = profile.model_dump(mode="json")
    for value in data.values():
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, dict):
                item.pop("kind", None)
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)


def profile_from_yaml(text: str) -> ProfileFile:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        where = f"near line {mark.line + 1}" if mark else "somewhere"
        raise ValueError(
            f"The profile text is not written correctly {where}. Check that line and the one above "
            "it: a space after each colon, the same indentation, and closed brackets and quotes"
        ) from error
    if not isinstance(data, dict):
        raise ValueError("The profile must be a YAML mapping")
    return ProfileFile.model_validate(data)
