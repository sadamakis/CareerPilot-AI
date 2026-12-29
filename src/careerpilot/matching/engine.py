"""Deterministic candidate-job evaluation.

A pure function of (posting, profile, facts, rules): no database, network, clock surprises or
AI. The same inputs always give the same explained result, which is what lets a score be
trusted as an input to automatic authorization.

The engine never guesses. Text it cannot interpret becomes UNCERTAIN, which lowers confidence.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from pydantic import TypeAdapter

from careerpilot.matching.config import ScoringConfig, load_scoring, load_taxonomy
from careerpilot.schemas import (
    CandidateProfile,
    CompensationPreference,
    DimensionResult,
    Education,
    EvaluationResult,
    Experience,
    FactContent,
    Importance,
    JobPosting,
    Match,
    Requirement,
    RequirementResult,
    RoleType,
    Salary,
)
from careerpilot.text import contains_term, enrich, extract_requirements

_FACT = TypeAdapter(FactContent)
_WORST_FIRST = [Match.MISSING, Match.UNCERTAIN, Match.TRANSFERABLE, Match.MET]


@dataclass(frozen=True)
class KnownFact:
    id: int
    verified: bool
    content: FactContent

    @classmethod
    def parse(cls, fact_id: int, status: str, content: dict) -> KnownFact:
        return cls(fact_id, status == "verified", _FACT.validate_python(content))


# --- Candidate evidence -----------------------------------------------------------------


def _years(roles: Iterable[Experience], today: date) -> float:
    """Total time covered, counting overlapping roles once."""
    spans = sorted((r.start, min(r.end or today, today)) for r in roles)
    days, covered_to = 0, date.min
    for start, end in spans:
        start = max(start, covered_to)
        if end > start:
            days += (end - start).days
            covered_to = end
    return round(days / 365.25, 1)


class Evidence:
    """Verified facts, indexed for lookup. Unverified facts can only yield UNCERTAIN."""

    def __init__(self, facts: Iterable[KnownFact], today: date):
        self.today = today
        self.taxonomy = load_taxonomy()
        facts = list(facts)
        self.verified = [f for f in facts if f.verified]
        self.unverified = [f for f in facts if not f.verified]
        self.skills = self._index_skills(self.verified)
        self.unverified_skills = self._index_skills(self.unverified)
        self.roles = [f for f in self.verified if isinstance(f.content, Experience)]

        self.vocabulary = {name: list(terms) for name, terms in self.taxonomy.terms.items()}
        for fact in facts:
            if fact.content.kind == "skill":
                name = self.taxonomy.canonical(fact.content.name)
                terms = self.vocabulary.setdefault(name, [name])
                terms += [t for t in (fact.content.name, *fact.content.aliases) if t not in terms]

    def _index_skills(self, facts: list[KnownFact]) -> dict[str, KnownFact]:
        return {
            self.taxonomy.canonical(f.content.name): f for f in facts if f.content.kind == "skill"
        }

    def of_kind(self, kind: str, *, verified: bool = True) -> list[KnownFact]:
        pool = self.verified if verified else self.unverified
        return [f for f in pool if f.content.kind == kind]

    def skills_in(self, text: str) -> list[str]:
        found = [
            name
            for name, terms in self.vocabulary.items()
            if any(
                contains_term(t, text, case_sensitive=t in self.taxonomy.case_sensitive)
                for t in terms
            )
        ]
        # "SQL Server" should not also count as "SQL".
        return [
            n
            for n in found
            if not any(n != o and re.search(rf"\b{re.escape(n)}\b", o) for o in found)
        ]

    def match_skill(self, name: str) -> tuple[Match, str, list[int]]:
        if fact := self.skills.get(name):
            return Match.MET, f"{name} is a confirmed skill", [fact.id]
        if fact := self.unverified_skills.get(name):
            return Match.UNCERTAIN, f"{name} is in the profile but not confirmed", [fact.id]
        if group := self.taxonomy.group_of.get(name):
            for other, fact in self.skills.items():
                if self.taxonomy.group_of.get(other) == group:
                    return Match.TRANSFERABLE, f"No {name}, but {other} is related", [fact.id]
        return Match.MISSING, f"{name} is not in the confirmed profile", []


# --- Requirement interpretation ---------------------------------------------------------

_NUMBER_WORDS = {
    word: n
    for n, word in enumerate(
        "one two three four five six seven eight nine ten eleven twelve".split(), start=1
    )
} | {"fifteen": 15, "twenty": 20}
_YEARS = re.compile(
    rf"\b(\d{{1,2}}|{'|'.join(_NUMBER_WORDS)})\s*(?:\(\d+\)\s*)?(?:\+|(?:-|–|to)\s*\d{{1,2}}\+?)?"
    r"\s*(?:or more\s+|plus\s+)?years?\b(?!\s*(?:of age|old))",
    re.I,
)
_LEADERSHIP_YEARS = re.compile(
    r"\b(manag(?:ing|ement|er)|leadership|leading|supervis\w+|people)\b", re.I
)
_NOT_PEOPLE = re.compile(r"\b(product|project|program|risk|data|account)\s+management\b", re.I)
_ALTERNATIVES = re.compile(
    r"\bor\b(?! (?:more|equivalent|related|higher|above))"
    r"|\b(?:such as|e\.g\.|similar|one of|any of)\b",
    re.I,
)

Aspect = tuple[Match, str, list[int]]


def required_years(text: str) -> int | None:
    match = _YEARS.search(text)
    if not match:
        return None
    value = match[1].lower()
    return _NUMBER_WORDS.get(value) or int(value)


def _year_clauses(text: str) -> list[str]:
    """Split "8+ years of analytics, including 3+ years managing" into one clause per number."""
    cuts = [0, *[m.start() for m in _YEARS.finditer(text)][1:]]
    return [text[a:b] for a, b in zip(cuts, [*cuts[1:], len(text)], strict=True)]


def _assess_years(text: str, evidence: Evidence) -> Aspect | None:
    """Judge a single clause."""
    needed = required_years(text)
    if needed is None:
        return None
    if not evidence.roles:
        return Match.UNCERTAIN, "No confirmed employment history to count years from", []

    if _LEADERSHIP_YEARS.search(_NOT_PEOPLE.sub("", text)):
        roles = [f for f in evidence.roles if f.content.people_managed]
        if not roles and any(f.content.people_managed is None for f in evidence.roles):
            return Match.UNCERTAIN, "Team sizes are missing from the employment history", []
        kind = "leadership"
    else:
        roles, kind = evidence.roles, "total"
    have = _years((f.content for f in roles), evidence.today)
    ids = [f.id for f in roles]
    if have < needed:
        return Match.MISSING, f"Asks for {needed} years; {have:g} years of {kind} experience", ids
    if kind == "leadership":
        return Match.MET, f"{have:g} years of leadership experience against {needed} asked", ids

    # Enough years overall; check that they are in the field the posting names.
    relevant = [
        f for f in roles
        if any(contains_term(d, text) for d in f.content.domains)
    ]  # fmt: skip
    in_field = _years((f.content for f in relevant), evidence.today)
    skill_years = {
        name: evidence.skills[name]
        for name in evidence.skills_in(text)
        if name in evidence.skills and evidence.skills[name].content.years is not None
    }
    best = max(skill_years.values(), key=lambda f: f.content.years, default=None)
    if in_field >= needed:
        return (
            Match.MET,
            f"{in_field:g} years in this field against {needed} asked",
            [f.id for f in relevant],
        )
    if best and best.content.years >= needed:
        name, years = best.content.name, best.content.years
        return Match.MET, f"{years:g} years of {name} against {needed} asked", [best.id]
    return Match.UNCERTAIN, f"{have:g} years in total, but relevance to this field is unclear", ids


def _assess_degree(text: str, evidence: Evidence, rules: ScoringConfig) -> Aspect | None:
    order = list(rules.degrees)
    named = [lvl for lvl, p in rules.degrees.items() if re.search(p, text, re.I)]
    if not named or re.search(r"\bno (?:\w+ )?degree\b", text, re.I):
        return None
    needed = min(named, key=order.index)
    held: list[tuple[int, int, Education]] = [
        (order.index(f.content.level), f.id, f.content) for f in evidence.of_kind("education")
    ]
    best = max(held, key=lambda h: h[0], default=None)
    if best and best[0] >= order.index(needed):
        label = best[2].level + (f" in {best[2].field}" if best[2].field else "")
        return Match.MET, f"Holds a {label} (asks for {needed})", [best[1]]
    if evidence.of_kind("education", verified=False):
        return Match.UNCERTAIN, "Education is in the profile but not confirmed", []
    if re.search(r"equivalent|or (?:relevant |related )?experience", text, re.I):
        return Match.UNCERTAIN, f"No confirmed {needed} degree; experience may be accepted", []
    return Match.MISSING, f"No confirmed {needed} degree", []


def _assess_certification(text: str, evidence: Evidence) -> Aspect | None:
    held = {
        term: f.id
        for f in evidence.of_kind("certification")
        for term in (f.content.name, *f.content.aliases)
    }
    for term, fact_id in held.items():
        if contains_term(term, text, case_sensitive=term.isupper()):
            return Match.MET, f"Holds {term}", [fact_id]
    named = [
        c for c in evidence.taxonomy.certifications if contains_term(c, text, case_sensitive=True)
    ]
    if named:
        return Match.MISSING, f"No confirmed {' or '.join(named)} certification", []
    return None


def _assess_industry(text: str, evidence: Evidence) -> Aspect | None:
    if not re.search(
        r"\b(industry|sector|experience|background|knowledge|familiarity)\b", text, re.I
    ):
        return None
    for fact in evidence.of_kind("industry"):
        for term in (fact.content.name, *fact.content.aliases):
            if contains_term(term, text):
                return Match.MET, f"Confirmed {fact.content.name} experience", [fact.id]
    return None


def _assess_skills(text: str, evidence: Evidence) -> Aspect | None:
    results = [evidence.match_skill(name) for name in evidence.skills_in(text)]
    if not results:
        return None
    rank = lambda r: _WORST_FIRST.index(r[0])  # noqa: E731
    if len(results) > 1 and _ALTERNATIVES.search(text):
        best = max(results, key=rank)
        lacking = [r for r in results if r[0] is Match.MISSING]
        if lacking and best[0] is not Match.MISSING and re.search(r"\band\b|&", text, re.I):
            # "Python or R, and SQL": which ones are alternatives needs interpretation.
            return Match.UNCERTAIN, "Mixed and/or list; " + "; ".join(r[1] for r in lacking), []
        return best
    worst = min(results, key=rank)
    if worst[0] is Match.MET:
        return Match.MET, "; ".join(r[1] for r in results), [i for r in results for i in r[2]]
    same = [r for r in results if r[0] is worst[0]]
    return worst[0], "; ".join(r[1] for r in same), [i for r in same for i in r[2]]


def assess_requirement(
    requirement: Requirement, evidence: Evidence, rules: ScoringConfig
) -> RequirementResult:
    text = requirement.text
    aspects = [
        a
        for a in (
            *(_assess_years(clause, evidence) for clause in _year_clauses(text)),
            _assess_degree(text, evidence, rules),
            _assess_certification(text, evidence),
            _assess_skills(text, evidence),
            _assess_industry(text, evidence),
        )
        if a
    ]
    if not aspects:
        aspects = [(Match.UNCERTAIN, "Needs interpretation; no rule covers this", [])]
    # A line is only as satisfied as its weakest part.
    worst = min(aspects, key=lambda a: _WORST_FIRST.index(a[0]))[0]
    relevant = [a for a in aspects if a[0] is worst]
    return RequirementResult(
        text=text,
        importance=requirement.importance,
        match=worst,
        reason="; ".join(a[1] for a in relevant),
        fact_ids=sorted({i for a in relevant for i in a[2]}),
    )


# --- Role type and level ----------------------------------------------------------------


def title_level(title: str, rules: ScoringConfig) -> str:
    return next(
        (t.level for t in rules.title_levels if re.search(t.pattern, title, re.I)),
        rules.default_level,
    )


def classify_role(posting: JobPosting, rules: ScoringConfig) -> tuple[RoleType, list[str]]:
    """Judge leadership by what the description says the person does, not by the title."""
    lead = rules.leadership
    level = title_level(posting.title, rules)
    text = posting.description
    individual, found = [], []
    for label, pattern in lead.individual_signals.items():
        if match := re.search(pattern, text, re.I):
            individual.append(f"{label}: “{_quote(text, match)}”")
            text = text[: match.start()] + " " * (match.end() - match.start()) + text[match.end() :]
    for label, pattern in lead.signals.items():
        if match := re.search(pattern, text, re.I):
            found.append(f"{label}: “{_quote(text, match)}”")

    senior_title = rules.rank(level) >= rules.rank(lead.title_level)
    needed = 1 if senior_title else lead.signals_needed
    if individual:
        # Contradictory text ("individual contributor... manage the team") is not settled here.
        kind = (
            RoleType.UNCLEAR
            if len(found) >= lead.signals_needed
            else RoleType.INDIVIDUAL_CONTRIBUTOR
        )
        return kind, individual + found
    if len(found) >= needed:
        return RoleType.PEOPLE_LEADER, found
    if not posting.description_complete:
        return RoleType.UNCLEAR, ["The full description is not available"]
    if not found and rules.rank(level) < rules.rank(lead.individual_below):
        return RoleType.INDIVIDUAL_CONTRIBUTOR, ["No leadership duties and a non-leadership title"]
    if senior_title:
        return RoleType.UNCLEAR, [
            f"Title suggests {level.replace('_', ' ')}, but no team leadership is described"
        ]
    return RoleType.UNCLEAR, found or ["The description does not mention leading people"]


def _quote(text: str, match: re.Match) -> str:
    start = text.rfind("\n", 0, match.start()) + 1
    end = text.find("\n", match.end())
    line = text[start : end if end >= 0 else None].strip("- #")
    return line if len(line) <= 120 else match.group(0)


# --- Dimensions -------------------------------------------------------------------------

Scored = tuple[float | None, str] | None  # None: the candidate has no preference.

_TITLE_NOISE = {
    "of", "the", "and", "for", "in", "a", "an", "to", "senior", "sr", "junior", "jr", "lead",
    "principal", "staff", "head", "director", "manager", "vice", "president", "vp", "svp", "evp",
    "avp", "chief", "officer", "associate", "executive", "global", "regional", "managing",
}  # fmt: skip


def _title_words(title: str) -> set[str]:
    words = re.findall(r"[a-z0-9+#]+", title.lower())
    return {w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in words}


def _score_title(posting: JobPosting, profile: CandidateProfile) -> Scored:
    targets = profile.preferences.target_titles
    if not targets:
        return None
    offered = _title_words(posting.title)
    best, best_target = 0.0, targets[0]
    for target in targets:
        wanted = _title_words(target)
        # Level is scored separately; compare the subject of the role ("analytics").
        subject = wanted - _TITLE_NOISE or wanted
        score = len(subject & offered) / len(subject)
        if score > best:
            best, best_target = score, target
    if best == 0:
        return 0.0, "Title does not resemble any target title"
    return best, f"{best:.0%} of the subject words in target title “{best_target}”"


def _score_seniority(
    posting: JobPosting, profile: CandidateProfile, rules: ScoringConfig
) -> Scored:
    prefs = profile.preferences
    if not (prefs.minimum_level or prefs.maximum_level):
        return None
    level = title_level(posting.title, rules)
    rank = rules.rank(level)
    low = rules.rank(prefs.minimum_level) if prefs.minimum_level else 0
    high = rules.rank(prefs.maximum_level) if prefs.maximum_level else len(rules.levels) - 1
    distance = max(low - rank, rank - high, 0)
    where = "within" if distance == 0 else "below" if rank < low else "above"
    return max(0.0, 1 - 0.4 * distance), f"Title level {level.replace('_', ' ')} is {where} range"


def _score_leadership(role: RoleType, evidence: list[str], profile: CandidateProfile) -> Scored:
    if not profile.preferences.requires_people_leadership:
        return None
    if role is RoleType.PEOPLE_LEADER:
        return 1.0, f"Leads people ({len(evidence)} signals)"
    if role is RoleType.INDIVIDUAL_CONTRIBUTOR:
        return 0.0, "Individual-contributor role"
    return None, evidence[0]


def _score_experience(requirements: list[Requirement], evidence: Evidence) -> Scored:
    needed = max(
        (
            years
            for r in requirements
            if r.importance is Importance.MANDATORY and (years := required_years(r.text))
        ),
        default=None,
    )
    if needed is None:
        return None, "The posting does not state years of experience"
    if not evidence.roles:
        return None, "No confirmed employment history"
    have = _years((f.content for f in evidence.roles), evidence.today)
    return min(1.0, have / needed), f"{have:g} confirmed years against {needed} asked"


def _score_skills(posting: JobPosting, evidence: Evidence, rules: ScoringConfig) -> Scored:
    named = evidence.skills_in(posting.description)
    if not named:
        return None, "No recognized skills in the description"
    results = [evidence.match_skill(n) for n in named]
    score = sum(rules.requirement_credit[r[0]] for r in results) / len(results)
    met = sum(r[0] is Match.MET for r in results)
    return score, f"{met} of {len(named)} skills mentioned are confirmed"


def _score_industry(posting: JobPosting, evidence: Evidence) -> Scored:
    terms = {
        term for f in evidence.of_kind("industry") for term in (f.content.name, *f.content.aliases)
    }
    if not terms:
        return None
    text = f"{posting.company or ''}\n{posting.description}"
    found = sorted(t for t in terms if contains_term(t, text))
    if found:
        return 1.0, f"Mentions {', '.join(found)}"
    return None, "None of the candidate's industries are mentioned"


def _score_requirements(results: list[RequirementResult], rules: ScoringConfig) -> Scored:
    if not results:
        return None, "No requirements could be identified"
    weight = {Importance.MANDATORY: 2, Importance.PREFERRED: 1}
    total = sum(weight[r.importance] for r in results)
    score = sum(weight[r.importance] * rules.requirement_credit[r.match] for r in results) / total
    counts = {m: sum(r.match is m for r in results) for m in Match}
    summary = ", ".join(f"{n} {m.value}" for m, n in counts.items() if n)
    return score, summary


def _annual(amount: float, period: str, rules: ScoringConfig) -> float:
    factor = {
        "year": 1, "month": 12, "day": rules.annual_days, "hour": rules.annual_hours,
    }[period]  # fmt: skip
    return amount * factor


def _score_compensation(
    posting: JobPosting, profile: CandidateProfile, rules: ScoringConfig
) -> Scored:
    prefs = profile.preferences
    wanted: CompensationPreference = prefs.compensation
    if posting.employment_type == "contract" and prefs.contract_compensation:
        wanted = prefs.contract_compensation
    if wanted.minimum is None:
        return None
    pay: Salary | None = posting.salary
    if pay is None or pay.period is None or not (pay.minimum or pay.maximum):
        return None, "Pay is not stated"
    if pay.currency is None or pay.currency.upper() != wanted.currency.upper():
        return None, f"Pay is in {pay.currency or 'an unstated currency'}, not {wanted.currency}"
    floor = _annual(wanted.minimum, wanted.period, rules)
    top = _annual(pay.maximum or pay.minimum, pay.period, rules)
    bottom = _annual(pay.minimum or pay.maximum, pay.period, rules)
    offer = f"{bottom:,.0f}–{top:,.0f} {pay.currency} a year"
    if top < floor:
        return 0.0, f"{offer} is below the {floor:,.0f} minimum"
    if bottom >= floor:
        return 1.0, f"{offer} meets the {floor:,.0f} minimum"
    return 0.75, f"{offer} reaches the {floor:,.0f} minimum only in its upper range"


def _names_any(terms: Iterable[str], place: str) -> list[str]:
    return [t for t in terms if contains_term(t, place)]


def _score_location(posting: JobPosting, profile: CandidateProfile, rules: ScoringConfig) -> Scored:
    prefs = profile.preferences
    if not (prefs.locations or prefs.arrangements):
        return None
    place, arrangement = (posting.location or "").strip(), posting.arrangement
    if place.lower() in ("n/a", "na", "tbd", "various", "multiple locations"):
        place = ""
    accepts = prefs.arrangements or ["remote", "hybrid", "onsite"]
    preferred = _names_any(prefs.locations, place)
    in_region = _names_any(prefs.remote_regions, place)
    elsewhere = _names_any(rules.countries, place) if prefs.remote_regions else []

    if arrangement == "remote" and "remote" in accepts:
        if not prefs.remote_regions:
            return 1.0, "Remote"
        if in_region or preferred:
            return 1.0, f"Remote, open to {place}"
        if elsewhere:
            return 0.0, f"Remote, but limited to {', '.join(elsewhere)}"
        return None, f"Remote, but eligibility is unclear ({place or 'no region given'})"
    if arrangement and arrangement not in accepts:
        return 0.0, f"{arrangement.capitalize()} work is not accepted"
    if not place:
        return None, "Location is not stated"
    if preferred or not prefs.locations:
        if arrangement:
            return 1.0, f"{arrangement.capitalize()} in {place}"
        if preferred:
            return 0.8, f"{place} is preferred; working arrangement is not stated"
        return None, "Working arrangement is not stated"
    if arrangement is None and "remote" in accepts and not elsewhere:
        might_be_remote = not posting.description_complete or contains_term(
            "remote", posting.description
        )
        if might_be_remote:
            return None, f"{place} is not preferred, but the role might be remote"
    names = sorted([*prefs.remote_regions, *rules.countries], key=len, reverse=True)
    beyond_country = re.sub("|".join(rf"\b{re.escape(n)}\b" for n in names), "", place, flags=re.I)
    if in_region and not re.search(r"\w", beyond_country):
        return None, f"Only the country is stated ({place})"
    return 0.0, f"{place} is not a preferred location"


def _score_employment(posting: JobPosting, profile: CandidateProfile) -> Scored:
    accepted = profile.preferences.employment_types
    if not accepted:
        return None
    if posting.employment_type is None:
        return None, "Employment type is not stated"
    ok = posting.employment_type in accepted
    label = posting.employment_type.replace("_", "-").capitalize()
    return float(ok), f"{label} is {'accepted' if ok else 'not accepted'}"


# --- Evaluation -------------------------------------------------------------------------


def evaluate(
    posting: JobPosting,
    profile: CandidateProfile,
    facts: Iterable[KnownFact],
    *,
    rules: ScoringConfig | None = None,
    today: date | None = None,
    interpretations: dict[str, RequirementResult] | None = None,
) -> EvaluationResult:
    """`interpretations` are used only for requirements the rules leave uncertain."""
    rules = rules or load_scoring(profile.scoring)
    posting = enrich(posting)
    evidence = Evidence(facts, today or date.today())
    prefs = profile.preferences

    requirements = extract_requirements(posting.description)
    results = [assess_requirement(r, evidence, rules) for r in requirements]
    results = [
        interpretations[r.text].model_copy(update={"importance": r.importance})
        if r.match is Match.UNCERTAIN and interpretations and r.text in interpretations
        else r
        for r in results
    ]
    role, role_evidence = classify_role(posting, rules)

    scored: dict[str, Scored] = {
        "title": _score_title(posting, profile),
        "leadership": _score_leadership(role, role_evidence, profile),
        "seniority": _score_seniority(posting, profile, rules),
        "experience": _score_experience(requirements, evidence),
        "skills": _score_skills(posting, evidence, rules),
        "industry": _score_industry(posting, evidence),
        "requirements": _score_requirements(results, rules),
        "compensation": _score_compensation(posting, profile, rules),
        "location": _score_location(posting, profile, rules),
        "employment_type": _score_employment(posting, profile),
    }
    dimensions = [
        DimensionResult(name=name, weight=rules.weights[name], score=s[0], reason=s[1])
        for name, s in scored.items()
        if s is not None and rules.weights.get(name)
    ]
    applicable_weight = sum(d.weight for d in dimensions) or 1
    dimensions = [
        d.model_copy(update={"effective_percent": round(100 * d.weight / applicable_weight, 2)})
        for d in dimensions
    ]

    total = sum(d.weight for d in dimensions) or 1
    score = 100 * sum(
        d.weight * (rules.unknown_score if d.score is None else d.score) for d in dimensions
    ) / total  # fmt: skip
    assessed = [r for r in results if r.match is not Match.UNCERTAIN]
    known = 0.0
    for d in dimensions:
        if d.score is not None:
            share = len(assessed) / len(results) if d.name == "requirements" else 1
            known += d.weight * share
    confidence = known / total
    if not posting.description_complete:
        confidence *= rules.incomplete_description_factor

    professional_score = round(score, 1)
    adjustments: list[str] = []

    blockers = [
        f"{name.replace('_', ' ').capitalize()}: {s[1]}"
        for name in ("leadership", "compensation", "location", "employment_type")
        if (s := scored[name]) is not None and s[0] == 0
    ]
    company = (posting.company or "").lower()
    blockers += [
        f"{c} is an excluded employer"
        for c in prefs.excluded_companies
        if contains_term(c.lower(), company)
    ]
    blockers += [
        f"Title contains “{k}”"
        for k in prefs.excluded_title_keywords
        if contains_term(k, posting.title)
    ]

    missing_mandatory = [
        r for r in results if r.match is Match.MISSING and r.importance is Importance.MANDATORY
    ]
    if missing_mandatory:
        score = min(score, rules.caps.mandatory_missing)
        adjustments.append(
            "Mandatory requirements missing: "
            f"capped application score at {rules.caps.mandatory_missing:g}"
        )
    if blockers:
        score = min(score, rules.caps.blocked)
        adjustments.append(
            f"Application restriction: capped application score at {rules.caps.blocked:g}"
        )

    bands = rules.recommendation
    if blockers:
        recommendation = "reject"
    elif score >= bands.strong and confidence >= bands.strong_minimum_confidence:
        recommendation = "strong"
    elif score >= bands.good:
        recommendation = "good"
    elif score >= bands.possible:
        recommendation = "possible"
    else:
        recommendation = "weak"

    label = lambda d: f"{d.name.replace('_', ' ').capitalize()}: {d.reason}"  # noqa: E731
    return EvaluationResult(
        score=round(score, 1),
        professional_score=professional_score,
        eligibility_restrictions=blockers,
        score_adjustments=adjustments,
        confidence=round(confidence, 2),
        recommendation=recommendation,
        role_type=role,
        role_evidence=role_evidence,
        dimensions=dimensions,
        requirements=results,
        blockers=blockers,
        strengths=[label(d) for d in dimensions if d.score is not None and d.score >= 0.8],
        gaps=[f"{r.text} — {r.reason}" for r in missing_mandatory]
        + [label(d) for d in dimensions if d.score is not None and d.score < 0.5],
        unknowns=[label(d) for d in dimensions if d.score is None]
        + [
            r.text
            for r in results
            if r.match is Match.UNCERTAIN and r.importance is Importance.MANDATORY
        ],
    )
