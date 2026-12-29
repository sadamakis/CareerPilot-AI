"""Cover letters for one job, put together from confirmed facts.

Results are quoted exactly as the candidate confirmed them. From an earlier letter only the
greeting, the ending and the length are taken, and sentences the candidate marked as reusable.
Imitating a tone would need a language model, so that is left to the candidate, who can edit it all.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from importlib.resources import files
from string import Template

from docx import Document as new_docx

from careerpilot.answers import skills_mentioned
from careerpilot.claims import claim_problems, facts_behind, other_titles, unknown_names
from careerpilot.db import Document, Fact, Job, JobDocument
from careerpilot.resume import text_lines
from careerpilot.supporting import text_of
from careerpilot.tailoring import posting_topics, topics
from careerpilot.text import contains_term
from careerpilot.versions import approved_version, save_version
from careerpilot.workspace import CandidateWorkspace

_GREETING = "Dear Hiring Team,"
_ENDING = "Sincerely,"
# A greeting with a name was meant for somebody else.
_GENERAL_GREETING = re.compile(
    r"(dear|to|hello|good (morning|day))\b[^.]{0,40}\b(hiring|recruit\w*|selection|search|talent)"
    r"(\s+(team|manager|committee|department|leader|partner))?\s*[,:]?|dear sir or madam\s*[,:]?",
    re.I,
)
_KNOWN_ENDING = re.compile(
    r"(sincerely|kind regards|best regards|warm regards|regards|respectfully|best|with best "
    r"regards|yours (sincerely|faithfully|truly)|thank you)( yours)?\s*,?", re.I
)  # fmt: skip


# --- Style ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Style:
    greeting: str = _GREETING
    ending: str = _ENDING
    results: int = 3


def style_of(text: str) -> Style:
    """What can be taken from an earlier letter without taking its content."""
    lines = text_lines(text)
    greeting = next((x for x in lines if _GENERAL_GREETING.fullmatch(x)), _GREETING)
    ending = next((x for x in reversed(lines) if _KNOWN_ENDING.fullmatch(x)), _ENDING)
    return Style(
        greeting.rstrip(" ,:") + ",", ending.rstrip(" ,") + ",", 2 if len(text.split()) < 200 else 3
    )


# --- Writing ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Draft:
    text: str
    # Which result was chosen, and why.
    reasons: list[str] = field(default_factory=list)


def _of(facts: list[Fact], kind: str) -> list[dict]:
    return [f.content for f in facts if f.kind == kind]


def _current(facts: list[Fact]) -> dict | None:
    roles = [r for r in _of(facts, "experience") if r["end"] is None]
    return max(roles, key=lambda r: r["start"], default=None)


def _name(facts: list[Fact]) -> str:
    return next((c["name"] for c in _of(facts, "contact")), "")


def _asked_skills(job: Job, facts: list[Fact]) -> str:
    """Confirmed skills the posting asks for, in the posting's words."""
    names = []
    for fact in skills_mentioned(job.description, facts)[:6]:
        known = (fact.content["name"], *fact.content["aliases"])
        names.append(next(n for n in known if contains_term(n, job.description)))
    return ", ".join(names)


def standard_letter(job: Job, facts: list[Fact]) -> Draft:
    """The short letter: position, present job and matching skills."""
    values = {"title": job.title, "company": job.company or "your company"}
    if name := _name(facts):
        values["name"] = name
    if current := _current(facts):
        values |= {"current_title": current["title"], "current_company": current["company"]}
    if names := _asked_skills(job, facts):
        values["skills"] = names
    template = files("careerpilot").joinpath("defaults", "cover_letter.txt")
    paragraphs = []
    for paragraph in template.read_text(encoding="utf-8").split("\n\n"):
        try:
            paragraphs.append(Template(" ".join(paragraph.split())).substitute(values))
        except KeyError:
            continue  # No confirmed fact supports this paragraph.
    return Draft("\n\n".join(paragraphs))


@dataclass(frozen=True)
class Result:
    """Something the candidate achieved, exactly as they confirmed it."""

    text: str
    # What it has in common with the posting. Empty if nothing obvious.
    why: str = ""


