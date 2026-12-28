"""Application history and duplicate prevention.

Answers one question: has this candidate already applied, or possibly applied, to this position?

  * Same requisition ID or application link: the same position. Never submitted to again.
  * Same employer and title, without proof either way: the candidate decides.

History is separate from application status, so withdrawing or being rejected changes nothing.
"""

from __future__ import annotations

import io
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import pandas as pd
from sqlalchemy import delete, select

from careerpilot.db import Application, Job, PositionClaim, Submission
from careerpilot.sources.feeds import employer_key, requisition_key
from careerpilot.sources.links import canonical_url
from careerpilot.workspace import CandidateWorkspace

# --- Identifying a position -------------------------------------------------------------

_POSTING_IDS = {
    "greenhouse": r"greenhouse\.io/[\w-]+/jobs/(\d+)|[?&]gh_jid=(\d+)",
    "lever": r"lever\.co/[\w.-]+/([0-9a-f-]{36})",
    "ashby": r"ashbyhq\.com/[^/]+/([0-9a-f-]{36})",
    "smartrecruiters": r"smartrecruiters\.com/[^/]+/(\d{6,})",
    "workable": r"workable\.com/[^/]+/j/(\w+)",
    "icims": r"([\w-]+)\.icims\.com/jobs/(\d+)",
    "workday": r"([\w-]+)\.(?:wd\d+\.)?myworkday(?:jobs|site)\.com/.*"
    r"_([a-z]*-?\d+)(?:-\d{1,2})?(?:[/?]|$)",
    "linkedin": r"linkedin\.com/jobs/view/(\d+)",
    "indeed": r"indeed\.com/.*[?&]jk=(\w+)",
    "adzuna": r"adzuna\.[\w.]+/(?:jobs/)?(?:land/ad|details)/(\d+)",
}
# Systems where the employer itself creates the posting. Two different IDs from one of these
# are evidence of two openings; two different LinkedIn IDs are not.
_EMPLOYER_SYSTEMS = {
    "greenhouse", "lever", "ashby", "smartrecruiters", "workable", "icims", "workday",
}  # fmt: skip
_LISTING_PAGES = {"", "careers", "jobs", "openings", "positions", "search", "job-search", "en-us"}


def url_keys(url: str | None) -> set[str]:
    if not url or not re.match(r"https?://", url, re.I):
        return set()
    url = canonical_url(url)
    keys = set()
    for system, pattern in _POSTING_IDS.items():
        if match := re.search(pattern, url, re.I):
            keys.add(":".join([system, *(g.lower() for g in match.groups() if g)]))
    parts = urlsplit(url)
    host = (parts.hostname or "").removeprefix("www.")
    path = re.sub(r"/(apply|application)$", "", parts.path.rstrip("/"))
    query = "&".join(sorted(filter(None, parts.query.split("&"))))
    # A general careers page is not a position.
    if query or path.rsplit("/", 1)[-1].lower() not in _LISTING_PAGES:
        keys.add(f"url:{host}{path}" + (f"?{query}" if query else ""))
    return {k[:500] for k in keys}


def _words(text: str | None) -> set[str]:
    text = re.sub(r"\bunited states(?: of america)?\b|\bu\.?s\.?a\.?\b|\bu\.s\.", "us", text or "",
                  flags=re.I)  # fmt: skip
    return set(re.findall(r"[^\W_]+", text.casefold()))


_ABBREVIATIONS = {
    "sr": "senior", "jr": "junior", "mgr": "manager", "dir": "director", "eng": "engineer",
}  # fmt: skip
_TITLE_NOISE = {"of", "the", "and", "for", "in", "a", "an", "to", "remote", "hybrid", "onsite"}


def _title_words(title: str | None) -> set[str]:
    title = re.sub(r"\bvp\b", "vice president", title or "", flags=re.I)
    return {_ABBREVIATIONS.get(w, w) for w in _words(title)} - _TITLE_NOISE


@dataclass(frozen=True)
class Position:
    employer: str | None
    title: str | None
    location: str | None
    keys: frozenset[str]

    @classmethod
    def of_job(cls, job: Job) -> Position:
        keys = set(job.requisition_keys or []) | url_keys(job.url) | url_keys(job.apply_url)
        system = job.source.split(":")[0].removesuffix("-eu")
        if system in ("greenhouse", "lever", "adzuna"):
            keys.add(f"{system}:{job.source_job_id.lower()}")
        return cls(job.company, job.title, job.location, frozenset(keys))

    @classmethod
    def of_submission(cls, s: Submission) -> Position:
        return cls(s.employer, s.title, s.location, frozenset(s.keys))


