"""Answers application questions from confirmed facts, without AI.

Generic: this module knows kinds of questions, never a particular candidate. Order of preference:

  1. the candidate's saved answer to exactly this question
  2. contact details
  3. a rule for the topic, using a structured fact ("lives in", "may work in", ...)
  4. the candidate's saved answer for the topic, where one answer fits every wording

Rules only fire on wordings whose meaning is certain (`asks` in questions.yaml). Anything else is
left open, because a wrong answer on an application is worse than a question to the candidate.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache

from pydantic import TypeAdapter

from careerpilot.db import Fact
from careerpilot.matching.config import read_default
from careerpilot.places import countries_in, country_names, state_names
from careerpilot.policy import FormField
from careerpilot.schemas import Model
from careerpilot.sources.feeds import employer_key
from careerpilot.text import contains_term

# Topics whose true answer depends on the country.
WORK_RIGHTS = {"Work authorization", "Visa sponsorship"}


@dataclass(frozen=True)
class JobContext:
    """What an answer may depend on besides the question."""

    employer: str = ""
    location: str = ""


@dataclass(frozen=True)
class Answer:
    # One value, or several for a multiple-choice question.
    values: tuple[str, ...]
    fact_ids: tuple[int, ...] = ()
    # Set for today's date, which is a fact about the day rather than the candidate.
    date_format: str | None = None
    source: str = "rule"


class Category(Model):
    name: str
    pattern: str
    treat: str
    evidence: list[str] = []
    # A function in this module, and the wordings for which it is certain to be right.
    rule: str | None = None
    asks: str | None = None
    # One saved answer with this topic fits every wording that matches `asks`.
    reusable: bool = False
    # Kits leave out optional answers to these questions unless the candidate includes them.
    sensitive: bool = False


@lru_cache
def load_categories() -> tuple[Category, ...]:
    data = read_default("questions.yaml")["categories"]
    return tuple(TypeAdapter(list[Category]).validate_python(data))


def categorize(label: str) -> Category | None:
    return next((c for c in load_categories() if re.search(c.pattern, label, re.I)), None)


def is_sensitive(label: str) -> bool:
    """Checks every topic, not only the first match, because a miss would expose something."""
    return any(c.sensitive and re.search(c.pattern, label, re.I) for c in load_categories())


def is_declaration(label: str) -> bool:
    """Is this something to agree to, rather than a question to answer?"""
    category = categorize(label)
    return category is not None and category.treat == "authorize"


def plain_words(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


# --- Matching offered options -----------------------------------------------------------


_FILLER = set(
    "i am do does have has not the a an to in for will be been my me this that it is of or any and "
    "at by with now currently".split()
)


def _only_says(option: str, question: str) -> bool:
    """Does "Yes, I am authorized" add nothing that the question did not ask?"""
    if re.search(r"\b(but|however|except|unless)\b", option, re.I):
        return False
    extra = set(plain_words(option).split()[1:]) - _FILLER
    return extra <= set(plain_words(question).split())


def pick_option(options: list[str], *values: str, question: str = "") -> str | None:
    """The offered option that says exactly one of the values, in order of preference."""
    for value in values:
        if value in ("Yes", "No"):
            same = [o for o in options if plain_words(o).split()[:1] == [value.lower()]]
            # Two kinds of yes need a choice, unless one is simply "Yes".
            if len(same) == 1 and _only_says(same[0], question):
                return same[0]
        else:
            for option in options:
                if plain_words(option) == plain_words(value):
                    return option
    return None


def _fit(item: FormField, values: tuple[str, ...], facts: tuple[int, ...]) -> Answer | None:
    """Turn a known value into something this field accepts."""
    if item.kind == "multiselect":
        for value in values:
            wanted = [v.strip() for v in re.split(r"[;\n]", value) if v.strip()]
            chosen = [pick_option(item.options, w, question=item.label) for w in wanted]
            if chosen and all(chosen):
                return Answer(tuple(chosen), facts)
        return None
    if item.options:
        option = pick_option(item.options, *values, question=item.label)
        return Answer((option,), facts) if option else None
    if item.kind == "checkbox":
        # A required box can only be satisfied by "yes".
        allowed = ("yes",) if item.required else ("yes", "no")
        return Answer((values[0],), facts) if plain_words(values[0]) in allowed else None
    return Answer((values[0],), facts)


# --- Rules for topics -------------------------------------------------------------------

Found = tuple[tuple[str, ...], list[Fact]] | None  # (acceptable values, supporting facts)
_BY_NAME: dict[str, Callable[[FormField, list[Fact], JobContext], Found]] = {}


def _rule(function):
    _BY_NAME[function.__name__] = function
    return function


def _of_kind(facts: list[Fact], kind: str) -> list[Fact]:
    return [f for f in facts if f.kind == kind]


def _yes_no(value: bool) -> tuple[str, ...]:
    return ("Yes" if value else "No",)


def asked_countries(label: str, facts: list[Fact], context: JobContext) -> set[str]:
    if re.search(r"\byou (have )?(selected|chose|listed)\b", label, re.I):
        return set()  # Depends on another answer on the form.
    if re.search(r"\b(your )?current location\b", label, re.I):
        homes = _of_kind(facts, "residence")
        return countries_in(homes[0].content["country"]) if homes else set()
    return countries_in(label) or countries_in(context.location)


def _work_rights(label: str, facts: list[Fact], context: JobContext, value) -> Found:
    asked = asked_countries(label, facts, context)
    rights = {
        country: f
        for f in _of_kind(facts, "work_authorization")
        for country in countries_in(f.content["country"])
    }
    if not asked or not asked <= set(rights):
        return None
    used = [rights[c] for c in sorted(asked)]
    answers = {value(f.content) for f in used}
    return (_yes_no(answers.pop()), used) if len(answers) == 1 else None


@_rule
def work_authorization(item: FormField, facts: list[Fact], context: JobContext) -> Found:
    if re.search(r"\bwithout\b", item.label, re.I):
        return _work_rights(
            item.label, facts, context, lambda c: c["authorized"] and not c["needs_sponsorship"]
        )
    if re.search(r"sponsor|restrict", item.label, re.I):
        return None
    return _work_rights(item.label, facts, context, lambda c: c["authorized"])


@_rule
def sponsorship(item: FormField, facts: list[Fact], context: JobContext) -> Found:
    if re.search(r"\bwithout\b", item.label, re.I):
        return None
    found = _work_rights(item.label, facts, context, lambda c: c["needs_sponsorship"])
    # The fact covers now and later, so "yes" does not settle a question about now only.
    if found and found[0] == ("Yes",) and not re.search(r"\bfuture\b|\blater\b", item.label, re.I):
        return None
    return found


_PLACE_FILLER = {
    "do", "are", "you", "currently", "reside", "residing", "live", "living", "located", "based",
    "in", "out", "of", "the", "or", "and", "either", "any", "one", "following", "countries", "a",
    "current", "resident", "united", "states", "kingdom", "us", "usa", "uk", "america",
}  # fmt: skip


@_rule
def residence(item: FormField, facts: list[Fact], context: JobContext) -> Found:
    homes = _of_kind(facts, "residence")
    if not homes:
        return None
    home, label = homes[0].content, item.label
    if re.match(r"(do|are) you\b", label, re.I):
        named = countries_in(label)
        rest = set(plain_words(label).split()) - _PLACE_FILLER
        rest -= {w for c in named for w in plain_words(c).split()}
        if not named or rest:
            return None  # Asks about a city, a region or something else as well.
        return _yes_no(bool(countries_in(home["country"]) & named)), homes[:1]
    if re.match(r"if\b", label, re.I) and not countries_in(label) & countries_in(home["country"]):
        return None  # "If you live in Canada, ..." does not apply.
    city, state, country = (
        bool(re.search(rf"\b{word}\b", label, re.I))
        for word in ("city", "state|province", "country")
    )
    if city and state and home["state"]:
        return (f"{home['city']}, {home['state']}",), homes[:1]
    if state and home["state"]:
        return state_names(home["state"]), homes[:1]
    if country and not city and not state:
        return country_names(home["country"]), homes[:1]
    if city and not country:
        return (home["city"],), homes[:1]
    if item.kind == "lookup" and plain_words(label) in ("location", "location city"):
        parts = [home["city"], home["state"], home["country"]]
        return (", ".join(filter(None, parts)),), homes[:1]
    return None


@_rule
def postal_address(item: FormField, facts: list[Fact], context: JobContext) -> Found:
    homes = _of_kind(facts, "residence")
    label = plain_words(item.label)
    key = "postal_code" if re.search(r"\b(zip|postal)\b", label) else "street"
    if key == "street" and re.search(r"\b(2|email|web)\b", label):
        return None
    value = homes[0].content[key] if homes else None
    return ((value,), homes[:1]) if value else None


def names_employer(text: str, employer: str) -> bool:
    suffixes = r"[,.]?\s+(inc|llc|ltd|limited|corp|corporation|company|co|plc|gmbh)\.?$"
    name = re.sub(suffixes, "", employer.strip(), flags=re.I)
    return bool(name) and contains_term(name, text)


@_rule
def employer_record(item: FormField, facts: list[Fact], context: JobContext) -> Found:
    """Only for "have you worked for <the employer advertising this job>?"."""
    records = _of_kind(facts, "employer_record")
    # Affiliates and acquired companies are not something a list of employers can settle.
    wider = r"acquired|affiliate|subsidiar|parent|relative|family|appl(y|ied)|interview|auditor"
    if not records or not names_employer(item.label, context.employer):
        return None
    if re.search(wider, item.label, re.I):
        return None
    record = records[0].content
    if any(employer_key(e) == employer_key(context.employer) for e in record["employers"]):
        past = re.search(r"^(have|were)\b|previous|\bever\b", item.label, re.I)
        return (("Yes",), records[:1]) if past else None
    if any(names_employer(item.label, e) for e in record["employers"]):
        return None  # The question also names somewhere the candidate has worked.
    return (("No",), records[:1]) if record["complete"] else None


@_rule
def current_job(item: FormField, facts: list[Fact], context: JobContext) -> Found:
    roles = sorted(_of_kind(facts, "experience"), key=lambda f: f.content["start"], reverse=True)
    present = [f for f in roles if f.content["end"] is None]
    if not present and re.search(r"previous|recent|last", item.label, re.I):
        present = sorted(roles, key=lambda f: f.content["end"], reverse=True)[:1]
    if len(present) != 1:
        return None  # None, or several at once: the candidate chooses.
    key = "company" if re.search(r"company|employer|organi", item.label, re.I) else "title"
    return (present[0].content[key],), present


@_rule
def availability(item: FormField, facts: list[Fact], context: JobContext) -> Found:
    known = _of_kind(facts, "availability")
    if not known:
        return None
    key = "notice_period" if re.search(r"notice", item.label, re.I) else "earliest_start"
    value = known[0].content[key]
    return ((value,), known[:1]) if value else None


@_rule
def salary(item: FormField, facts: list[Fact], context: JobContext) -> Found:
    known = _of_kind(facts, "salary_expectation")
    if not known or item.kind != "text":
        return None
    c = known[0].content
    return (f"{c['amount']:,.0f} {c['currency']} per {c['period']}",), known[:1]


_LINK_SITES = {"github": "github.com", "twitter": "twitter.com", "portfolio": None, "website": None}


@_rule
def links(item: FormField, facts: list[Fact], context: JobContext) -> Found:
    contact = _of_kind(facts, "contact")
    site = next((s for s in _LINK_SITES if s in item.label.lower()), None)
    if not contact or not site or item.kind != "text":
        return None
    every = contact[0].content["links"]
    if domain := _LINK_SITES[site]:
        chosen = [link for link in every if domain in link]
    else:
        known = ("linkedin.com", "github.com", "twitter.com")
        chosen = [link for link in every if not any(k in link for k in known)]
    return ((chosen[0],), contact[:1]) if len(chosen) == 1 else None


_DECLINE = re.compile(
    r"declin|prefer not|not to (say|answer|disclose)|wish to answer|wish not", re.I
)


def _todays_date(item: FormField) -> Answer | None:
    match = re.search(r"\b(MM|DD|YYYY)[/.-](DD|MM)[/.-](YYYY|YY|DD)\b", item.label, re.I)
    if item.kind != "text" or not match:
        return None
    codes = {"MM": "%m", "DD": "%d", "YY": "%y", "YYYY": "%Y"}
    layout = re.sub(r"YYYY|YY|MM|DD", lambda m: codes[m[0].upper()], match[0], flags=re.I)
    return Answer((datetime.now().strftime(layout),), date_format=layout)


# --- Finding an answer ------------------------------------------------------------------

# Questions whose true answer changes from job to job, although the wording stays the same.
_DEPENDS_ON_JOB = re.compile(
    r"\b(where|in which) (this|the) (role|job|position)|locations?(\(s\))? (that )?you (have )?"
    r"(selected|listed|chose)|\bcurrent location\b|listed (hiring )?locations?",
    re.I,
)


def needs_country(label: str) -> bool:
    """Must a saved answer to this question say in which countries it is true?"""
    return bool(_DEPENDS_ON_JOB.search(label))


def applies(fact: Fact, item: FormField, context: JobContext) -> bool:
    """May this saved answer be used for this employer and place?"""
    c = fact.content
    employers = {employer_key(e) for e in c.get("employers") or []}
    if employers and employer_key(context.employer) not in employers:
        return False
    limited_to = countries_in(", ".join(c.get("countries") or []))
    if limited_to:
        job = countries_in(context.location)
        return bool(job) and job <= limited_to
    return not needs_country(item.label)


def _saved(fact: Fact) -> tuple[str, ...]:
    return (fact.content["answer"], *(fact.content.get("alternatives") or []))


def _contact_value(label: str, contact: dict) -> str | None:
    names = contact["name"].split()
    linkedin = next((link for link in contact["links"] if "linkedin.com" in link), None)
    # Longer names cannot be split reliably; the candidate can add an answer instead.
    first, last = names if len(names) == 2 else (None, None)
    labels = {
        first: ("first name", "given name"),
        last: ("last name", "surname", "family name"),
        contact["name"]: ("name", "full name"),
        contact["email"]: ("email", "email address"),
        contact["phone"]: ("phone", "phone number", "mobile number"),
        contact["location"]: ("location", "current location"),
        linkedin: ("linkedin", "linkedin profile", "linkedin url", "linkedin profile url"),
    }
    return next((value for value, known in labels.items() if value and label in known), None)


def skills_mentioned(text: str, facts: list[Fact]) -> list[Fact]:
    return [
        f
        for f in facts
        if f.kind == "skill"
        and any(contains_term(t, text) for t in (f.content["name"], *f.content["aliases"]))
    ]


def _elsewhere(item: FormField, facts: list[Fact], context: JobContext) -> bool:
    """Is this about work rights, for a country in which the candidate's rights are not known?

    "Do you need sponsorship?" is worded the same for a job in Texas and one in Toronto, so a saved
    answer that names no country must not be used for a job outside the countries it was meant for.
    """
    category = categorize(item.label)
    if category is None or category.name not in WORK_RIGHTS or countries_in(item.label):
        return False
    known = _of_kind(facts, "work_authorization") or _of_kind(facts, "residence")
    covered = {c for f in known for c in countries_in(f.content["country"])}
    job = countries_in(context.location)
    return bool(covered and job) and not job <= covered


def find_answer(item: FormField, facts: list[Fact], context: JobContext) -> Answer | None:
    """The answer confirmed facts give to this question, or None. `facts` must all be verified."""
    question = plain_words(item.label)
    saved = _of_kind(facts, "answer")
    if _elsewhere(item, facts, context):
        # Only answers that say for which countries they are true.
        saved = [f for f in saved if f.content.get("countries")]
    for fact in saved:
        if plain_words(fact.content["question"]) == question and applies(fact, item, context):
            return _fit(item, _saved(fact), (fact.id,))

    if item.kind == "text" or (item.kind == "lookup" and not item.options):
        for fact in _of_kind(facts, "contact"):
            if value := _contact_value(question, fact.content):
                return Answer((value,), (fact.id,))
    if item.kind == "text":
        if "how many years" in question or "years of experience" in question:
            named = skills_mentioned(item.label, facts)
            if len(named) == 1 and named[0].content["years"] is not None:
                return Answer((str(int(named[0].content["years"])),), (named[0].id,))

    category = categorize(item.label)
    if category is None or not category.asks or not re.search(category.asks, item.label, re.I):
        return None
    if category.rule == "todays_date":
        return _todays_date(item)
    if category.rule and (found := _BY_NAME[category.rule](item, facts, context)):
        values, used = found
        if answer := _fit(item, values, tuple(f.id for f in used)):
            return answer
    if category.reusable:
        for fact in saved:
            if fact.content.get("topic") == category.name and applies(fact, item, context):
                answer = _fit(item, _saved(fact), (fact.id,))
                # One answer may decline every survey question; it may never fill one in.
                if answer and category.treat == "decline":
                    if not all(_DECLINE.search(v) for v in answer.values):
                        continue
                if answer:
                    return answer
    return None


@dataclass
class OpenQuestion:
    """A question the candidate could answer once to unblock applications."""

    label: str
    category: str
    options: list[str] = field(default_factory=list)
    employers: set[str] = field(default_factory=set)
    count: int = 0
