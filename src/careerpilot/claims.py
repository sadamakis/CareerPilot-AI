"""Does a text claim something the candidate has not confirmed?

This finds figures, results, skills, qualifications, titles and names without support. It cannot
judge meaning, so the candidate always reads and approves the finished text.
"""

from __future__ import annotations

import re
from collections import Counter

from careerpilot.ai import describe_fact
from careerpilot.db import Fact
from careerpilot.matching.config import load_scoring, load_taxonomy
from careerpilot.text import contains_term

# --- Figures ----------------------------------------------------------------------------

_SMALL = (
    "two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen"
).split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_WRITTEN = re.compile(
    r"(?<!these )(?<!those )(?<!the )\b(?:"
    r"(?P<one>an?|one)(?=\s+(?:hundred|thousand|million|billion)\b)"
    rf"|(?P<tens>{'|'.join(_TENS)})(?:[- ](?P<ones>one|{'|'.join(_SMALL[:8])}))?"
    rf"|(?P<small>{'|'.join(_SMALL)}))\b",
    re.I,
)
_CURRENCIES = {"usd": "$", "eur": "€", "gbp": "£", "cad": "cad", "aud": "aud", "chf": "chf"}
# Digits inside a name, such as B2B or COVID-19, are no figure. Letters right after a number are its
# unit, even if it is not known here: 50bps and 90bps are different claims.
_FIGURE = re.compile(
    rf"(?:(?P<sign>[$€£]|\b(?:{'|'.join(_CURRENCIES)}))\s?|(?<![A-Za-z\d])(?<![A-Za-z]-)(?<!\d[.,]))"
    r"(?P<number>(?:(?<!\w)-)?(?>\d(?:[\d,.]*\d)?))"
    r"(?:\s?(?P<unit>%|percentage\s+points?\b|basis\s+points?\b|bps\b|percent\b|pct\b|points?\b"
    r"|trillions?\b|tn\b|billions?\b|bn\b|b\b(?!&)|millions?\b|mil\b|mn\b|mm\b|m\b(?!&)"
    r"|thousands?\b|k\b|x\b|hundred\b)|(?P<other>[A-Za-z]+))?",
    re.I,
)
_UNITS = {
    "percent": "%", "pct": "%", "percentagepoint": "points", "point": "points", "basispoint": "bps",
    "trillion": "tn", "billion": "b", "bn": "b", "million": "m", "mil": "m", "mn": "m", "mm": "m",
    "thousand": "k", "st": "th", "nd": "th", "rd": "th", "yr": "", "yrs": "", "year": "",
}  # fmt: skip


def _unit(text: str | None) -> str:
    unit = "".join((text or "").casefold().split())
    return _UNITS.get(unit, _UNITS.get(unit.removesuffix("s"), unit))


def _in_digits(match: re.Match) -> str:
    if match["one"]:
        return "1"
    if match["small"]:
        return str(_SMALL.index(match["small"].casefold()) + 2)
    tens = 10 * _TENS.index(match["tens"].casefold()) + 20
    ones = (match["ones"] or "").casefold()
    return str(tens + (["", "one", *_SMALL].index(ones)))


def figures(text: str) -> Counter[str]:
    """Every figure with its currency and unit, written in one way. "Twelve" is 12."""
    text = _WRITTEN.sub(_in_digits, text)
    return Counter(
        _CURRENCIES.get((m["sign"] or "").casefold(), m["sign"] or "")
        + m["number"]
        + _unit(m["unit"] or m["other"])
        for m in _FIGURE.finditer(text)
    )


# --- Other claims -----------------------------------------------------------------------

# Results in words. "Doubled revenue" is as much a figure as "+100%".
_RESULT = re.compile(
    r"\b(?:(?P<stem>doubl|tripl|quadrupl|halv|award)\w*|half|dozens?|hundreds|thousands|millions"
    r"|billions|largest|first-ever)\b",
    re.I,
)
_TITLE = re.compile(
    r"\b(chief(?:\s+\w+){1,3}\s+officer|c[efiot]o|(?:senior\s+|executive\s+)?vice\s+president"
    r"|[se]?vp|president|(?:managing\s+|senior\s+)?director|head\s+of\s+\w+)\b",
    re.I,
)
_ABOUT_ME = re.compile(r"\b(?:as|am|was|became|been|i'm)\s+(?:[\w,]+\s+){0,3}$", re.I)
# Skills that are ordinary words as well. Written small they only count next to words like "expert".
_ORDINARY = set(
    "excel go spark access rust swift word react express chef puppet epic lean agile".split()
)
_EXPERT = (
    r"\b(?:proficien\w+|expert\w*|experienced?|skill\w*|knowledge|fluent\w*|certified|trained)"
    r"\W+(?:\w+\W+){0,3}"
)
_BUSINESS_MASTER = re.compile(r"\bMBA\b|master of business administration", re.I)


def _names_skill(term: str, text: str) -> bool:
    if term.casefold() not in _ORDINARY:
        return contains_term(term, text)
    return any(contains_term(t, text, case_sensitive=True) for t in (term, term.upper())) or bool(
        re.search(rf"{_EXPERT}{re.escape(term)}\b", text, re.I)
    )


