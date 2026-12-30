"""Use cases shared by the command line and the dashboard."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

import httpx

from careerpilot.ai import interpret_requirements, stored_interpretations
from careerpilot.ai_providers import AIUnavailable, Provider
from careerpilot.answers import is_demographic_answer
from careerpilot.db import Evaluation, Fact, Job, utcnow
from careerpilot.matching.config import ScoringConfig, load_scoring
from careerpilot.matching.engine import KnownFact, evaluate
from careerpilot.schemas import CandidateProfile, JobPosting
from careerpilot.sources.feeds import JobSource
from careerpilot.sources.links import make_lead, resolve_link
from careerpilot.text import contains_term
from careerpilot.workspace import CandidateWorkspace, digest, posting_of


@dataclass
class SourceReport:
    label: str
    found: int = 0
    kept: int = 0
    new: int = 0
    error: str | None = None


def evaluate_jobs(
    ws: CandidateWorkspace, jobs: Iterable[Job] | None = None, rules: ScoringConfig | None = None,
    *, known_facts: list[Fact] | None = None,
) -> int:
    profile = ws.profile
    rules = rules or load_scoring(profile.scoring)
    # Report wrong levels now, even if there are no jobs yet.
    levels = (profile.preferences.minimum_level, profile.preferences.maximum_level)
    ranks = [rules.rank(level) for level in levels if level]
    if ranks != sorted(ranks):
        raise ValueError("The lowest level is above the highest level")
    known = ws.facts() if known_facts is None else known_facts
    if any(f.candidate_id != ws.candidate.id for f in known):
        raise ValueError("Facts must belong to the selected candidate")
    known = [
        fact for fact in known
        if fact.kind != "answer" or not is_demographic_answer(fact.content)
    ]
    facts = [
        KnownFact.parse(f.id, f.status, f.content) for f in known if f.status != "rejected"
    ]
    count = 0
    for job in ws.jobs() if jobs is None else jobs:
        if job.candidate_id != ws.candidate.id:
            raise ValueError("Jobs must belong to the selected candidate")
        result = evaluate(
            posting_of(job),
            profile,
            facts,
            rules=rules,
            interpretations=stored_interpretations(ws, job, known),
        )
        if job.evaluation is None:
            job.evaluation = Evaluation(candidate_id=ws.candidate.id, job_id=job.id)
        job.evaluation.score = result.score
        job.evaluation.confidence = result.confidence
        job.evaluation.recommendation = result.recommendation
        job.evaluation.role_type = result.role_type.value
        job.evaluation.result = result.model_dump(mode="json")
        job.evaluation.created_at = utcnow()
        count += 1
    ws.session.flush()
    return count


def save_settings(ws: CandidateWorkspace, profile: CandidateProfile) -> None:
    """Store what the candidate wants and allows, and score every job again. Facts are untouched."""
    if profile.slug != ws.candidate.slug:
        raise ValueError("These settings belong to another candidate")
    before, after = ws.candidate.profile, profile.model_dump(mode="json")
    ws.candidate.profile = after
    changed = sorted(k for k in after if before.get(k) != after[k])
    ws.audit("candidate", "settings.saved", detail={"changed": changed})
    evaluate_jobs(ws)


def interpret_jobs(ws: CandidateWorkspace, provider: Provider, limit: int) -> tuple[int, int]:
    """Let AI judge unclear requirements of the most promising jobs. Returns (jobs, clarified)."""
    evaluate_jobs(ws)
    promising = [
        j for j in ws.jobs()
        if j.evaluation.recommendation != "reject" and j.description_complete and not j.application
    ]  # fmt: skip
    promising.sort(key=lambda j: j.evaluation.score, reverse=True)
    clarified = 0
    for job in promising[:limit]:
        try:
            clarified += interpret_requirements(ws, provider, job)
        except AIUnavailable as problem:
            ws.audit("agent", "ai.unavailable", detail={"reason": str(problem)})
            ws.session.commit()
            raise ValueError(str(problem)) from problem
        ws.session.commit()
    evaluate_jobs(ws, promising[:limit])
    return len(promising[:limit]), clarified


def _describe(error: Exception) -> str:
    # Request URLs can contain API keys, so never echo httpx's own message.
    if isinstance(error, httpx.HTTPStatusError):
        return f"{error.request.url.host} answered HTTP {error.response.status_code}"
    if isinstance(error, httpx.HTTPError):
        return f"Could not reach the site ({type(error).__name__})"
    return f"Unexpected response ({type(error).__name__})"


def discover(ws: CandidateWorkspace, sources: Iterable[JobSource]) -> list[SourceReport]:
    """Run each source independently; one failing source does not stop the rest."""
    keywords = ws.profile.discovery.title_keywords
    reports = []
    for source in sources:
        report = SourceReport(source.label)
        touched = []
        try:
            for posting in source.fetch():
                report.found += 1
                if keywords and not any(contains_term(k, posting.title) for k in keywords):
                    continue
                job, created = ws.save_job(posting)
                touched.append(job)
                report.kept += 1
                report.new += created
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
            report.error = _describe(error)
        evaluate_jobs(ws, touched)
        ws.audit(
            "agent",
            "discovery.ran",
            detail={"source": source.label, "found": report.found, "new": report.new,
                    "error": report.error},
        )  # fmt: skip
        ws.session.commit()
        reports.append(report)
    return reports


def add_job(
    ws: CandidateWorkspace, *, url: str, title: str, company: str, location: str, description: str
) -> tuple[Job, bool]:
    """Save one job as the candidate describes it, and score it. Returns (job, whether it is new).

    Nothing is read from the link. It identifies the posting, so the same link is the same job.
    """
    url, title, company = url.strip(), title.strip(), company.strip()
    for name, value in (("job title", title), ("employer", company), ("description", description)):
        if not value.strip():
            raise ValueError(f"Enter the {name}")
    if url and not re.match(r"https?://[^\s/]+", url):
        raise ValueError("The link must start with https:// or http://, or stay empty")
    if url:
        posting = make_lead(url)
    else:
        same = digest(*(v.strip().casefold() for v in (title, company, location)))
        posting = JobPosting(source="manual", source_job_id=same[:32], title=title)
    job, new = ws.save_job(
        posting.model_copy(
            update={
                "title": title,
                "company": company,
                "location": location.strip() or None,
                "description": description.strip(),
                "description_complete": True,
            }
        )
    )
    evaluate_jobs(ws, [job])
    ws.audit("candidate", "job.entered", job, {"new": new})
    return job, new


def add_links(
    ws: CandidateWorkspace, links: dict[str, str | None], client: httpx.Client | None
) -> list[tuple[Job, str | None]]:
    """Save each link as a full posting, or as a lead with the reason it could not be read."""
    saved = []
    for url, title in links.items():
        try:
            posting, reason = resolve_link(url, client)
        except (httpx.HTTPError, KeyError, TypeError) as error:
            posting, reason = make_lead(url), _describe(error)
        if not posting.description_complete and title and not posting.company:
            posting = posting.model_copy(update={"title": title})
        job, _ = ws.save_job(posting)
        evaluate_jobs(ws, [job])
        ws.audit("candidate", "job.added", job, {"platform": job.platform})
        ws.session.commit()
        saved.append((job, reason))
    return saved