def results_for(job: Job, facts: list[Fact]) -> list[Result]:
    """All confirmed results, those that share most with the posting first."""
    found = [(h, r["company"]) for r in _of(facts, "experience") for h in r["highlights"]]
    found += [(a["text"], a["company"]) for a in _of(facts, "accomplishment")]
    asked = {f.content["name"] for f in skills_mentioned(job.description, facts)}
    wanted, ranked = posting_topics(job), []
    for number, (text, company) in enumerate(found):
        shared = [f.content["name"] for f in skills_mentioned(text, facts)]
        shared = [s for s in shared if s in asked]
        named = " ".join(shared).casefold()
        about = sorted(w for w in topics(text) & wanted if w not in named)
        where = f" ({company})" if company and company.casefold() not in text.casefold() else ""
        result = Result(
            text.rstrip(" .") + where + ".", ", ".join(dict.fromkeys([*shared, *about]))
        )
        score = 2 * len(shared) + len(about)
        ranked.append((-score, not re.search(r"\d", text), number, result))
    return [result for *_, result in sorted(ranked, key=lambda r: r[:3])]


def letter_for(
    job: Job, facts: list[Fact], style: Style | None = None, chosen: list[str] | None = None
) -> Draft:
    """A letter for this job. `facts` must contain confirmed facts only.

    `chosen`: the results the candidate wants. Without it, those that fit the posting.
    """
    style, known = style or Style(), results_for(job, facts)
    if chosen is None:
        results = [r for r in known if r.why][: style.results]
    else:
        results = [r for r in known if r.text in chosen]
    opening = f"I am writing to apply for the {job.title} position"
    opening += f" at {job.company}." if job.company else "."
    if current := _current(facts):
        opening += f" I am currently {current['title']} at {current['company']}."
    parts = [style.greeting, opening]
    wanted = posting_topics(job)
    own = [s["text"] for s in _of(facts, "statement") if s["use"] == "letter"]
    own.sort(key=lambda s: -len(topics(s) & wanted))
    if own:
        parts.append(" ".join(own[:2]))
    if results:
        parts.append("Some of my results that are relevant to this role:")
        parts.append("\n".join(f"- {r.text}" for r in results))
    if names := _asked_skills(job, facts):
        parts.append(f"I also bring these skills from your posting: {names}.")
    parts.append(
        "I would welcome the opportunity to discuss the role. Thank you for your consideration."
    )
    parts.append(f"{style.ending}\n{_name(facts)}".strip())
    reasons = [f"{r.text} The posting also mentions: {r.why}." for r in results if r.why]
    return Draft("\n\n".join(parts), reasons)


# --- Checking ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LetterCheck:
    # Claims without support. The letter cannot be made.
    problems: list[str]
    # Things only the candidate can judge.
    warnings: list[str]


def check_letter(text: str, job: Job, facts: list[Fact]) -> LetterCheck:
    if not text.strip():
        return LetterCheck(["The letter is empty"], [])
    position = f"{job.title} {job.company or ''}"
    above, body = _letterhead(text)
    claims = _without_position(_without_contact(body, facts), job)
    problems, warnings = claim_problems(claims, facts, letter=True), []
    if above:
        warnings.append(f"Please check the lines above the greeting: {' / '.join(above)}")
    if titles := other_titles(claims, facts):
        warnings.append(f"Please check these titles: {', '.join(titles)}")
    if job.company and job.company.casefold() not in text.casefold():
        warnings.append(f"The letter does not mention {job.company}")
    lines = [re.sub(r"^- ", "", line) for line in text_lines(text)][len(above) :]
    if lines and re.match(r"(dear|hello|to)\b", lines[0], re.I):
        if not _GENERAL_GREETING.fullmatch(lines[0]):
            warnings.append(f"Is this the right person? {lines[0]}")
        lines = lines[1:]
    known = f"{position} {job.description} {job.location or ''} {_ENDING}"
    names = [n for line in lines for n in unknown_names(line, facts, known)]
    if names:
        warnings.append(f"Please check these names: {', '.join(dict.fromkeys(names))}")
    return LetterCheck(problems, warnings)


