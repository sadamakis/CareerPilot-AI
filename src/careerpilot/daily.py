"""One command that does a day's work for a candidate, and can be repeated at any time.

    recover -> discover -> evaluate -> submit -> prepare kits -> summary

Every step builds on what is stored, so an interrupted run is simply started again. A step that
fails does not stop the others. Only one run per candidate works at a time. What may be sent is
decided by the same rules as always; this module only calls them.
"""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from careerpilot.ai_providers import Provider
from careerpilot.attempts import recover_interrupted
from careerpilot.automation.runner import SITES, Result, run
from careerpilot.followup import due_follow_ups, messages
from careerpilot.history import find_duplicates
from careerpilot.kit import known_form, prepare_kit, read_kit
from careerpilot.packages import latest_package
from careerpilot.readiness import exclusion, measure, record_snapshot
from careerpilot.safety import stop_problem
from careerpilot.services import SourceReport, discover, evaluate_jobs
from careerpilot.sources.feeds import JobSource
from careerpilot.workflow import awaiting_approval, shortlist, waiting_handoffs
from careerpilot.workspace import CandidateWorkspace

KITS_PER_DAY = 5


class AlreadyRunning(RuntimeError):
    pass


@contextmanager
def only_one(path: Path) -> Iterator[None]:
    """Hold a lock that the operating system releases if this program dies."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = os.open(path, os.O_RDWR | os.O_CREAT)
    try:
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise AlreadyRunning("Another daily run for this candidate is still working") from error
        yield
    finally:
        os.close(handle)  # Also releases the lock.


@dataclass
class Summary:
    recovered: int = 0
    sources: list[SourceReport] = field(default_factory=list)
    results: list[Result] = field(default_factory=list)
    kits: list[str] = field(default_factory=list)
    waiting_for_approval: int = 0
    # Taken over by the candidate some days ago, without news.
    waiting_for_news: int = 0
    follow_ups: int = 0
    unread_messages: int = 0
    stopped: str | None = None
    # Step -> what went wrong.
    errors: dict[str, str] = field(default_factory=dict)

    def lines(self) -> list[str]:
        new = sum(r.new for r in self.sources)
        states = Counter(r.state.replace("_", " ") for r in self.results)
        lines = [f"New jobs: {new} from {len(self.sources)} source(s)"]
        lines += [f"Source {r.label}: {r.error}" for r in self.sources if r.error]
        if self.recovered:
            lines.append(f"Interrupted attempts closed: {self.recovered}")
        lines += [f"Applications now {state}: {count}" for state, count in states.items()]
        lines += [f"Kit ready for you: {title}" for title in self.kits]
        if self.waiting_for_approval:
            lines.append(f"Waiting for your approval: {self.waiting_for_approval}")
        if self.waiting_for_news:
            lines.append(f"Say what happened to: {self.waiting_for_news} application(s)")
        if self.follow_ups:
            lines.append(f"Time to ask for news: {self.follow_ups} application(s)")
        if self.unread_messages:
            lines.append(f"Messages waiting for your decision: {self.unread_messages}")
        if self.stopped:
            lines.append(f"NOTHING IS SENT. {self.stopped}")
        lines += [f"PROBLEM in step '{step}': {text}" for step, text in self.errors.items()]
        return lines


def _prepare_kits(ws: CandidateWorkspace) -> list[str]:
    """Kits for the best jobs that only the candidate can submit, a few each day."""
    titles = []
    jobs = [j for j in ws.jobs() if j.platform not in SITES and exclusion(ws, j) is None]
    for job in sorted(jobs, key=lambda j: -j.evaluation.score):
        if len(titles) >= KITS_PER_DAY:
            break
        application = job.application
        if application and latest_package(ws, application.id):
            if application.state != "shortlisted" or not read_kit(ws, application.id).outdated:
                continue
        elif find_duplicates(ws, job, application).reasons():
            continue
        application = application or shortlist(ws, job.id, "agent")
        prepare_kit(ws, application.id)
        ws.session.commit()
        known = "" if known_form(ws, job, application.id) else " (questions not known)"
        titles.append(f"{job.title} at {job.company or 'unknown employer'}{known}")
    return titles


def daily(
    ws: CandidateWorkspace,
    sources: Iterable[JobSource] = (),
    *,
    provider: Provider | None = None,
    on_step: Callable[[str], None] | None = None,
    **options,
) -> Summary:
    """Do whatever is possible today. `options` are passed on to `runner.run`."""
    summary = Summary()

    def step(name: str, action: Callable[[], object]) -> None:
        if on_step:
            on_step(name)
        try:
            action()
            ws.session.commit()
        except Exception as error:
            # The other steps are still useful. Details stay out: they can contain personal data.
            ws.session.rollback()
            summary.errors[name] = type(error).__name__
            ws.audit("agent", "daily.problem", detail={"step": name, "error": type(error).__name__})
            ws.session.commit()

    def submit() -> None:
        summary.results = run(ws, provider=provider, **options)

    def kits() -> None:
        summary.kits = _prepare_kits(ws)

    def recover() -> None:
        summary.recovered = recover_interrupted(ws)

    def search() -> None:
        summary.sources = discover(ws, sources)

    def conclude() -> None:
        summary.waiting_for_approval = len(awaiting_approval(ws))
        summary.waiting_for_news = len(waiting_handoffs(ws))
        summary.follow_ups = len(due_follow_ups(ws))
        summary.unread_messages = len(messages(ws, "pending"))
        summary.stopped = stop_problem(ws)
        record_snapshot(ws, measure(ws))
        ws.audit("agent", "daily.finished", detail={
            "new_jobs": sum(r.new for r in summary.sources),
            "applications": dict(Counter(r.state for r in summary.results)),
            "kits": len(summary.kits),
            "problems": list(summary.errors),
            "summary": summary.lines(),
        })  # fmt: skip

    with only_one(ws.settings.data_dir / "locks" / f"daily-{ws.candidate.id}"):
        ws.audit("agent", "daily.started")
        step("recover", recover)
        step("discover", search)
        step("evaluate", lambda: evaluate_jobs(ws))
        step("submit", submit)
        step("prepare kits", kits)
        step("summary", conclude)
    return summary
