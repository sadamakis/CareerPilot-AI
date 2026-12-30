"""Explicit, candidate-scoped discovery from configured public job boards."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

import httpx
from keyring.errors import KeyringError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import joinedload

from careerpilot import modes
from careerpilot.broad_discovery import check_preferences
from careerpilot.daily import AlreadyRunning, only_one
from careerpilot.db import AuditEvent, Job, utcnow
from careerpilot.history import Position, compare
from careerpilot.matching.config import load_scoring
from careerpilot.schemas import AdzunaSearch, DiscoveryEmployer
from careerpilot.services import _describe, evaluate_jobs
from careerpilot.settings import get_secret
from careerpilot.sites import site_rule
from careerpilot.sources.feeds import (
    Adzuna,
    FetchReport,
    GreenhouseBoard,
    LeverSite,
    PartialFetchError,
    employer_key,
)
from careerpilot.sources.http import make_client
from careerpilot.workspace import CandidateWorkspace


@dataclass
class EmployerResult:
    name: str
    provider: str
    retrieved: int = 0
    saved: int = 0
    skipped: int = 0
    updated: int = 0
    invalid: int = 0
    error: str | None = None
    excluded: int = 0
    needs_verification: int = 0


@dataclass
class EvaluationFailure:
    job_id: int
    category: str


@dataclass
class EvaluationSummary:
    evaluated: int = 0
    waiting: int = 0
    incomplete: int = 0
    failed: int = 0
    disabled: bool = False
    error: str | None = None
    failures: list[EvaluationFailure] = field(default_factory=list)
    audit_error: str | None = None


@dataclass
class DiscoveryResult:
    at: datetime = field(default_factory=utcnow)
    employers: list[EmployerResult] = field(default_factory=list)
    audit_error: str | None = None
    new_job_ids: list[int] = field(default_factory=list)
    review_job_ids: list[int] = field(default_factory=list)
    review_incomplete: int = 0
    evaluation: EvaluationSummary | None = None


class DiscoverySource(Protocol):
    def fetch_report(self) -> FetchReport: ...


@dataclass(frozen=True)
class BroadSearch:
    name: str
    provider: str = "adzuna"


class BroadConfigurationError(ValueError):
    """A broad source cannot be used with the current candidate configuration."""


class AdzunaDiscovery:
    def __init__(self, ws: CandidateWorkspace, client: httpx.Client, search: AdzunaSearch | None):
        self.ws, self.client, self.search = ws, client, search

    def fetch_report(self) -> FetchReport:
        if self.search is None:
            raise BroadConfigurationError("Add a target title or discovery keyword first.")
        try:
            app_id = get_secret(self.ws.settings, "adzuna_app_id")
            app_key = get_secret(self.ws.settings, "adzuna_app_key")
        except KeyringError as error:
            raise BroadConfigurationError("The credential store could not be read.") from error
        if not (app_id and app_key):
            raise BroadConfigurationError("Adzuna credentials are not configured.")
        return Adzuna(self.client, self.search, app_id, app_key).fetch_report()


SourceSpec = DiscoveryEmployer | BroadSearch


def _broad_sources(
    ws: CandidateWorkspace, client: httpx.Client
) -> list[tuple[SourceSpec, DiscoverySource]]:
    config = ws.profile.discovery
    if not config.broad_country:
        return []
    titles = [title.strip() for title in ws.profile.preferences.target_titles if title.strip()]
    titles = list(dict.fromkeys(titles or [k.strip() for k in config.title_keywords if k.strip()]))
    searches = [
        AdzunaSearch(country=config.broad_country, what=title) for title in titles
    ] or [None]
    return [
        (BroadSearch(f"Adzuna search {index}"), AdzunaDiscovery(ws, client, search))
        for index, search in enumerate(searches, 1)
    ]


def _source(client: httpx.Client, employer: DiscoveryEmployer) -> DiscoverySource:
    if employer.provider == "greenhouse":
        return GreenhouseBoard(client, employer.identifier, company=employer.name)
    return LeverSite(client, employer.identifier, employer.provider, company=employer.name)


def _permitted(employer: SourceSpec) -> bool:
    if isinstance(employer, BroadSearch):
        return site_rule(employer.provider).discover.status == "authorized"
    platform = "lever" if employer.provider == "lever-eu" else employer.provider
    return site_rule(platform, employer_key(employer.name)).discover.status == "authorized"


def _enabled_employers(ws: CandidateWorkspace) -> list[DiscoveryEmployer]:
    return [employer for employer in ws.profile.discovery.employers if employer.enabled]


def _run_sources(
    ws: CandidateWorkspace, sources: list[tuple[SourceSpec, DiscoverySource]]
) -> DiscoveryResult:
    result = DiscoveryResult()
    for employer, source in sources:
        report = EmployerResult(employer.name, employer.provider)
        result.employers.append(report)
        if not _permitted(employer):
            report.error = "Discovery is not authorized by the current platform policy."
            continue
        try:
            fetched = source.fetch_report()
            report.retrieved, report.invalid = fetched.retrieved, fetched.invalid
        except BroadConfigurationError as error:
            report.error = str(error)
            continue
        except PartialFetchError as error:
            report.retrieved, report.invalid = error.retrieved, error.invalid
            report.error = (
                "Source failed after partial retrieval; no jobs saved. "
                f"{_describe(error.__cause__ or error)}"
            )
            continue
        except (
            httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError, OverflowError
        ) as error:
            report.error = _describe(error)
            continue
        try:
            new_ids: list[int] = []
            review_ids: list[int] = []
            review_incomplete = 0
            rules = load_scoring(ws.profile.scoring) if isinstance(employer, BroadSearch) else None
            for posting in fetched.postings:
                old = ws.session.scalar(
                    ws.query(Job).where(
                        Job.source == posting.source,
                        Job.source_job_id == posting.source_job_id,
                    )
                )
                if old is None:
                    check = check_preferences(posting, ws.profile, rules) if rules else None
                    if check and check.status == "excluded":
                        report.excluded += 1
                        continue
                    if check:
                        posting = posting.model_copy(update={"source_metadata": {
                            **posting.source_metadata,
                            "careerpilot_preference_check": {
                                "status": check.status, "reasons": list(check.reasons),
                            },
                        }})
                    job, created = ws.save_job(
                        posting, enrich_fields=False, refresh_existing=False
                    )
                    if created:
                        new_ids.append(job.id)
                        report.saved += 1
                        if check and check.status == "needs_verification":
                            review_ids.append(job.id)
                            review_incomplete += int(
                                not posting.description_complete or not posting.description.strip()
                            )
                            report.needs_verification += 1
                    else:
                        old = job
                if old is not None:
                    old.last_seen_at = utcnow()
                    metadata = {**old.source_metadata, **posting.source_metadata}
                    if metadata != old.source_metadata:
                        old.source_metadata = metadata
                        report.updated += 1
                    else:
                        report.skipped += 1
            ws.session.commit()
            result.new_job_ids.extend(new_ids)
            result.review_job_ids.extend(review_ids)
            result.review_incomplete += review_incomplete
        except (SQLAlchemyError, ValueError):
            ws.session.rollback()
            report.saved = report.skipped = report.updated = report.needs_verification = 0
            report.error = (
                "Could not process this source's jobs. Check settings and jobs before retrying."
            )
    try:
        ws.audit(
            "candidate",
            "discovery.h1",
            detail={
                "employers": len(result.employers),
                "retrieved": sum(r.retrieved for r in result.employers),
                "saved": sum(r.saved for r in result.employers),
                "skipped": sum(r.skipped for r in result.employers),
                "updated": sum(r.updated for r in result.employers),
                "invalid": sum(r.invalid for r in result.employers),
                "excluded": sum(r.excluded for r in result.employers),
                "needs_verification": sum(r.needs_verification for r in result.employers),
                "failed": sum(r.error is not None for r in result.employers),
            },
        )
        ws.session.commit()
    except (SQLAlchemyError, ValueError):
        ws.session.rollback()
        result.audit_error = (
            "The discovery audit could not be saved. Earlier employer results remain saved; "
            "check your jobs and database."
        )
    return result


def _record_failures(ws: CandidateWorkspace, summary: EvaluationSummary) -> None:
    if not summary.failures:
        return
    try:
        ws.audit("candidate", "jobs.evaluation_failed", detail={
            "failures": [
                {"job_id": failure.job_id, "category": failure.category}
                for failure in summary.failures
            ],
        })
        ws.session.commit()
    except (ValueError, SQLAlchemyError):
        ws.session.rollback()
        summary.audit_error = "Could not save the failure record. Note the job IDs before retrying."


def _evaluate_pending(
    ws: CandidateWorkspace, jobs: list[Job], *, automatic: bool
) -> EvaluationSummary:
    pending = [job for job in jobs if job.evaluation is None]
    ready = [job for job in pending if job.description_complete and job.description.strip()]
    summary = EvaluationSummary(
        waiting=len(pending),
        incomplete=len(pending) - len(ready),
        disabled=automatic and not ws.profile.discovery.automatic_evaluation,
    )
    if summary.disabled or not ready:
        return summary
    limit = ws.profile.discovery.evaluation_limit
    selected = [(job.id, job) for job in ready[:limit]]
    try:
        rules = load_scoring(ws.profile.scoring)
        known = ws.facts()
    except (ValueError, SQLAlchemyError) as error:
        ws.session.rollback()
        category = "database" if isinstance(error, SQLAlchemyError) else "configuration"
        summary.failures = [EvaluationFailure(job_id, category) for job_id, _ in selected]
        summary.failed = len(summary.failures)
        summary.error = "Could not load scoring settings or facts. No jobs were evaluated."
        _record_failures(ws, summary)
        return summary
    for job_id, job in selected:
        try:
            ws.session.refresh(job, ["evaluation"])
            if job.evaluation is not None:
                summary.waiting -= 1
                continue
            if known is None:
                known = ws.facts()
            evaluate_jobs(ws, [job], rules, known_facts=known)
            ws.session.commit()
            summary.evaluated += 1
            summary.waiting -= 1
        except (ValueError, LookupError, SQLAlchemyError) as error:
            ws.session.rollback()
            known = None
            summary.failed += 1
            category = (
                "database" if isinstance(error, SQLAlchemyError)
                else "unavailable" if isinstance(error, LookupError)
                else "validation"
            )
            summary.failures.append(EvaluationFailure(job_id, category))
    if summary.failed:
        summary.error = (
            "Some jobs could not be assessed. Check the jobs and scoring settings before retrying."
        )
    _record_failures(ws, summary)
    return summary


def evaluate_new_jobs(ws: CandidateWorkspace, job_ids: list[int]) -> EvaluationSummary:
    """Assess newly committed jobs belonging to this candidate."""
    jobs = list(ws.session.scalars(
        ws.query(Job).where(Job.id.in_(job_ids))
        .options(joinedload(Job.evaluation))
        .order_by(Job.discovered_at, Job.id)
    ))
    return _evaluate_pending(ws, jobs, automatic=True)


def evaluate_remaining_jobs(ws: CandidateWorkspace) -> EvaluationSummary:
    """Explicitly assess a bounded batch of this candidate's unevaluated jobs."""
    with only_one(ws.settings.data_dir / "locks" / f"discovery-{ws.candidate.id}"):
        jobs = list(ws.session.scalars(
            ws.query(Job).where(~Job.evaluation.has()).options(joinedload(Job.evaluation))
            .order_by(Job.discovered_at, Job.id)
        ))
        return _evaluate_pending(ws, jobs, automatic=False)


