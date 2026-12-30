"""What AI is used for, and how its replies are checked.

  * Matching: does a confirmed fact already answer this new wording?
  * Drafting: a text about experience, from confirmed facts, for the candidate to approve.
  * Interpreting: does a confirmed fact meet this unclear job requirement?

Replies are untrusted. Job postings can contain text aimed at an AI, and models make things up. So a
reply may only point to a confirmed fact it was shown and to an option the form offers. Everything
else is discarded. Results are stored, so the same question is never paid for twice.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from importlib.resources import files

from pydantic import Field

from careerpilot.ai_providers import AIUnavailable, Provider
from careerpilot.answers import (
    WORK_RIGHTS,
    Answer,
    JobContext,
    applies,
    asked_countries,
    categorize,
    is_demographic_answer,
    load_categories,
    plain_words,
)
from careerpilot.db import AISuggestion, Fact, Job, utcnow
from careerpilot.matching.config import load_taxonomy
from careerpilot.places import countries_in
from careerpilot.policy import FormField, FormReport
from careerpilot.schemas import (
    ApplicationAnswer,
    EvaluationResult,
    Match,
    Model,
    RequirementResult,
)
from careerpilot.text import contains_term
from careerpilot.workspace import CandidateWorkspace, digest

# A wrong answer here could be a false legal statement, so AI matches always need approval.
SENSITIVE = WORK_RIGHTS | {
    "Citizenship", "Conflicts and disclosures", "Previous relationship with employer", "Age",
    "Licenses and clearances", "Compensation",
}  # fmt: skip
AI_RULE = "Rules about using AI"


class MatchReply(Model):
    fact_id: int | None = None
    option: str | None = None
    confidence: float = Field(ge=0, le=1)
    reason: str = ""


class DraftReply(Model):
    text: str = ""
    fact_ids: list[int] = []


class InterpretedRequirement(Model):
    number: int
    match: Match
    fact_ids: list[int] = []
    reason: str = ""


class InterpretReply(Model):
    requirements: list[InterpretedRequirement]


def prompt(name: str) -> str:
    return files("careerpilot").joinpath("prompts", f"{name}.md").read_text(encoding="utf-8")


def forbids_ai(*texts: str) -> bool:
    """Has the employer said that applications must not be written with AI?"""
    pattern = next(c.pattern for c in load_categories() if c.name == AI_RULE)
    return any(re.search(pattern, t or "", re.I) for t in texts)


def describe_fact(fact: Fact) -> str | None:
    """A fact in words for the AI. None for details it has no need to see."""
    c = fact.content
    match fact.kind:
        case "answer":
            if is_demographic_answer(c):
                return None
            return f"Asked: {c['question'] or c.get('topic')} Answered: {c['answer']}"
        case "residence":
            return "Lives in " + ", ".join(filter(None, [c["city"], c["state"], c["country"]]))
        case "work_authorization":
            may = "May" if c["authorized"] else "May not"
            need = "needs" if c["needs_sponsorship"] else "does not need"
            return f"{may} work in {c['country']}; {need} sponsorship there, now or in the future"
        case "employer_record":
            whole = "Complete" if c["complete"] else "Incomplete"
            return f"{whole} list of employers: {', '.join(c['employers'])}"
        case "availability":
            return f"Notice period: {c['notice_period']}; earliest start: {c['earliest_start']}"
        case "experience":
            period = f"{c['start'][:7]} to {(c['end'] or 'now')[:7]}"
            team = f", managed {c['people_managed']} people" if c["people_managed"] else ""
            return f"{c['title']} at {c['company']}, {period}{team}. {' '.join(c['highlights'])}"
        case "skill":
            return f"Skill: {c['name']}" + (f", {c['years']:g} years" if c["years"] else "")
        case "education":
            subject = f" in {c['field']}" if c["field"] else ""
            return f"{c['level'].capitalize()} degree{subject}, {c['institution']}"
        case "certification" | "industry":
            return f"{fact.kind.capitalize()}: {c['name']}"
        case "accomplishment":
            return c["text"] + (f" ({c['company']})" if c["company"] else "")
    return None  # Contact details and salary.


def _shown(facts: list[Fact]) -> dict[int, str]:
    return {f.id: text for f in facts if (text := describe_fact(f))}


# --- Storage ----------------------------------------------------------------------------


def _remembered(
    ws: CandidateWorkspace, provider: Provider, kind: str, name: str, data: dict, facts: list[Fact]
) -> tuple[AISuggestion | None, str]:
    key = digest(
        kind,
        prompt(name),
        provider.name,
        provider.model,
        data,
        sorted(f.fingerprint for f in facts),
    )
    return ws.session.scalar(ws.query(AISuggestion).where(AISuggestion.key == key)), key


def _store(
    ws: CandidateWorkspace, provider: Provider, kind: str, key: str, label: str, status: str,
    output: dict, context: dict | None = None,
) -> AISuggestion:  # fmt: skip
    row = AISuggestion(
        candidate_id=ws.candidate.id, kind=kind, key=key, label=label, status=status,
        output=output, context=context or {}, provider=provider.name, model=provider.model,
    )  # fmt: skip
    ws.session.add(row)
    ws.session.flush()
    ws.audit("agent", f"ai.{kind}", row, {"status": status, "model": provider.model})
    # The next reply can take a minute, and an unsaved change would keep others from writing.
    ws.session.commit()
    return row


# --- Matching a question to a fact ------------------------------------------------------


def _check_match(
    reply: MatchReply, item: FormField, facts: dict[int, Fact], context: JobContext
) -> str | None:
    """The answer this reply leads to, or None if it does not hold up."""
    fact = facts.get(reply.fact_id)
    if fact is None:
        return None
    category = categorize(item.label)
    if category and category.name in WORK_RIGHTS:
        # Never let a right in one country answer for another, whatever the AI says.
        source = fact.content.get("country") or fact.content.get("question") or ""
        asked = asked_countries(item.label, list(facts.values()), context)
        if not asked or not asked <= countries_in(source):
            return None
    if item.options:
        return reply.option if reply.option in item.options else None
    # Text may only be the candidate's own words.
    return fact.content["answer"] if fact.kind == "answer" else None


def match_question(
    ws: CandidateWorkspace, provider: Provider, item: FormField, facts: list[Fact],
    context: JobContext,
) -> AISuggestion | None:  # fmt: skip
    usable = [f for f in facts if f.kind != "answer" or applies(f, item, context)]
    shown = _shown(usable)
    if not shown or item.kind not in ("text", "select", "radio", "lookup"):
        return None
    data = {
        "question": item.label,
        "options": item.options,
        "job_location": context.location,
        "employer": context.employer,
        "facts": [{"id": i, "fact": text} for i, text in shown.items()],
    }
    known, key = _remembered(ws, provider, "match", "match_question", data, usable)
    if known:
        return known
    reply = provider.complete(prompt("match_question"), data, MatchReply)
    value = _check_match(reply, item, {f.id: f for f in usable if f.id in shown}, context)
    output = {"answer": value, "fact_ids": [reply.fact_id] if value else []}
    output |= {"confidence": reply.confidence, "reason": reply.reason[:300]}
    details = {"employer": context.employer, "location": context.location, "options": item.options}
    status = "pending" if value else "declined"
    return _store(ws, provider, "match", key, item.label, status, output, details)


# --- Drafting ---------------------------------------------------------------------------


def unsupported_claims(text: str, facts: list[Fact]) -> list[str]:
    """Numbers and known skills in a draft that the cited facts do not contain."""
    evidence = " ".join(describe_fact(f) or "" for f in facts)
    numbers = set(re.findall(r"\d[\d,.]*\d|\d", text)) - set(
        re.findall(r"\d[\d,.]*\d|\d", evidence)
    )
    skills = [
        name
        for name, terms in load_taxonomy().terms.items()
        if any(contains_term(t, text, case_sensitive=len(t) <= 3) for t in terms)
        and not any(contains_term(t, evidence) for t in terms)
    ]
    return sorted(numbers) + skills


def draft_answer(
    ws: CandidateWorkspace, provider: Provider, item: FormField, facts: list[Fact],
    context: JobContext,
) -> AISuggestion | None:  # fmt: skip
    """Write a text about experience. Always needs the candidate's approval."""
    career = [f for f in facts if f.kind in ("experience", "skill", "education", "certification")]
    shown = _shown(career)
    if item.kind != "text" or not shown:
        return None
    data = {
        "question": item.label,
        "employer": context.employer,
        "facts": [{"id": i, "fact": text} for i, text in shown.items()],
    }
    known, key = _remembered(ws, provider, "draft", "draft_answer", data, career)
    if known:
        return known
    reply = provider.complete(prompt("draft_answer"), data, DraftReply)
    cited = [f for f in career if f.id in reply.fact_ids]
    problems = unsupported_claims(reply.text, cited)
    usable = bool(reply.text.strip() and cited and not problems)
    output = {
        "answer": reply.text.strip()[:3000] if usable else None,
        "fact_ids": [f.id for f in cited],
        "problems": problems,
    }
    details = {"employer": context.employer, "location": context.location, "options": []}
    status = "pending" if usable else "declined"
    return _store(ws, provider, "draft", key, item.label, status, output, details)