def compare(a: Position, b: Position) -> Literal["same", "possible", "different"]:
    if a.keys & b.keys:
        return "same"
    if a.employer and b.employer and employer_key(a.employer) != employer_key(b.employer):
        return "different"
    if not a.title or not b.title or _title_words(a.title) != _title_words(b.title):
        return "different"
    # A new requisition needs evidence: its own ID in the same system, and another place.
    systems = [{k.split(":")[0] for k in p.keys} & _EMPLOYER_SYSTEMS for p in (a, b)]
    places = [_words(p.location) for p in (a, b)]
    if systems[0] & systems[1] and all(places) and not places[0] & places[1]:
        return "different"
    return "possible"


# --- Looking up history -----------------------------------------------------------------


def submissions(ws: CandidateWorkspace, *, include_void: bool = False) -> list[Submission]:
    query = ws.query(Submission).order_by(Submission.id.desc())
    if not include_void:
        query = query.where(Submission.status != "void")
    return list(ws.session.scalars(query))


def describe(s: Submission) -> str:
    name = " at ".join(filter(None, [s.title, s.employer])) or s.url or "an unnamed position"
    when = f" on {s.submitted_on:%Y-%m-%d}" if s.submitted_on else ""
    return f"{name}{when}"


@dataclass
class Duplicates:
    same: list[Submission] = field(default_factory=list)
    possible: list[Submission] = field(default_factory=list)
    in_progress: list[Job] = field(default_factory=list)

    def reasons(self) -> list[str]:
        return [
            *(
                f"Possibly already submitted, outcome unknown: {describe(s)}"
                if s.status == "pending"
                else f"Already applied to this position: {describe(s)}"
                for s in self.same
            ),
            *(f"Possible duplicate, needs your review: {describe(s)}" for s in self.possible),
            *(f"Another application for this position is in progress: {j.title}"
              for j in self.in_progress),
        ]  # fmt: skip


def find_duplicates(
    ws: CandidateWorkspace, job: Job, application: Application | None = None
) -> Duplicates:
    position, found = Position.of_job(job), Duplicates()
    for s in submissions(ws):
        own = application is not None and s.application_id == application.id
        result = "same" if own else compare(position, Position.of_submission(s))
        if result == "same":
            found.same.append(s)
        elif result == "possible" and s.id not in (
            application.distinct_from if application else []
        ):
            found.possible.append(s)
    active = (
        select(Job)
        .join(Application, Application.job_id == Job.id)
        .where(
            Application.candidate_id == ws.candidate.id,
            Application.job_id != job.id,
            Application.state.in_(
                ["authorized", "applying", "failed", "needs_verification", "handed_over"]
            ),
        )
    )
    found.in_progress = [
        other
        for other in ws.session.scalars(active)
        if compare(position, Position.of_job(other)) == "same"
    ]
    return found


def confirm_distinct(ws: CandidateWorkspace, application_id: int, submission_id: int) -> None:
    """The candidate states that a possible duplicate is a different position."""
    application = ws.get(Application, application_id)
    submission = ws.get(Submission, submission_id)
    found = find_duplicates(ws, ws.get(Job, application.job_id), application)
    if submission in found.same:
        raise ValueError("This is the same position, so it cannot be marked as different")
    if submission in found.possible:
        application.distinct_from = [*application.distinct_from, submission.id]
        ws.audit("candidate", "duplicate.dismissed", application, {"submission": submission.id})
        ws.session.flush()


# --- Limits set by the employer ---------------------------------------------------------

_NUMBERS = {
    word: number
    for number, word in enumerate(
        "one two three four five six seven eight nine ten eleven twelve".split(), start=1
    )
}
_NUMBER = r"(\d{1,3}|" + "|".join(_NUMBERS) + ")"
# Rounded up, so a limit is never thought to end too early.
_DAYS = {"day": 1, "week": 7, "month": 31, "year": 366}
_LIMIT = re.compile(
    r"\b(?:no more than|not more than|maximum of|max of|up to|at most|only|limited to|limit of)\s+"
    rf"{_NUMBER}\s+(?:\(\d+\)\s+)?(?:job |active |open |total )?applications?\b"
    rf"[^.\n]{{0,60}}?\b(?:{_NUMBER}[\s-]+)?(day|week|month|year)s?\b",
    re.I,
)


