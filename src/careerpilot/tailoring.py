"""Small, explained changes to the candidate's own resume for one job.

Only the summary and the skills can be changed, by fixed rules and from confirmed facts. Everything
else is protected, because a program cannot tell reliably which statement is an achievement. If
nothing would clearly help, nothing is suggested and the original is used.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

from careerpilot.claims import claim_problems, facts_behind, figures
from careerpilot.db import Fact, Job
from careerpilot.docx_text import (
    CannotChange,
    Measure,
    Paragraph,
    UnsupportedDocument,
    changed_words,
    differences,
    document_problem,
    measure,
    read_paragraphs,
    replace_text,
    words,
)
from careerpilot.matching.config import load_scoring, load_taxonomy
from careerpilot.schemas import Model, Tailoring
from careerpilot.text import contains_term, extract_requirements
from careerpilot.workspace import digest

Area = Literal["summary", "skills"]

# --- Sections ---------------------------------------------------------------------------

_KIND = r"(?:(?:professional|executive|career|personal|leadership|business)\s+)?"
_SUMMARY = _KIND + r"(?:summary|profile|overview|objective)(?:\s+of\s+qualifications)?|about me"
_SKILLS = (
    r"(?:(?:technical|core|key|professional|leadership|functional|relevant)\s+)*"
    r"(?:skills|competencies|expertise|strengths|proficiencies|technologies|areas of expertise)"
    r"(?:\s*(?:&|and|/)\s*\w+)?"
)
_OTHER = (
    r"(?:(?:professional|work|relevant|career|executive|additional|selected|key|board)\s+)*"
    r"(?:experience|history|employment(?: history)?|achievements|accomplishments|highlights"
    r"|education(?:\s*(?:&|and)\s*\w+)?|certifications?(?: .*)?|licenses(?: .*)?|projects"
    r"|publications|awards(?: .*)?|honors(?: .*)?|languages|interests|references|affiliations"
    r"|memberships|positions|service|volunteer(?:ing)?(?: .*)?|training|patents|speaking.*)"
)


def _named(text: str, pattern: str) -> bool:
    return bool(re.fullmatch(rf"(?:{pattern})\s*:?", " ".join(text.split()), re.I))


def find_areas(paragraphs: list[Paragraph]) -> dict[str, Area]:
    """Which paragraphs belong to the summary or the skills. Refuses if the sections are unclear."""
    named = {
        p.key: area
        for p in paragraphs
        for area, pattern in (("summary", _SUMMARY), ("skills", _SKILLS), ("other", _OTHER))
        if _named(p.text, pattern)
    }
    looks = {p.look for p in paragraphs if p.key in named}
    body = Counter(p.look for p in paragraphs if len(words(p.text)) > 8)
    if len(named) < 2 or looks & set(body):
        raise UnsupportedDocument("The sections of this resume cannot be recognized reliably")
    areas: dict[str, Area] = {}
    current = "other"
    for p in paragraphs:
        # An unknown heading looks like the others, and also ends the section.
        capitals = p.text.isupper() and len(p.text.split()) <= 6 and len(p.text) > 3
        if p.key in named:
            current = named[p.key]
        elif p.look in looks or capitals:
            current = "other"
        elif current != "other" and p.simple:
            areas[p.key] = current
    return areas


# --- Protection -------------------------------------------------------------------------

_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"“])")
_ACHIEVED = re.compile(
    r"\d|[$€£%]|\b(percent|led|leading|grew|grow\w*|increas\w+|reduc\w+|sav(?:ed|ing|ings)|cut"
    r"|deliver\w*|launch\w*|built|build\w*|transform\w*|turn(?:ed|around|ing)|won|award\w*"
    r"|achiev\w*|exceed\w*|generat\w*|drove|driv(?:e|es|ing)|improv\w*|restructur\w*|acquir\w*"
    r"|negotiat\w*|establish\w*|found(?:ed|er|ing)|creat\w+|scal(?:ed|ing)|manag(?:e|ed|es|ing)"
    r"|direct(?:ed|ing|s)|oversaw|overse\w+|doubl\w*|tripl\w*|halv\w*|million|billion|budget\w*"
    r"|revenue|profit\w*|ranked|record|certified|licensed)\b",
    re.I,
)


def split_sentences(text: str) -> list[str]:
    return [s for s in _SPLIT.split(text) if s]


def is_protected(sentence: str, facts: list[Fact]) -> bool:
    """An achievement, a figure, or a name, title or qualification from the candidate's history."""
    if _ACHIEVED.search(sentence) or figures(sentence):
        return True
    names = [
        f.content[key]
        for f in facts
        for key in ("company", "title", "institution")
        if f.kind in ("experience", "education") and f.content.get(key)
    ]
    names += [f.content["name"] for f in facts if f.kind == "certification"]
    names += load_taxonomy().certifications
    if any(contains_term(n, sentence) for n in names):
        return True
    return any(re.search(p, sentence, re.I) for p in load_scoring().degrees.values())