# --- Used while preparing an application ------------------------------------------------

Interpreter = Callable[[FormField], Answer | None]


def make_interpreter(
    ws: CandidateWorkspace, provider: Provider | None, facts: list[Fact], job: Job
) -> Interpreter | None:
    """What to do with a question no rule can answer. None if AI is off or not allowed here."""
    if provider is None or forbids_ai(job.description):
        return None
    profile = ws.profile
    context = JobContext(job.company or "", job.location or "")

    def interpret(item: FormField) -> Answer | None:
        category = categorize(item.label)
        if category and category.treat in ("authorize", "decline"):
            return None  # Consent and personal characteristics are never up to an AI.
        try:
            found = match_question(ws, provider, item, facts, context)
            if (found is None or found.status == "declined") and category:
                if category.name == "Experience and skills":
                    draft_answer(ws, provider, item, facts, context)
        except AIUnavailable as problem:
            ws.audit("agent", "ai.unavailable", detail={"reason": str(problem)})
            ws.session.commit()
            return None
        direct = (
            found is not None
            and found.status == "pending"
            and profile.authorization.allow_ai_matched_answers
            and found.output["confidence"] >= profile.ai.minimum_confidence
            and not (category and category.name in SENSITIVE)
        )
        if not direct:
            return None
        return Answer((found.output["answer"],), tuple(found.output["fact_ids"]), source="ai")

    return interpret


