"""How much of a real application could CareerPilot complete, and what stands in the way?

Reads public application questions and compares them with a candidate's confirmed facts. It uses
the same planner as a real application, so "answerable" means exactly what the runner would answer.
Nothing is filled in, sent or saved to the candidate's jobs.
"""

from __future__ import annotations

import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from enum import StrEnum

import httpx
import pandas as pd

from careerpilot.answers import Category, JobContext, categorize, plain_words
from careerpilot.automation.forms import plan_answers
from careerpilot.db import Fact
from careerpilot.places import countries_in
from careerpilot.policy import FormField, FormReport
from careerpilot.schemas import AuthorizationRules
from careerpilot.sources.feeds import GreenhouseBoard

REQUEST_DELAY = 0.2  # Seconds between requests, to be considerate.


class Answerability(StrEnum):
    ANSWERABLE = "Answerable today"
    INTERPRET = "Possible with AI interpretation"
    CANDIDATE = "Needs candidate information"
    AUTHORIZE = "Needs candidate authorization"
    UNSUPPORTED = "Unsupported field type"


@dataclass(frozen=True)
class Question:
    label: str
    kind: str
    required: bool
    options: tuple[str, ...]
    category: str
    result: Answerability
    # The same judgement if the browser could fill in every kind of field.
    knowledge: Answerability


@dataclass
class AssessedForm:
    employer: str
    job_id: str
    title: str
    location: str
    questions: list[Question] = field(default_factory=list)

    def completable(self, *allowed: Answerability) -> bool:
        """Would every required question be covered, if any kind of field could be filled in?"""
        return all(q.knowledge in allowed for q in self.questions if q.required)

    @property
    def completable_today(self) -> bool:
        return all(q.result is Answerability.ANSWERABLE for q in self.questions if q.required)


# --- Classifying ------------------------------------------------------------------------


def _covers_country(item: FormField, location: str, facts: list[Fact]) -> bool:
    """A right to work in one country says nothing about another."""
    asked = countries_in(item.label) or countries_in(location)
    known = set()
    for fact in facts:
        if fact.kind == "work_authorization":
            known |= countries_in(fact.content["country"])
        elif fact.kind == "answer":
            category = categorize(fact.content["question"])
            if category and category.name in ("Work authorization", "Visa sponsorship"):
                known |= countries_in(fact.content["question"])
    return bool(asked) and asked <= known


def _judge(
    item: FormField, category: Category | None, answered: bool, location: str, facts: list[Fact]
) -> Answerability:
    if answered:
        return Answerability.ANSWERABLE
    if category and category.treat == "authorize":
        return Answerability.AUTHORIZE
    if category and category.treat == "interpret":
        if category.evidence == ["same_topic"]:
            supported = _covers_country(item, location, facts)
        else:
            supported = set(category.evidence) <= {f.kind for f in facts}
        if supported:
            return Answerability.INTERPRET
    return Answerability.CANDIDATE


def _answered_fields(
    form: FormReport, facts: list[Fact], rules: AuthorizationRules, context: JobContext
) -> set[str]:
    plan = plan_answers(form, facts, context)
    approved = {plain_words(d) for d in rules.approved_declarations}
    declared = {d.field for d in plan.declarations if plain_words(d.text) in approved}
    return {a.field for a in plan.answers} | set(plan.uploads) | declared


def assess_form(
    form: FormReport,
    facts: list[Fact],
    rules: AuthorizationRules,
    location: str = "",
    employer: str = "",
) -> list[Question]:
    """Classify every question. `facts` must contain verified facts only."""
    answered = _answered_fields(form, facts, rules, JobContext(employer, location))
    questions = []
    for item in form.fields:
        category = categorize(item.label)
        knowledge = _judge(item, category, item.name in answered, location, facts)
        if category:
            name = category.name
        elif knowledge is Answerability.ANSWERABLE:
            name = "Document" if item.kind == "file" else "Contact details"
        else:
            name = "Other"
        questions.append(
            Question(
                label=item.label,
                kind=item.kind,
                required=item.required,
                options=tuple(item.options),
                category=name,
                result=knowledge,
                knowledge=knowledge,
            )
        )
    for label in form.unsupported_fields:
        questions.append(
            Question(label, "unknown", True, (), "Other", A.UNSUPPORTED, A.UNSUPPORTED)
        )
    return questions


def assess_board(
    client: httpx.Client,
    board: str,
    facts: list[Fact],
    rules: AuthorizationRules,
    *,
    limit: int,
    sleep: Callable[[float], None] = time.sleep,
) -> list[AssessedForm]:
    """Assess up to `limit` jobs, spread evenly over everything the employer advertises."""
    source = GreenhouseBoard(client, board)
    postings = source.list_jobs()
    step = max(1, len(postings) / limit)
    chosen = [postings[int(i * step)] for i in range(min(limit, len(postings)))]
    forms = []
    for raw in chosen:
        sleep(REQUEST_DELAY)
        posting, form = source.fetch_form(str(raw["id"]))
        location = posting.location or ""
        forms.append(
            AssessedForm(
                employer=posting.company or board,
                job_id=posting.source_job_id,
                title=posting.title,
                location=location,
                questions=assess_form(form, facts, rules, location, posting.company or board),
            )
        )
    return forms


# --- Reporting --------------------------------------------------------------------------

A = Answerability
# Each step adds one more kind of help to everything before it.
STEPS = (
    ("if every field type were supported", (A.ANSWERABLE, A.UNSUPPORTED)),
    ("... plus AI interpretation", (A.ANSWERABLE, A.UNSUPPORTED, A.INTERPRET)),
    (
        "... plus saved answers from the candidate",
        (A.ANSWERABLE, A.UNSUPPORTED, A.INTERPRET, A.CANDIDATE),
    ),
    ("... plus approved declarations", tuple(A)),
)