def _discover_sources(
    ws: CandidateWorkspace, sources: list[tuple[SourceSpec, DiscoverySource]]
) -> DiscoveryResult:
    result = _run_sources(ws, sources)
    review_ids = set(result.review_job_ids)
    result.evaluation = evaluate_new_jobs(
        ws, [i for i in result.new_job_ids if i not in review_ids]
    )
    result.evaluation.waiting += len(review_ids)
    result.evaluation.incomplete += result.review_incomplete
    return result


def discover_now(ws: CandidateWorkspace) -> DiscoveryResult:
    """Make network requests only after explicit invocation and the installation's mode check."""
    modes.require_network("job discovery")
    employers = _enabled_employers(ws)
    if not employers and not ws.profile.discovery.broad_country:
        raise ValueError(
            "Choose a broad-search country or enable an employer before discovering jobs."
        )
    try:
        with only_one(ws.settings.data_dir / "locks" / f"discovery-{ws.candidate.id}"):
            with make_client() as client:
                sources = _broad_sources(ws, client)
                sources.extend((e, _source(client, e)) for e in employers)
                return _discover_sources(ws, sources)
    except AlreadyRunning as error:
        raise AlreadyRunning("Discovery is already running for this candidate.") from error


def last_discovery(ws: CandidateWorkspace) -> AuditEvent | None:
    return ws.session.scalar(
        ws.query(AuditEvent)
        .where(AuditEvent.action == "discovery.h1")
        .order_by(AuditEvent.id.desc())
        .limit(1)
    )


def possible_duplicate_jobs(ws: CandidateWorkspace, job: Job) -> list[Job]:
    position = Position.of_job(job)
    return [
        other
        for other in ws.session.scalars(select(Job).where(Job.candidate_id == ws.candidate.id))
        if other.id != job.id
        and (
            compare(position, Position.of_job(other)) == "same"
            or (
                job.company and other.company
                and compare(position, Position.of_job(other)) == "possible"
            )
        )
    ]