def pending(ws: CandidateWorkspace) -> list[AISuggestion]:
    query = ws.query(AISuggestion).where(
        AISuggestion.status == "pending", AISuggestion.kind.in_(["match", "draft"])
    )
    return list(ws.session.scalars(query.order_by(AISuggestion.id)))


def approve(ws: CandidateWorkspace, suggestion_id: int, text: str | None = None) -> Fact:
    """The candidate confirms the answer. It becomes a saved answer to exactly this question."""
    row = ws.get(AISuggestion, suggestion_id)
    if row.status != "pending":
        raise ValueError("This suggestion has already been decided")
    answer = (text if text is not None else row.output["answer"]).strip()
    if not answer:
        raise ValueError("The answer is empty")
    options = row.context.get("options") or []
    if options and answer not in options:
        raise ValueError("Choose one of the options the form offers")
    category = categorize(row.label)
    depends = category is not None and category.name in WORK_RIGHTS
    places = sorted(countries_in(row.label) or countries_in(row.context.get("location") or ""))
    # Drafts are written for one employer. Rights to work hold for one country.
    fact = ws.confirm_fact(
        ApplicationAnswer(
            question=row.label,
            answer=answer,
            countries=places if depends else [],
            employers=[row.context["employer"]]
            if row.kind == "draft" and row.context["employer"]
            else [],
        ),
        source="ai-suggestion",
    )
    _decide(ws, row, "approved")
    return fact