def _share(part: int, whole: int) -> float:
    return round(part / whole, 3) if whole else 0.0


def coverage(forms: Iterable[AssessedForm], *, required: bool) -> Counter:
    return Counter(q.result for f in forms for q in f.questions if q.required == required)


def completion(forms: list[AssessedForm]) -> list[tuple[str, float]]:
    results = [("today", sum(f.completable_today for f in forms))]
    results += [(name, sum(f.completable(*allowed) for f in forms)) for name, allowed in STEPS]
    return [(name, _share(count, len(forms))) for name, count in results]


def _totals(forms: list[AssessedForm]) -> pd.DataFrame:
    rows = [
        ("Applications analyzed", len(forms), None),
        ("Employers", len({f.employer for f in forms}), None),
        ("Questions analyzed", sum(len(f.questions) for f in forms), None),
    ]
    for required, name in ((True, "Required"), (False, "Optional")):
        counts = coverage(forms, required=required)
        total = sum(counts.values())
        rows.append((f"{name} questions", total, None))
        rows += [(f"{name}: {a}", counts[a], _share(counts[a], total)) for a in A]
    rows += [
        (f"Applications completable {name}", round(share * len(forms)), share)
        for name, share in completion(forms)
    ]
    for count in (25, 50, 75, 100):
        done, share = with_saved_answers(forms, count, declarations=True)
        name = f"Without AI: {count} saved answers and approved declarations"
        rows.append((name, done, share))
    return pd.DataFrame(rows, columns=["Measure", "Count", "Share"])


def _by_employer(forms: list[AssessedForm]) -> pd.DataFrame:
    grouped = defaultdict(list)
    for form in forms:
        grouped[form.employer].append(form)
    rows = []
    for employer, own in sorted(grouped.items()):
        counts = coverage(own, required=True)
        total = sum(counts.values())
        rows.append(
            [employer, len(own), round(total / len(own), 1)]
            + [_share(counts[a], total) for a in A]
            + [share for _, share in completion(own)]
        )
    columns = ["Employer", "Applications", "Required per application", *A]
    return pd.DataFrame(rows, columns=[*columns, *(f"Completable {n}" for n, _ in completion([]))])


def _by_category(forms: list[AssessedForm]) -> pd.DataFrame:
    grouped = defaultdict(list)
    for number, form in enumerate(forms):
        for q in form.questions:
            grouped[q.category].append((number, q))
    rows = []
    for name, found in grouped.items():
        needed = [(n, q) for n, q in found if q.required]
        results = Counter(q.result for _, q in needed or found)
        blocked = {n for n, q in needed if q.result is not A.ANSWERABLE}
        rows.append([
            name, len(found), len(needed), len({plain_words(q.label) for _, q in found}),
            results.most_common(1)[0][0], len(blocked), _share(len(blocked), len(forms)),
        ])  # fmt: skip
    columns = ["Category", "Questions", "Required", "Different wordings", "Usual result",
               "Applications blocked", "Share blocked"]  # fmt: skip
    table = pd.DataFrame(rows, columns=columns)
    return table.sort_values(["Applications blocked", "Questions"], ascending=False)


def _wordings(forms: list[AssessedForm]) -> pd.DataFrame:
    grouped = defaultdict(list)
    for form in forms:
        for q in form.questions:
            grouped[plain_words(q.label), q.kind, q.required].append((form.employer, q))
    rows = []
    for found in grouped.values():
        q = found[0][1]
        rows.append([
            q.label, q.kind, "yes" if q.required else "no", q.category,
            Counter(x.result for _, x in found).most_common(1)[0][0], len(found),
            ", ".join(sorted({e for e, _ in found})), " | ".join(q.options)[:500],
        ])  # fmt: skip
    columns = ["Question", "Type", "Required", "Category", "Usual result", "Times asked",
               "Employers", "Options"]  # fmt: skip
    return pd.DataFrame(rows, columns=columns).sort_values("Times asked", ascending=False)


def _applications(forms: list[AssessedForm]) -> pd.DataFrame:
    rows = []
    for form in forms:
        required = [q for q in form.questions if q.required]
        open_ = [q for q in required if q.result is not A.ANSWERABLE]
        rows.append(
            [form.employer, form.title, form.location, form.job_id, len(form.questions)]
            + [len(required), len(open_), "; ".join(sorted({q.category for q in open_}))]
        )
    columns = ["Employer", "Title", "Location", "Job ID", "Questions", "Required", "Open",
               "Open categories"]  # fmt: skip
    return pd.DataFrame(rows, columns=columns)


def report_tables(forms: list[AssessedForm]) -> dict[str, pd.DataFrame]:
    return {
        "Summary": _totals(forms),
        "Employers": _by_employer(forms),
        "Categories": _by_category(forms),
        "Questions": _wordings(forms),
        "Applications": _applications(forms),
    }


def with_saved_answers(
    forms: list[AssessedForm], count: int, *, declarations: bool
) -> tuple[int, float]:
    """Applications completable without AI if the candidate saved answers to the `count` most
    frequent open questions, word for word. Assumes every field type is supported.
    """
    asked = Counter(
        plain_words(q.label)
        for f in forms
        for q in f.questions
        if q.required and q.knowledge in (A.CANDIDATE, A.INTERPRET)
    )
    saved = {wording for wording, _ in asked.most_common(count)}

    def covered(q: Question) -> bool:
        return (
            q.knowledge is A.ANSWERABLE
            or plain_words(q.label) in saved
            or (declarations and q.knowledge is A.AUTHORIZE)
        )

    done = sum(all(covered(q) for q in f.questions if q.required) for f in forms)
    return done, _share(done, len(forms))