def stated_limits(description: str | None) -> list[tuple[int, int]]:
    """Limits an employer states, as (applications, days): "3 applications in any 90 days"."""

    def number(text: str | None) -> int:
        return int(_NUMBERS.get(text.lower(), text)) if text else 1

    found = []
    for sentence in re.split(r"(?<=[.!])\s|\n", description or ""):
        about_candidates = re.search(r"\b(?:candidates?|applicants?|you)\b", sentence, re.I)
        if about_candidates and re.search(r"\b(?:submit|apply|limit(?:ed)?)\b", sentence, re.I):
            found += [
                (number(m[1]), number(m[2]) * _DAYS[m[3].lower()])
                for m in _LIMIT.finditer(sentence)
            ]
    if not found and re.search(r"^\W*application limits?\s*:", description or "", re.I | re.M):
        return [(1, 366)]  # There is a limit, but it cannot be read. Assume a strict one.
    return found


def employer_limits(
    ws: CandidateWorkspace, job: Job, application: Application | None = None
) -> list[str]:
    """Limits stated in the posting that one more application would exceed.

    Counts applications made anywhere, those already approved to go, and those the candidate is
    dealing with.
    """
    limits = stated_limits(job.description)
    if not limits:
        return []
    today, employer = date.today(), employer_key(job.company)
    own = application.id if application else 0
    dates = [
        # Without a date, it was sent no later than it was recorded.
        s.submitted_on or s.created_at.date()
        for s in submissions(ws)
        if s.application_id != own and employer_key(s.employer) == employer
    ]
    approved = ws.session.scalars(
        select(Job.company)
        .join(Application, Application.job_id == Job.id)
        .where(
            Application.candidate_id == ws.candidate.id,
            Application.id != own,
            Application.state.in_(["authorized", "applying", "handed_over"]),
        )
    )
    dates += [today for company in approved if employer_key(company) == employer]
    problems = []
    for allowed, days in limits:
        count = sum(sent > today - timedelta(days=days) for sent in dates)
        if count >= allowed:
            problems.append(
                f"{job.company or 'The employer'} accepts at most {allowed} application(s) in "
                f"{days} days, and {count} are on record"
            )
    return problems


# --- Recording --------------------------------------------------------------------------


def record_submission(
    ws: CandidateWorkspace,
    position: Position,
    *,
    origin: Literal["agent", "manual", "external"],
    uncertain: bool = False,
    url: str | None = None,
    application: Application | None = None,
    submitted_on: date | None = None,
    confirmation: str | None = None,
    note: str | None = None,
) -> Submission:
    """Add to history and claim the position.

    For the agent, any existing claim raises IntegrityError, so it must not submit. People may
    record what really happened, even if they applied twice. `uncertain` means it may not have
    arrived; it blocks further applications all the same.
    """
    submission = Submission(
        candidate_id=ws.candidate.id,
        application_id=application.id if application else None,
        origin=origin,
        status="pending" if origin == "agent" or uncertain else "confirmed",
        employer=position.employer,
        title=position.title,
        location=position.location,
        url=canonical_url(url) if url else None,
        keys=sorted(position.keys),
        submitted_on=submitted_on,
        confirmation=confirmation,
        note=note,
    )
    ws.session.add(submission)
    ws.session.flush()
    keys = set(position.keys)
    if origin != "agent":
        claims = ws.session.scalars(
            select(PositionClaim.key).where(PositionClaim.candidate_id == ws.candidate.id)
        )
        keys -= set(claims)
    ws.session.add_all(
        PositionClaim(candidate_id=ws.candidate.id, submission_id=submission.id, key=k)
        for k in sorted(keys)
    )
    ws.session.flush()
    actor = "agent" if origin == "agent" else "candidate"
    ws.audit(actor, "submission.recorded", submission, {"origin": origin})
    return submission


def void(
    ws: CandidateWorkspace, submission: Submission, reason: str, actor: str = "candidate"
) -> None:
    """Keep the entry but stop it blocking. Only for applications that were never sent."""
    submission.status = "void"
    submission.note = "; ".join(filter(None, [submission.note, f"Void: {reason}"]))
    ws.session.flush()
    ws.session.execute(
        delete(PositionClaim).where(
            PositionClaim.candidate_id == ws.candidate.id,
            PositionClaim.submission_id == submission.id,
        )
    )
    # Another entry for the same position may have been relying on this one's claims.
    free = set(submission.keys)
    for other in submissions(ws):
        taken = free & set(other.keys)
        free -= taken
        ws.session.add_all(
            PositionClaim(candidate_id=ws.candidate.id, submission_id=other.id, key=k)
            for k in taken
        )
    ws.session.flush()
    ws.audit(actor, "submission.voided", submission, {"reason": reason})