def _parts(text: str, area: Area | None) -> list[str]:
    """The units that stay or change as a whole: sentences, skills, or everything."""
    if area == "skills" and (skills := SkillList.read(text)):
        return list(skills.items)
    return split_sentences(text) if area == "summary" else [text]


def protected_parts(text: str, area: Area | None, facts: list[Fact]) -> list[str]:
    """What has to stay word for word, unless the candidate decides otherwise separately."""
    parts = _parts(text, area)
    if area == "summary" or (area == "skills" and SkillList.read(text)):
        return [p for p in parts if is_protected(p, facts)]
    return parts


def lost_parts(before: str, after: str, area: Area | None, facts: list[Fact]) -> list[str]:
    """Protected parts that are not there as a whole any more. Words added to one also change it."""
    left = Counter(protected_parts(before, area, facts)) - Counter(_parts(after, area))
    return list(left)


# --- Lists of skills --------------------------------------------------------------------


@dataclass(frozen=True)
class SkillList:
    """A line such as "Tools: SQL, Python, Tableau." """

    label: str
    items: tuple[str, ...]
    separator: str
    ending: str

    @classmethod
    def read(cls, text: str) -> SkillList | None:
        label = re.match(r"[^:,;|•·]{1,40}:\s+", text)
        body = text[label.end() :] if label else text
        ending = re.search(r"[.\s]*$", body)[0]
        body = body[: len(body) - len(ending)]
        separators, items, depth, start = [], [], 0, 0
        for match in re.finditer(r"[()]|\s*[,;|•·]\s*", body):
            if match[0] in "()":
                depth += 1 if match[0] == "(" else -1
            elif depth == 0:
                separators.append(match[0])
                items.append(body[start : match.start()])
                start = match.end()
        items.append(body[start:])
        regular = len(set(separators)) == 1 and len(items) >= 3 and depth == 0
        short = all(i.strip() and len(i.split()) <= 6 for i in items)
        if not regular or not short or re.match(r"(and|or|&)\s", items[-1], re.I):
            return None
        return cls(label[0] if label else "", tuple(items), separators[0], ending)

    def write(self, items: Iterable[str]) -> str:
        return self.label + self.separator.join(items) + self.ending


# --- Suggestions ------------------------------------------------------------------------


class Change(Model):
    """One change the candidate can accept or refuse. `after` shows it without the others."""

    id: str
    kind: Literal["order", "term", "sentence", "skill", "own"]
    paragraph: str
    before: str
    after: str
    reason: str
    fact_ids: list[int] = []
    # The candidate's own change to a protected statement. Needs a separate approval.
    protected: bool = False
    order: list[int] = []
    old: str = ""
    new: str = ""


def _change(kind: str, p: Paragraph, reason: str, **values) -> Change:
    draft = Change(id="", kind=kind, paragraph=p.key, before=p.text, after="", reason=reason,
                   **values)  # fmt: skip
    after = compose([p], [draft])[p.key]
    key = digest(kind, p.key, p.text, after)[:16]
    return draft.model_copy(update={"id": key, "after": after})


def _swap_term(text: str, old: str, new: str) -> str:
    return re.sub(rf"(?<![\w&]){re.escape(old)}(?![\w+#&])", lambda _: new, text, count=1)