def _claims(text: str) -> dict[tuple[str, str], str]:
    """(kind, normalized claim) -> how to show it."""
    found = {("figure", f): f for f in figures(text)}
    for match in _RESULT.finditer(text):
        stem = (match["stem"] or match[0]).casefold()
        found["result", {"half": "halv"}.get(stem, stem)] = match[0]
    for match in _TITLE.finditer(text):
        found["title", " ".join(match[0].casefold().split())] = match[0]
    taxonomy = load_taxonomy()
    for name, terms in taxonomy.terms.items():
        if any(_names_skill(t, text) for t in terms):
            found["skill", name] = name
    for name in taxonomy.certifications:
        if contains_term(name, text, case_sensitive=True):
            found["certification", name] = name
    if match := _BUSINESS_MASTER.search(text):
        found["degree", "business"] = match[0]
    text = re.sub("undergraduate", "bachelor", text, flags=re.I)  # It contains "graduate degree".
    for level, pattern in load_scoring().degrees.items():
        if match := re.search(pattern, text, re.I):
            found["degree", level] = match[0]
    return found


def _evidence(facts: list[Fact], known: str = "") -> set[tuple[str, str]]:
    """What the facts support. Capital letters do not matter here."""
    text = f"{evidence_of(facts)}\n{known}"
    found = set(_claims(text))
    for name, terms in load_taxonomy().terms.items():
        if any(contains_term(t, text) or t.casefold() in text.casefold().split() for t in terms):
            found.add(("skill", name))
    for fact in facts:
        if fact.kind == "education":
            found.add(("degree", fact.content["level"]))
            subject = (fact.content["field"] or "").casefold()
            if fact.content["level"] == "master" and re.search(r"business admin|\bmba\b", subject):
                found.add(("degree", "business"))
    return found


def _supports(evidence: set[tuple[str, str]], claim: tuple[str, str]) -> bool:
    if claim in evidence:
        return True
    kind, value = claim
    # Leaving out the currency claims nothing more. Another one would.
    return kind == "figure" and any(("figure", sign + value) in evidence for sign in "$€£")


def evidence_of(facts: list[Fact]) -> str:
    names = [f.content["name"] for f in facts if f.kind == "contact"]
    texts = [f.content["text"] for f in facts if f.kind == "statement"]
    aliases = [a for f in facts if f.kind == "skill" for a in f.content["aliases"]]
    return "\n".join([*filter(None, map(describe_fact, facts)), *names, *texts, *aliases])


def _unsupported(text: str, facts: list[Fact], known: str = "") -> dict[tuple[str, str], str]:
    evidence = _evidence(facts, known)
    return {c: shown for c, shown in _claims(text).items() if not _supports(evidence, c)}


def _about_the_writer(title: str, text: str) -> bool:
    return any(
        _ABOUT_ME.search(text[: m.start()]) for m in re.finditer(re.escape(title), text, re.I)
    )


def claim_problems(
    text: str, facts: list[Fact], known: str = "", *, letter: bool = False
) -> list[str]:
    """What the text claims without support by confirmed facts or by `known`, the text before.

    A `letter` may mention other people's titles, as in "I report to the CFO".
    """
    missing = [
        shown for (kind, _), shown in _unsupported(text, facts, known).items()
        if kind != "title" or not letter or _about_the_writer(shown, text)
    ]  # fmt: skip
    found = [f"{shown}: not in your confirmed facts" for shown in dict.fromkeys(missing)]
    masters = any(f.kind == "education" and f.content["level"] == "master" for f in facts)
    if masters and any(_BUSINESS_MASTER.match(shown) for shown in missing):
        found.append('If your degree is an MBA, write "MBA" as its subject on the page My facts')
    return found


def other_titles(text: str, facts: list[Fact]) -> list[str]:
    """Titles in a letter that seem to belong to somebody else. The candidate should look."""
    return [
        shown for (kind, _), shown in _unsupported(text, facts).items()
        if kind == "title" and not _about_the_writer(shown, text)
    ]  # fmt: skip


def facts_behind(text: str, facts: list[Fact], known: str = "") -> list[int]:
    """The facts that support a claim in this text and not in `known`. All of them, not just one."""
    before = _claims(known)
    claims = [c for c in _claims(text) if c not in before]
    found = []
    for fact in facts:
        evidence = _evidence([fact])
        if any(_supports(evidence, c) for c in claims):
            found.append(fact.id)
    return found


# --- Names ------------------------------------------------------------------------------

_NAME = re.compile(r"(?<![.!?]\s)(?<!^)\b[A-Z][\w&'-]+(?:\s+(?:of|and|&|the)?\s*[A-Z][\w&'-]+)*")


def unknown_names(text: str, facts: list[Fact], known: str = "") -> list[str]:
    """Names the candidate should look at, because nothing explains them."""
    evidence = f"{evidence_of(facts)}\n{known}".casefold()
    names = [" ".join(m[0].split()) for m in _NAME.finditer(text)]
    return [n for n in dict.fromkeys(names) if n.casefold() not in evidence and n != "I"]
