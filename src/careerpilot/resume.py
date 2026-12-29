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
from careerpilot.schemas import (
    Certification,
    Contact,
    Education,
    Experience,
    FactContent,
    NeedsClassification,
    ProfessionalDevelopment,
    ProfessionalLink,
    ProfileFile,
    Publication,
    Skill,
)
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
                    rows = block.rows
                    headings = [
                        _section_name(cell.text.strip()) for cell in rows[0].cells
                    ] if rows else []
                    if (len({h for h in headings if h}) >= 2
                            and all(len(row.cells) == len(headings) for row in rows)):
                        seen = set()
                        for column in range(len(headings)):
                            for row in rows:
                                cell = row.cells[column]
                                if cell._tc not in seen:
                                    seen.add(cell._tc)
                                    lines.append(cell.text.strip())
                    else:
                        for row in rows:
                            seen = set()
                            for cell in row.cells:
                                if cell._tc not in seen:
                                    seen.add(cell._tc)
                                    lines.append(cell.text.strip())
                else:
                    bullet = "- " if block.style and "List" in (block.style.name or "") else ""
                    lines.append(bullet + block.text)
            # Text boxes are not exposed as document paragraphs by python-docx.
            textbox_text = []
            for node in document.element.body.xpath(".//w:txbxContent"):
                parts = node.xpath(".//w:t/text()")
                text = " ".join(" ".join(part.split()) for part in parts if part.strip())
                if text:
                    textbox_text.append(text)
            for text in textbox_text:
                if text not in "\n".join(lines):
                    lines.append(text)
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


def text_lines(text: str) -> list[str]:
    """The lines of a document, without empty ones and extra spaces."""
    return [line for raw in text.splitlines() if (line := " ".join(raw.split()))]