def compose(paragraphs: Iterable[Paragraph], changes: Iterable[Change]) -> dict[str, str]:
    """The new text of every changed paragraph, with all these changes together."""
    changes, by_key = list(changes), {p.key: p for p in paragraphs}
    if any(c.paragraph not in by_key or by_key[c.paragraph].text != c.before for c in changes):
        raise CannotChange("Your resume has changed since this change was made")
    result = {}
    for key in dict.fromkeys(c.paragraph for c in changes):
        text, mine = by_key[key].text, [c for c in changes if c.paragraph == key]
        if own := [c for c in mine if c.kind == "own"]:
            result[key] = own[-1].new
            continue
        for c in (c for c in mine if c.kind == "sentence"):
            text = text.replace(c.old, c.new, 1)
        terms = [c for c in mine if c.kind == "term"]
        order = next((c.order for c in mine if c.kind == "order"), None)
        added = [c.new for c in mine if c.kind == "skill"]
        if (order or added) and (skills := SkillList.read(text)):
            items = [skills.items[i] for i in order or range(len(skills.items))] + added
            text = skills.write(items)
        for c in terms:
            text = _swap_term(text, c.old, c.new)
        result[key] = text
    return result


_COMMON = set(
    "about ability able across also being best both company does each every experience following "
    "from good great have having help into join like looking make many more most must need other "
    "over position preferred qualifications required requirements role should skills strong such "
    "team that their them they this through using very well what when where which while will with "
    "within work working year years your you're including candidate candidates responsible".split()
)


def topics(text: str) -> set[str]:
    """Words that say what a text is about."""
    found = re.findall(r"[a-z][a-z&+#-]{3,}", text.casefold())
    return {w.removesuffix("s") for w in found if w not in _COMMON} - _COMMON


def posting_topics(job: Job) -> set[str]:
    wanted = " ".join(r.text for r in extract_requirements(job.description)) or job.description
    return topics(f"{job.title} {wanted}")


def _names(fact: Fact) -> list[str]:
    """Every usual name of a confirmed skill."""
    taxonomy, c = load_taxonomy(), fact.content
    known = taxonomy.terms.get(taxonomy.canonical(c["name"]), [])
    return list(dict.fromkeys([c["name"], *c["aliases"], *known]))


def _mentions(term: str, text: str) -> bool:
    return contains_term(term, text, case_sensitive=term in load_taxonomy().case_sensitive)


def _order(p: Paragraph, job: Job) -> Change | None:
    skills = SkillList.read(p.text)
    if skills is None:
        return None
    taxonomy = load_taxonomy()
    asked = {}
    for n, item in enumerate(skills.items):
        names = [item, *taxonomy.terms.get(taxonomy.canonical(item), [])]
        places = [job.description.casefold().find(t.casefold()) for t in names
                  if _mentions(t, job.description)]  # fmt: skip
        if places:
            asked[n] = min(places)
    lead = 0
    while lead in asked:
        lead += 1
    behind = sorted((n for n in asked if n >= lead), key=asked.get)[:3]
    if not behind or max(behind) - lead < 2:
        return None  # Already near the front: moving it would not help the reader.
    first = [*range(lead), *sorted(behind)]
    order = first + [n for n in range(len(skills.items)) if n not in first]
    names = ", ".join(skills.items[n].strip() for n in sorted(behind))
    return _change("order", p, f"The posting asks for {names}, so this is read first.", order=order)


def _terms(p: Paragraph, area: Area, job: Job, facts: list[Fact], resume: str) -> list[Change]:
    found = []
    if area == "skills" and SkillList.read(p.text) is None:
        return []
    for fact in (f for f in facts if f.kind == "skill"):
        names = _names(fact)
        used = [n for n in names if _mentions(n, p.text)]
        wanted = [n for n in names if _mentions(n, job.description)]
        if not used or not wanted or any(_mentions(n, resume) for n in wanted):
            continue
        old = max(used, key=len)
        if area == "skills" and any(
            _mentions(old, i) and is_protected(i, facts) for i in SkillList.read(p.text).items
        ):
            continue
        if area == "summary" and any(
            _mentions(old, s) and is_protected(s, facts) for s in split_sentences(p.text)
        ):
            continue
        # The spelling in the resume, for the candidate's own words to stay recognizable.
        old = re.search(rf"(?<![\w&]){re.escape(old)}(?![\w+#&])", p.text, re.I)[0]
        new = re.search(rf"(?<![\w&]){re.escape(wanted[0])}(?![\w+#&])", job.description, re.I)[0]
        reason = f"The posting calls this “{new}”. It is the same skill."
        found.append(_change("term", p, reason, old=old, new=new, fact_ids=[fact.id]))
    return found