def reject(ws: CandidateWorkspace, suggestion_id: int) -> None:
    _decide(ws, ws.get(AISuggestion, suggestion_id), "rejected")


def _decide(ws: CandidateWorkspace, row: AISuggestion, status: str) -> None:
    row.status, row.decided_at = status, utcnow()
    ws.audit("candidate", f"ai.{status}", row)
    # The same question may have been asked by several forms.
    for other in pending(ws):
        if other.id != row.id and plain_words(other.label) == plain_words(row.label):
            if status == "approved" and other.kind == "match":
                other.status, other.decided_at = "superseded", utcnow()
    ws.session.flush()


# --- Interpreting job requirements ------------------------------------------------------


def interpret_requirements(ws: CandidateWorkspace, provider: Provider, job: Job) -> int:
    """Look again at the requirements the rules could not judge. Returns how many are now clear."""
    result = EvaluationResult.model_validate(job.evaluation.result)
    unclear = [r for r in result.requirements if r.match is Match.UNCERTAIN]
    facts = [f for f in ws.facts("verified") if f.kind != "answer"]
    shown = _shown(facts)
    if not unclear or not shown:
        return 0
    data = {
        "requirements": [{"number": n, "text": r.text} for n, r in enumerate(unclear)],
        "facts": [{"id": i, "fact": text} for i, text in shown.items()],
    }
    known, key = _remembered(ws, provider, "requirements", "interpret_requirements", data, facts)
    if known is None:
        reply = provider.complete(prompt("interpret_requirements"), data, InterpretReply)
        judged = {}
        for item in reply.requirements:
            cited = [i for i in item.fact_ids if i in shown]
            positive = item.match in (Match.MET, Match.TRANSFERABLE)
            if not 0 <= item.number < len(unclear) or item.match is Match.UNCERTAIN:
                continue
            if positive and not cited:
                continue  # "Met" without evidence is not an answer.
            judged[unclear[item.number].text] = {
                "match": item.match.value, "fact_ids": cited, "reason": item.reason[:300],
            }  # fmt: skip
        prints = {str(f.id): f.fingerprint for f in facts}
        known = _store(
            ws, provider, "requirements", key, job.title, "stored", {"judged": judged},
            {"job_id": job.id, "facts": prints},
        )  # fmt: skip
    return len(known.output["judged"])


def stored_interpretations(ws: CandidateWorkspace, job: Job, facts: list[Fact]) -> dict:
    """Earlier interpretations for this job whose evidence is still confirmed."""
    current = {str(f.id): f.fingerprint for f in facts if f.status == "verified"}
    found: dict[str, RequirementResult] = {}
    query = ws.query(AISuggestion).where(AISuggestion.kind == "requirements")
    for row in ws.session.scalars(query.order_by(AISuggestion.id)):
        if row.context.get("job_id") != job.id:
            continue
        before = row.context["facts"]
        for text, judged in row.output["judged"].items():
            used = [str(i) for i in judged["fact_ids"]]
            # A "missing" verdict could be overturned by any new fact.
            same = (
                all(current.get(i) == before.get(i) for i in used)
                if used
                else current.keys() <= before.keys()
            )
            if same:
                found[text] = RequirementResult(
                    text=text, importance="mandatory", match=judged["match"],
                    reason=f"AI: {judged['reason']}", fact_ids=judged["fact_ids"], source="ai",
                )  # fmt: skip
    return found


def drop_ai_answers(form: FormReport, answers: list) -> list:
    """Remove AI matches if any page of the form turns out to forbid AI."""
    if not forbids_ai(*(f.label for f in form.fields)):
        return answers
    form.unanswered_questions += [a.question for a in answers if a.source == "ai"]
    return [a for a in answers if a.source != "ai"]