def _letterhead(text: str) -> tuple[list[str], str]:
    """Date and addresses above the greeting, and the letter after it. Neither has claims."""
    lines = text.splitlines()
    for number, line in enumerate(lines[:20]):
        if re.match(r"\s*(dear|hello|to)\b.{0,80}[,:]\s*$", line, re.I):
            return [x.strip() for x in lines[:number] if x.strip()], "\n".join(lines[number + 1 :])
    return [], text


def _without_contact(text: str, facts: list[Fact]) -> str:
    """Confirmed contact details, as they are written under the signature."""
    for contact in _of(facts, "contact"):
        for value in filter(None, (contact["phone"], contact["email"], *contact["links"])):
            text = text.replace(value, " ")
    return text


def _without_position(text: str, job: Job) -> str:
    """Naming the position is no claim. The same words elsewhere are one, as in "expert in SAP"."""
    title = re.escape(job.title)
    named = [
        rf"{title}\s+(?:position|role|job|opening|vacancy)\b",
        rf"\b(?:role|position) of {title}",
    ]
    if job.company:
        named.append(rf"\b(?:at|join|joining)\s+{re.escape(job.company)}(?!\w)")
    for pattern in named:
        text = re.sub(pattern, " ", text, flags=re.I)
    return text


# Details that say little about which fact a text is based on.
_TOO_GENERAL = {"kind", "use", "level", "domains", "links", "aliases", "currency", "period"}
_WORK_RIGHTS = re.compile(
    r"\bsponsor|authori[sz]ed to work|right to work|work permit|\bvisa\b", re.I
)


def supporting_facts(text: str, facts: list[Fact]) -> list[int]:
    """The confirmed facts this letter uses. If one of them changes, its approval ends."""
    low = " ".join(text.split()).casefold()

    def has(value: object) -> bool:
        words = " ".join(value.split()).rstrip(" .").casefold() if isinstance(value, str) else ""
        return len(words) > 2 and bool(re.search(rf"(?<!\w){re.escape(words)}(?!\w)", low))

    behind = {*facts_behind(text, facts), *(f.id for f in skills_mentioned(text, facts))}
    if _WORK_RIGHTS.search(text):
        behind |= {f.id for f in facts if f.kind == "work_authorization"}
    used = []
    for f in facts:
        details = [v for k, v in f.content.items() if k not in _TOO_GENERAL]
        values = [x for v in details for x in (v if isinstance(v, list) else [v])]
        if f.id in behind or any(map(has, values)):
            used.append(f.id)
    return used


# --- Keeping ----------------------------------------------------------------------------


def letter_document(text: str) -> bytes:
    from careerpilot.automation.documents import to_bytes

    document = new_docx()
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        plain = [line for line in lines if not line.startswith("- ")]
        if plain:
            paragraph = document.add_paragraph(plain[0])
            for line in plain[1:]:
                paragraph.add_run().add_break()
                paragraph.add_run(line)
        for line in lines:
            if line.startswith("- "):
                document.add_paragraph(line[2:], style="List Bullet")
    return to_bytes(document)


def make_letter(ws: CandidateWorkspace, job: Job, text: str) -> JobDocument:
    """Keep this letter as a version for this job. It still has to be approved."""
    text = "\n".join(line.rstrip() for line in text.strip().splitlines())
    facts = ws.facts("verified")
    checked = check_letter(text, job, facts)
    if checked.problems:
        raise ValueError(
            f"This letter cannot be used: {'; '.join(checked.problems)}. Correct it, or confirm "
            "the fact first on the page My facts or Additional information"
        )
    name = "-".join(ws.candidate.name.split())
    return save_version(
        ws, job, "cover_letter", f"{name}-Cover-Letter.docx", letter_document(text),
        {"text": text, "warnings": checked.warnings}, fact_ids=supporting_facts(text, facts),
    )  # fmt: skip


def approved_text(ws: CandidateWorkspace, job: Job) -> str | None:
    row = approved_version(ws, job, "cover_letter")
    return row.details["text"] if row else None


def earlier_style(ws: CandidateWorkspace, document: Document | None) -> Style:
    return style_of(text_of(ws, document)) if document else Style()