_SECTIONS = {
    "experience": r"(?:professional |work |relevant |career )?(?:experience|history)"
    r"|employment(?: history)?",
    "skills": r"(?:technical |core |key )?(?:skills|competencies)(?: (?:&|and) \w+)?|technologies",
    "education": r"(?:academic )?(?:education|qualifications|degrees|background)",
    "certifications": r"(?:professional )?(?:certifications?|certificates?|credentials?)",
    "professional_development": (
        r"professional (?:development|training)(?: (?:&|and) courses?)?|courses?|training"
    ),
    "publications": (
        r"(?:select|selected|research|peer[- ]reviewed|journal|conference)?\s*"
        r"(?:publications?|research publications?|journal articles?|conference papers?)"
    ),
    "links": r"(?:professional )?(?:links|profiles|online profiles)",
    "other": r"summary|profile|objective|projects|awards"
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
_DEGREES = {
    "doctorate": r"\b(?:ph\.?\s*d\.?|doctor(?:ate|al))\b",
    "master": r"\b(?:m\.?\s*sc\.?|m\.?\s*a\.?|m\.?\s*s\.?|master(?:'s|s)?|mba)\b",
    "bachelor": r"\b(?:b\.?\s*sc\.?|b\.?\s*a\.?|bachelor|undergraduate)\b",
    "associate": r"\b(?:associate(?:'s)?\s+degree)\b",
}
_SCHOOL = re.compile(r"\b(?:university|college|institute|school|academy)\b", re.I)


def _section_name(line: str) -> str | None:
    line = " ".join(line.split()).strip("# *")
    if re.fullmatch(
        r"(?:education|academic qualifications?|qualifications?)\s*(?:&|and)\s*"
        r"(?:professional\s+)?(?:qualifications?|certifications?|certificates?|credentials?|"
        r"development|training)\s*:?",
        line,
        re.I,
    ):
        return "education_and_certifications"
    return next(
        (n for n, p in _SECTIONS.items() if re.fullmatch(rf"(?:{p}):?", line, re.I)),
        None,
    )


def _degree_level(line: str) -> str | None:
    degrees = load_scoring().degrees
    return next(
        (level for level, pattern in _DEGREES.items() if re.search(pattern, line, re.I)),
        next((level for level in reversed(degrees) if re.search(degrees[level], line, re.I)), None),
    )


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
        name = _section_name(line)
        if name:
            current = name
            if name == "education_and_certifications":
                sections.setdefault("education", []).append("")
            else:
                sections.setdefault(current, []).append("")
        else:
            target = current
            if current == "education_and_certifications":
                if _degree_level(line):
                    target = "education"
                elif re.search(r"\b(certif(?:ied|ication|icate)|credential)\b", line, re.I):
                    target = "certifications"
                elif re.search(r"\b(course|training|workshop|seminar)\b", line, re.I):
                    target = "professional_development"
                elif _SCHOOL.search(line):
                    target = "education"
                else:
                    target = "qualifications_needing_classification"
            sections.setdefault(target, []).append(line)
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


_URL = re.compile(r"https?://[^\s|,;]+|www\.[a-z0-9.-]+\.[a-z]{2,}/?[^\s|,;]*", re.I)


def _parse_professional_links(lines: list[str], text: str) -> list[ProfessionalLink]:
    found: dict[str, ProfessionalLink] = {}
    for line in [*lines, text]:
        for url in _URL.findall(line):
            if "@" in url:
                continue
            normalized = (
                url if url.lower().startswith(("http://", "https://")) else f"https://{url}"
            )
            lower = normalized.lower()
            if "linkedin.com" in lower:
                label = "LinkedIn"
            elif "github.com" in lower:
                label = "GitHub"
            elif "orcid.org" in lower or "scholar.google" in lower:
                label = "Research profile"
            else:
                if line == text:
                    continue
                label = "Professional website"
            found[normalized.rstrip(".")] = ProfessionalLink(
                label=label, url=normalized.rstrip(".")
            )
    return list(found.values())


def _credential_parts(line: str) -> tuple[list[str], str | None]:
    original = line
    date_match = re.search(
        r"(?:,\s*|\s*[|;]\s*|\s+[–—-]\s+)"
        r"((?:19|20)\d{2}(?:-\d{1,2}(?:-\d{1,2})?)?|"
        r"[A-Za-z]+\s+\d{1,2},?\s+(?:19|20)\d{2}|"
        r"\d{1,2}\s+[A-Za-z]+\s+(?:19|20)\d{2}|"
        r"[A-Za-z]+\s+(?:19|20)\d{2})\s*$",
        line,
    )
    date_text = date_match.group(1) if date_match else None
    if date_match:
        line = line[:date_match.start()]
    parts = [
        p.strip()
        for p in re.split(r"\s*[|;]\s*|\s+[–—-]\s+|,\s+(?![^()]*\))", line)
        if p.strip()
    ]
    return (parts, date_text) if parts else ([original], None)


def _parse_certifications(lines: list[str]) -> list[Certification]:
    found = []
    for line in lines:
        cleaned = re.sub(rf"^{_BULLET}", "", line).strip()
        if not cleaned:
            continue
        parts, issued = _credential_parts(cleaned)
        parenthesized = re.fullmatch(r"(.+?)\s+\(([^)]+)\)", parts[0])
        name = parenthesized.group(1).strip() if parenthesized else (
            parts[0] if len(parts) <= 2 else cleaned
        )
        organization = (
            parenthesized.group(2).strip()
            if parenthesized
            else re.sub(r"^(?:certified|issued)\s+by\s+", "", parts[1], flags=re.I)
            if len(parts) == 2
            else None
        )
        found.append(Certification(name=name, organization=organization, issue_date=issued))
    return found


def _parse_professional_development(lines: list[str]) -> list[ProfessionalDevelopment]:
    found = []
    for line in lines:
        cleaned = re.sub(rf"^{_BULLET}", "", line).strip()
        if not cleaned:
            continue
        parts, completed = _credential_parts(cleaned)
        year = re.search(r"\b(?:19|20)\d{2}\b", completed or "")
        title = parts[0] if len(parts) <= 2 else cleaned
        provider = parts[1] if len(parts) == 2 else None
        topics = re.findall(r"\(([^)]{2,100})\)", cleaned)
        found.append(
            ProfessionalDevelopment(
                course_title=title,
                provider=provider,
                completion_year=int(year.group(0)) if year else None,
                completion_date=completed,
                topics=[t.strip() for t in topics],
            )
        )
    return found


def _separate_publications(lines: list[str]) -> tuple[list[str], list[str]]:
    entries, ambiguous = [], []
    for line in lines:
        if not line:
            continue
        urls = list(_URL.finditer(line))
        years = [
            match for match in re.finditer(r"(?<![\d/-])(?:19|20)\d{2}(?![\d/-])", line)
            if not any(url.start() <= match.start() < url.end() for url in urls)
        ]
        if len(years) < 2:
            entries.append(line)
            continue
        separators = [
            match for match in re.finditer(r"(?<=\.)\s*;\s*", line)
            if years[0].end() <= match.start() < years[-1].start()
        ]
        if len(separators) == len(years) - 1:
            positions = [0, *(separator.end() for separator in separators), len(line)]
            pieces = [
                line[start:end].strip(" ;")
                for start, end in zip(positions[:-1], positions[1:], strict=True)
            ]
            if all(len(re.findall(r"(?<![\d/-])(?:19|20)\d{2}(?![\d/-])", p)) == 1
                   for p in pieces):
                entries.extend(pieces)
                continue
        ambiguous.append(line)
    return entries, ambiguous


def _parse_publications(lines: list[str]) -> list[Publication]:
    found = []
    for line in lines:
        citation = re.sub(rf"^{_BULLET}", "", line).strip()
        if not citation:
            continue
        year_match = re.search(r"\b((?:19|20)\d{2})\b", citation)
        doi_match = re.search(r"(?:doi:\s*)?(10\.\d{4,9}/[^\s]+)", citation, re.I)
        url_match = re.search(r"https?://[^\s]+", citation, re.I)
        pages_match = re.search(r"\b(\d{1,5}\s*[–-]\s*\d{1,5})\b", citation)
        authors: list[str] = []
        title, journal, volume, issue = citation, None, None, None
        if year_match:
            prefix = citation[:year_match.start()].strip(" (,")
            suffix = citation[year_match.end():].lstrip(" ).,")
            structured = re.match(
                r"(?P<title>.+?)\.\s+(?P<journal>.+?)(?:,\s*|\s+)"
                r"(?P<volume>\d+)(?:\((?P<issue>[^)]+)\))?,?\s+"
                r"(?:pp?\.?\s*)?\d+\s*[–-]\s*\d+",
                suffix,
            )
            if structured:
                title = structured["title"]
                journal = structured["journal"].strip()
                volume, issue = structured["volume"], structured["issue"]
                authors = [
                    a.strip(" ,") for a in re.split(r";|\s+(?:and|&)\s+", prefix)
                    if a.strip(" ,")
                ]
        found.append(
            Publication(
                title=title,
                citation=citation,
                authors=authors,
                year=int(year_match.group(1)) if year_match else None,
                publication_name=journal,
                volume=volume,
                issue=issue,
                pages=pages_match.group(1) if pages_match else None,
                doi=doi_match.group(1).rstrip(".,") if doi_match else None,
                url=url_match.group(0).rstrip(".,") if url_match else None,
                publication_type="article" if year_match else "other",
            )
        )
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
    levels = {i: level for i, line in enumerate(lines) if (level := _degree_level(line))}
    schools = {}
    for i, line in enumerate(lines):
        parts = re.split(r"[,|–—]| - ", line)
        candidates = [p.strip() for p in parts if _SCHOOL.search(p) and not _degree_level(p)]
        if len(candidates) == 1:
            schools[i] = candidates[0]
    choices = {}
    for i in levels:
        if i in schools:
            choices[i] = [i]
        elif i - 1 in levels or i + 1 in levels:
            choices[i] = []
        else:
            choices[i] = [j for j in (i - 1, i + 1) if j in schools and j not in levels]

    def matching_size(degrees: set[int], excluded: tuple[int, int] | None = None) -> int:
        assigned: dict[int, int] = {}

        def assign(degree: int, seen: set[int]) -> bool:
            for school in choices[degree]:
                if (degree, school) == excluded or school in seen:
                    continue
                seen.add(school)
                if school not in assigned or assign(assigned[school], seen):
                    assigned[school] = degree
                    return True
            return False

        return sum(assign(degree, set()) for degree in sorted(degrees))

    by_school: dict[int, set[int]] = {}
    for degree, candidates in choices.items():
        for school in candidates:
            by_school.setdefault(school, set()).add(degree)
    remaining = set(choices)
    certain_schools: dict[int, int] = {}
    while remaining:
        component = {remaining.pop()}
        pending = list(component)
        while pending:
            for school in choices[pending.pop()]:
                for degree in by_school[school] & remaining:
                    remaining.remove(degree)
                    component.add(degree)
                    pending.append(degree)
        # A school is certain only if removing its pairing makes the best matching smaller.
        # Very large connected groups remain unassigned rather than risking deep recursion.
        if len(component) > 64:
            continue
        best = matching_size(component)
        for degree in component:
            certain = [
                school for school in choices[degree]
                if matching_size(component, (degree, school)) < best
            ]
            if len(certain) == 1:
                certain_schools[degree] = certain[0]
    found = []
    for i, level in levels.items():
        line = lines[i]
        school = (
            schools[certain_schools[i]]
            if i in certain_schools
            else f"{PLACEHOLDER}: institution not found"
        )
        subject = re.search(r"\b(?:in|of) (?!(?i:science|arts)\b)([A-Z][\w &]+)", line)
        field = subject[1].strip() if subject else None
        if re.search(r"\bMBA\b", line) and "MBA" not in (field or ""):
            field = f"MBA, {field}" if field else "MBA"  # The level alone would lose the name.
        found.append(Education(level=level, field=field, institution=school))
    return found


def _parse_skills(lines: list[str], text: str) -> list[Skill]:
    taxonomy = load_taxonomy()
    names: dict[str, None] = {}
    for line in lines:
        line = re.sub(r"^[^:]{1,40}:\s*", "", re.sub(rf"^{_BULLET}", "", line))
        for item in re.split(r"[,;|•·]", line):
            if 1 <= len(item.split()) <= 5:
                raw = item.strip(" .")
                canonical = taxonomy.canonical(raw)
                names[raw if canonical.casefold() == raw.casefold() else canonical] = None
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
    certifications = _parse_certifications(sections.get("certifications", []))
    professional_development = _parse_professional_development(
        sections.get("professional_development", [])
    )
    publication_lines, ambiguous_publications = _separate_publications(
        sections.get("publications", [])
    )
    publications = _parse_publications(publication_lines)
    professional_links = _parse_professional_links([*header, *sections.get("links", [])], text)
    needs_classification = [
        NeedsClassification(text=line, section=section)
        for section, lines in sections.items()
        if section
        not in (
            "header",
            "experience",
            "skills",
            "education",
            "certifications",
            "professional_development",
            "publications",
            "links",
        )
        for line in lines
        if 3 <= len(line.split())
    ]
    needs_classification.extend(
        NeedsClassification(text=line, section="publications") for line in ambiguous_publications
    )
    for line in sections.get("education", []):
        if not line or _degree_level(line):
            continue
        if not any(e.institution in line for e in education):
            needs_classification.append(NeedsClassification(text=line, section="education"))
    # Qualifications and citation titles are not assertions of skills.
    skill_text = "\n".join(
        line
        for section, lines in sections.items()
        if section not in (
            "education",
            "certifications",
            "professional_development",
            "publications",
            "links",
            "qualifications_needing_classification",
        )
        for line in lines
    )
    # Working for "Example Logistics" is not a skill in logistics.
    for owner in {*(e.company for e in experience), *(e.institution for e in education)}:
        skill_text = skill_text.replace(owner, " ")
    skill_text = _URL.sub(" ", skill_text)
    return ProfileFile(
        slug=make_slug(name),
        name=name.title() if name.isupper() else name,
        contact=Contact(email=email[0] if email else None, phone=phone[0] if phone else None),
        experience=experience,
        skills=_parse_skills(sections.get("skills", []), skill_text),
        education=education,
        certifications=certifications,
        professional_development=professional_development,
        publications=publications,
        professional_links=professional_links,
        needs_classification=needs_classification,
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
