"""What a candidate should do next: first the setup, then whatever needs attention today.

Everything is derived from what is stored, so it is always right and needs no upkeep. Pages are
named as in the dashboard.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import func, select

from careerpilot.db import Application, ApplicationPackage, AuditEvent, Submission
from careerpilot.followup import due_follow_ups, messages
from careerpilot.history import submissions
from careerpilot.workflow import awaiting_approval, waiting_handoffs
from careerpilot.workspace import CandidateWorkspace

_NO_HISTORY = "history.none_before"
GOOD = ("strong", "good")


@dataclass(frozen=True)
class Step:
    title: str
    hint: str
    page: str
    done: bool


@dataclass(frozen=True)
class Task:
    text: str
    page: str


def nothing_applied_before(ws: CandidateWorkspace) -> None:
    """The candidate says that there is nothing to record from before CareerPilot."""
    ws.audit("candidate", _NO_HISTORY)
    ws.session.flush()


def first_steps(ws: CandidateWorkspace) -> list[Step]:
    """The way from an empty profile to the first application, in order."""
    unchecked, confirmed = ws.facts("unverified"), ws.facts("verified")
    kinds = {f.kind for f in confirmed}
    wishes = ws.profile.preferences
    jobs = ws.jobs()

    def exists(query) -> bool:
        return ws.session.scalar(query.limit(1)) is not None

    prepared = exists(ws.query(ApplicationPackage))
    said_none = exists(ws.query(AuditEvent).where(AuditEvent.action == _NO_HISTORY))
    sent = ws.session.scalar(
        select(func.count(Submission.id)).where(
            Submission.candidate_id == ws.candidate.id, Submission.application_id.is_not(None)
        )
    )
    return [
        Step(
            "Check your facts",
            f"{_count(len(unchecked), 'fact waits', 'facts wait')} for you. Correct what is wrong "
            "and confirm the rest."
            if unchecked
            else "Add your jobs, education and skills.",
            "My facts",
            not unchecked and "experience" in kinds,
        ),
        Step(
            "Say what you are looking for",
            "Enter at least the job titles you want.",
            "My job search",
            bool(wishes.target_titles),
        ),
        Step(
            "Answer the usual questions once",
            "Enter where you live and where you may work.",
            "My answers",
            {"residence", "work_authorization"} <= kinds,
        ),
        Step(
            "Record where you already applied",
            "CareerPilot can only prevent double applications it knows about.",
            "History",
            said_none or bool(submissions(ws)),
        ),
        Step(
            "Add your first job",
            "Copy a job from your browser and see how it fits.",
            "Add a job",
            any(j.description_complete for j in jobs),
        ),
        Step(
            "Prepare an application",
            "Shortlist a job that fits, then click Prepare a kit.",
            "Applications" if any(j.application for j in jobs) else "Jobs",
            prepared,
        ),
        Step(
            "Apply, and say what happened",
            "Send it on the employer's website, then record it.",
            "Applications",
            bool(sent),
        ),
    ]


def _count(number: int, one: str, many: str) -> str:
    return f"1 {one}" if number == 1 else f"{number} {many}"


def tasks(ws: CandidateWorkspace) -> list[Task]:
    """What needs the candidate now, the most urgent first."""

    def state(*names: str) -> int:
        return ws.session.scalar(
            select(func.count(Application.id)).where(
                Application.candidate_id == ws.candidate.id, Application.state.in_(names)
            )
        )

    jobs = ws.jobs()
    good = [
        j for j in jobs
        if j.application is None and j.evaluation and j.description_complete
        and j.evaluation.recommendation in GOOD
    ]  # fmt: skip
    incomplete = sum(not j.description_complete and j.application is None for j in jobs)
    found = [
        (state("submission_unknown"), "application may or may not have arrived. Find out",
         "applications may or may not have arrived. Find out", "Applications"),
        (len(messages(ws, "pending")), "message waits for your decision",
         "messages wait for your decision", "Messages"),
        (len(waiting_handoffs(ws)), "application you took over some days ago. What happened?",
         "applications you took over some days ago. What happened?", "Applications"),
        (len(awaiting_approval(ws)), "application waits for your approval",
         "applications wait for your approval", "Applications"),
        (state("exception", "failed", "needs_verification") - _waiting_exceptions(ws),
         "application needs you", "applications need you", "Applications"),
        (len(ws.facts("unverified")), "fact is not confirmed yet",
         "facts are not confirmed yet", "My facts"),
        (len(due_follow_ups(ws)), "employer to ask for news", "employers to ask for news",
         "Messages"),
        (len(good), "good job you have not decided about",
         "good jobs you have not decided about", "Jobs"),
        (incomplete, "job without a description", "jobs without a description", "Jobs"),
    ]  # fmt: skip
    return [Task(_count(n, one, many), page) for n, one, many, page in found if n > 0]


def _waiting_exceptions(ws: CandidateWorkspace) -> int:
    """Already counted as waiting for approval."""
    return sum(a.state == "exception" for a in awaiting_approval(ws))