def record_external(
    ws: CandidateWorkspace,
    *,
    employer: str | None = None,
    title: str | None = None,
    location: str | None = None,
    url: str | None = None,
    requisition_id: str | None = None,
    submitted_on: date | None = None,
    note: str | None = None,
) -> tuple[Submission, bool]:
    """Record an application made outside CareerPilot. Returns (entry, created)."""
    employer, title, location, url, note = (
        (v or "").strip() or None for v in (employer, title, location, url, note)
    )
    if url and not re.match(r"https?://", url, re.I):
        raise ValueError(f"Not a web link: {url}")
    keys = url_keys(url) | set(requisition_key(employer, requisition_id))
    if not (employer and title) and not keys:
        raise ValueError("Give the employer and title, or a link to the specific job")
    if submitted_on and submitted_on > date.today():
        raise ValueError("The application date is in the future")
    position = Position(employer, title, location, frozenset(keys))
    for known in submissions(ws):
        dates = {known.submitted_on, submitted_on} - {None}
        result = compare(position, Position.of_submission(known))
        repeated = result == "possible" and known.submitted_on == submitted_on and not keys
        if len(dates) <= 1 and (result == "same" or repeated):
            return known, False
    entry = record_submission(
        ws, position, origin="external", url=url, submitted_on=submitted_on, note=note
    )
    return entry, True


# --- Importing --------------------------------------------------------------------------

_COLUMNS = {
    "employer": {"employer", "company", "company name", "organization"},
    "title": {"title", "job title", "position", "role"},
    "location": {"location", "job location"},
    "url": {"url", "link", "job url", "job link", "application url"},
    "requisition_id": {"requisition", "requisition id", "job id", "req id"},
    "submitted_on": {"date", "date applied", "applied", "applied on", "application date",
                     "submitted", "submitted on"},
    "note": {"note", "notes", "status", "outcome"},
}  # fmt: skip


@dataclass
class ImportReport:
    added: int = 0
    known: int = 0
    problems: list[str] = field(default_factory=list)


def import_history(ws: CandidateWorkspace, filename: str, content: bytes) -> ImportReport:
    """Read a spreadsheet of past applications. Every row that cannot be used is reported."""
    readers = {".csv": pd.read_csv, ".xlsx": pd.read_excel}
    reader = readers.get(Path(filename).suffix.lower())
    if reader is None:
        raise ValueError("Use a .csv or .xlsx file")
    try:
        table = reader(io.BytesIO(content), dtype=str, keep_default_na=False)
    except Exception as error:
        raise ValueError(f"Could not read {filename}; is it a valid file?") from error

    columns: dict[str, str] = {}
    for column in table.columns:
        name = " ".join(re.findall(r"[a-z]+", str(column).lower()))
        for target, aliases in _COLUMNS.items():
            if name in aliases:
                columns.setdefault(target, column)
    if not ({"employer", "title"} <= set(columns) or "url" in columns):
        raise ValueError("The file needs Employer and Title columns, or a Link column")

    report = ImportReport()
    for number, row in enumerate(table.to_dict("records"), start=2):
        values = {target: str(row[column]).strip() for target, column in columns.items()}
        if not any(values.values()):
            continue
        if text := values.pop("submitted_on", ""):
            parsed = pd.to_datetime(text, errors="coerce")
            if pd.isna(parsed) or parsed.date() > date.today():
                # Still worth recording: an application without a date must block duplicates.
                report.problems.append(f"Row {number}: date not usable, recorded without it")
            else:
                values["submitted_on"] = parsed.date()
        try:
            _, created = record_external(ws, **values)
        except ValueError as error:
            report.problems.append(f"Row {number}: not recorded. {error}")
            continue
        report.added += created
        report.known += not created
    ws.audit("candidate", "history.imported", detail={"added": report.added, "known": report.known})
    return report


def applied_status(ws: CandidateWorkspace, jobs: Iterable[Job]) -> dict[int, str]:
    """For the job list: which jobs match something already in history."""
    past = [Position.of_submission(s) for s in submissions(ws)]
    found = {}
    for job in jobs if past else ():
        position = Position.of_job(job)
        results = {compare(position, p) for p in past}
        if "same" in results:
            found[job.id] = "already applied"
        elif "possible" in results:
            found[job.id] = "possibly applied"
    return found