def _sentence(p: Paragraph, job: Job, facts: list[Fact], resume: str) -> Change | None:
    wanted = posting_topics(job)
    ready = [
        f for f in facts
        if f.kind == "statement" and f.content["use"] == "summary"
        and f.content["text"] not in resume
    ]  # fmt: skip
    free = [s for s in split_sentences(p.text) if not is_protected(s, facts)]
    if not ready or not free:
        return None
    best = max(ready, key=lambda f: len(topics(f.content["text"]) & wanted))
    weakest = min(free, key=lambda s: len(topics(s) & wanted))
    shared = topics(best.content["text"]) & wanted
    if len(shared) < max(3, len(topics(weakest) & wanted) + 2):
        return None
    reason = f"Your prepared sentence fits this posting better: {', '.join(sorted(shared)[:5])}."
    return _change("sentence", p, reason, old=weakest, new=best.content["text"], fact_ids=[best.id])


_NO_SKILLS = re.compile(r"certif|licen[sc]|language|education|award|interest|membership", re.I)
_LANGUAGES = set("english spanish french german italian portuguese chinese mandarin japanese "
                 "arabic hindi russian dutch polish greek korean".split())  # fmt: skip


def _takes_skills(p: Paragraph, facts: list[Fact]) -> bool:
    """A list of skills, not one of certifications or languages in the same section."""
    skills = SkillList.read(p.text)
    if skills is None or _NO_SKILLS.search(skills.label):
        return False
    certified = {f.content["name"].casefold() for f in facts if f.kind == "certification"}
    certified |= {c.casefold() for c in load_taxonomy().certifications}
    items = [i.strip().casefold() for i in skills.items]
    spoken = sum(i.split()[0] in _LANGUAGES for i in items)
    return not certified & set(items) and spoken < 2


def _missing_skills(p: Paragraph, job: Job, facts: list[Fact], resume: str) -> list[Change]:
    if SkillList.read(p.text) is None:
        return []
    found = []
    for fact in (f for f in facts if f.kind == "skill"):
        names = _names(fact)
        if any(_mentions(n, resume) for n in names):
            continue
        if wanted := [n for n in names if _mentions(n, job.description)]:
            reason = f"The posting asks for {wanted[0]}. You confirmed it, but it is not here."
            found.append(_change("skill", p, reason, new=wanted[0], fact_ids=[fact.id]))
    return found[:3]


@dataclass(frozen=True)
class Proposal:
    changes: list[Change] = field(default_factory=list)
    # Left out, because the change limit would be exceeded.
    too_many: int = 0
    # Why there is nothing to suggest.
    reason: str = ""


NOTHING = "No small change would clearly improve your resume for this posting."


def suggest(original: bytes, job: Job, facts: list[Fact], rules: Tailoring) -> Proposal:
    """What could be changed for this job. `facts` must contain confirmed facts only."""
    if rules.level == 0:
        return Proposal(reason="You chose to always use your original.")
    if problem := document_problem(original):
        return Proposal(reason=f"{problem}.")
    try:
        paragraphs = read_paragraphs(original)
        areas = find_areas(paragraphs)
    except UnsupportedDocument as error:
        return Proposal(reason=f"{error}.")
    resume = "\n".join(p.text for p in paragraphs)
    wanted: list[Change] = []
    for p in (p for p in paragraphs if p.key in areas):
        wanted += _terms(p, areas[p.key], job, facts, resume)
    skills = [p for p in paragraphs if areas.get(p.key) == "skills"]
    wanted += filter(None, (_order(p, job) for p in skills))
    if rules.level >= 2:
        lists = [p for p in skills if _takes_skills(p, facts)]
        wanted += _missing_skills(lists[-1], job, facts, resume) if lists else []
    for p in (p for p in paragraphs if areas.get(p.key) == "summary"):
        if change := _sentence(p, job, facts, resume):
            wanted.append(change)
            break
    chosen, seen = [], set()
    total = sum(len(words(p.text)) for p in paragraphs)
    for change in wanted:
        if change.id in seen:
            continue
        seen.add(change.id)
        if cost_of(paragraphs, [*chosen, change]) * 100 <= rules.maximum_change * total:
            chosen.append(change)
    left_out = len(seen) - len(chosen)
    if not chosen:
        reason = "Every useful change would exceed your limit." if left_out else NOTHING
        return Proposal(too_many=left_out, reason=reason)
    return Proposal(chosen, left_out)


def cost_of(paragraphs: list[Paragraph], changes: list[Change]) -> int:
    before = {p.key: p.text for p in paragraphs}
    return sum(changed_words(before[k], new) for k, new in compose(paragraphs, changes).items())


def own_change(original: bytes, key: str, text: str, facts: list[Fact]) -> Change:
    """The candidate's own wording, marked if it touches something protected."""
    paragraphs = read_paragraphs(original)
    paragraph = next((p for p in paragraphs if p.key == key), None)
    if paragraph is None or not paragraph.simple:
        raise ValueError("This text cannot be changed here")
    text = " ".join(text.split())
    if not text:
        raise ValueError("A statement cannot be removed here. Change your original instead")
    if text == paragraph.text:
        raise ValueError("Nothing was changed")
    try:
        area = find_areas(paragraphs).get(key)
    except UnsupportedDocument:
        area = None
    return _change(
        "own", paragraph, "Your own change.", new=text,
        protected=bool(lost_parts(paragraph.text, text, area, facts)),
        fact_ids=facts_behind(text, facts, known=paragraph.text),
    )  # fmt: skip


# --- Checking the finished document -----------------------------------------------------


@dataclass(frozen=True)
class Checked:
    measure: Measure
    problems: list[str]
    # Figures the candidate changed in a protected statement, to be looked at once more.
    altered: list[str]


def check(
    original: bytes, finished: bytes, changes: list[Change], facts: list[Fact], rules: Tailoring
) -> Checked:
    """Independent of how the document was made: compare the files, then judge each difference."""
    paragraphs = read_paragraphs(original)
    expected = compose(paragraphs, changes)
    problems = differences(original, finished, expected)
    size = measure(original, finished)
    if not size.within(rules.maximum_change):
        problems.append(
            f"{size.percent:.1f}% of the words changed; your limit is {rules.maximum_change:g}%"
        )
    if changes and rules.level < (2 if any(c.kind in ("skill", "own") for c in changes) else 1):
        problems.append("Your settings do not allow these changes")
    try:
        areas = find_areas(paragraphs)
    except UnsupportedDocument:
        areas = {}
    now = {p.key: p.text for p in read_paragraphs(finished)}
    altered: list[str] = []
    for p in paragraphs:
        new = now.get(p.key, "")
        if new == p.text:
            continue
        mine = [c for c in changes if c.paragraph == p.key]
        area, own = areas.get(p.key), any(c.kind == "own" for c in mine)
        lost = lost_parts(p.text, new, area, facts)
        if lost and not any(c.protected for c in mine):
            problems.append(f"A protected statement has changed: {lost[0][:100]}")
        gone, came = figures(p.text) - figures(new), figures(new) - figures(p.text)
        if (gone or came) and any(c.protected for c in mine):
            altered.append(f"{', '.join(gone) or 'nothing'} → {', '.join(came) or 'nothing'}")
        elif gone:
            problems.append(f"A figure is missing: {', '.join(gone)}")
        before = SkillList.read(p.text) if area == "skills" and not own else None
        if before:
            after = SkillList.read(new)
            renamed = {_swap_term(i, c.old, c.new) for c in mine if c.kind == "term"
                       for i in before.items}  # fmt: skip
            swapped = {i for c in mine if c.kind == "term" for i in before.items
                       if _swap_term(i, c.old, c.new) != i}  # fmt: skip
            items = set(after.items) if after else set()
            if missing := set(before.items) - items - swapped:
                problems.append(f"A skill is missing: {', '.join(sorted(missing))}")
            added = {c.new for c in mine if c.kind == "skill"}
            if extra := items - set(before.items) - renamed - added:
                problems.append(f"A skill was added: {', '.join(sorted(extra))}")
        problems += claim_problems(new, facts, known=p.text)
    return Checked(size, list(dict.fromkeys(problems)), altered)


def apply(original: bytes, changes: list[Change]) -> bytes:
    return replace_text(original, compose(read_paragraphs(original), changes))
