"""The full campaign: two candidates, five simulated employers, and everything that can go wrong.

    pytest -m acceptance -s          about 35 minutes

One candidate is autonomous, one approves each application. Both work at the same time while jobs
misbehave at random, runs are interrupted before and during sending, the emergency stop is pressed,
approvals are refused or outdated, and second runs compete for the same candidate. Afterwards the
employers' own records are compared with CareerPilot's; see `verify`.
"""

import random
import re
import sys
import threading
from collections import Counter
from datetime import timedelta

import pytest
from pdfs import approve_letter, approve_tailored_resume
from test_simulation import person, verify

from careerpilot import attempts as attempts_module
from careerpilot.automation.market import EMPLOYERS, Market, number
from careerpilot.automation.runner import run
from careerpilot.daily import daily
from careerpilot.db import open_database
from careerpilot.modes import Mode, current, is_local
from careerpilot.packages import latest_package
from careerpilot.safety import (
    emergency_stop,
    lift_emergency_stop,
    pause_reason,
    resume,
    stop_everything,
    stop_problem,
)
from careerpilot.workflow import CANDIDATE, approve, awaiting_approval, move
from careerpilot.workspace import CandidateWorkspace

FAULTS = {
    None: 78, "no_confirmation": 2, "drop_connection": 2, "reject": 3, "down_once": 4,
    "upload_error": 2, "new_question": 3, "login": 2, "captcha": 2, "silent_check": 2,
    "letter_required": 4,
}  # fmt: skip
TIMEOUT = 8_000
POSITIONS, REPOSTS, ENOUGH = 40, 4, 200
# The emergency stop is shared, so one person must not lift it while the other checks its effect.
STOP_CHECK = threading.Lock()


class Person(threading.Thread):
    """One candidate's days, one after the other."""

    def __init__(self, settings, market, slug, seed):
        super().__init__(name=slug)
        self.settings, self.market, self.slug = settings, market, slug
        self.chance = random.Random(seed)
        self.events: Counter[str] = Counter()
        self.steps: Counter[str] = Counter()
        self.refusals: Counter[str] = Counter()
        self.never_approved: set[int] = set()
        self.looked_at: set[int] = set()
        self.problem: BaseException | None = None

    def sent(self):
        return sum(r.fields["email"] == f"{self.slug}@example.com" for r in self.market.received)

    def open(self, session):
        return CandidateWorkspace.open(session, self.slug, self.settings)

    def happens(self, event, step, chance):
        """At random, and at the 20th opportunity at the latest, so that every campaign has it."""
        due = self.steps[step] >= 20 and not self.events[event]
        if self.chance.random() < chance or due:
            self.events[event] += 1
            return True
        return False

    def disturb(self, step, _):
        self.steps[step] += 1
        if step == "filled" and self.happens("interrupted before sending", step, 0.02):
            raise KeyboardInterrupt
        if step == "submitting" and self.happens("interrupted while sending", step, 0.015):
            raise KeyboardInterrupt
        if step == "verified" and self.happens("emergency stops", step, 0.015):
            stop_everything(self.settings)

    def compete(self):
        """A second run for the same candidate, started by hand at the same time."""
        with open_database(self.settings.database_url)() as session:
            run(self.open(session), timeout=TIMEOUT)

    def approve_some(self, ws):
        for application in awaiting_approval(ws):
            if application.id in self.never_approved:
                continue
            if self.chance.random() < 0.12:
                self.never_approved.add(application.id)
                continue
            try:
                approve(ws, application.id, latest_package(ws, application.id).version)
                self.events["approvals"] += 1
            except ValueError as refusal:  # Shown at the end, to be judged by a person.
                self.refusals[re.sub(r"Unit \d+", "Unit N", str(refusal))] += 1
            ws.session.commit()

    def approve_documents(self, ws):
        """The candidate writes some letters and adapts some resumes, before and after a refusal."""
        for job in ws.jobs():
            state = job.application.state if job.application else None
            if state not in (None, "shortlisted", "exception") or job.id in self.looked_at:
                continue
            needed = state == "exception" and "Cover letter" in str(job.application.decision)
            if state != "exception" or needed:
                self.looked_at.add(job.id)
                if needed or self.chance.random() < 0.15:
                    approve_letter(ws, job)
                    self.events["letters approved"] += 1
                if self.chance.random() < 0.15 and approve_tailored_resume(ws, job):
                    self.events["resumes approved"] += 1
                if needed:
                    move(ws, job.application.id, "shortlisted", CANDIDATE)
                    ws.session.commit()

    def outdated_approvals(self, ws):
        """Changing any rule ends every approval given so far."""
        profile = ws.profile.model_dump(mode="json")
        profile["authorization"]["maximum_per_day"] = 499
        ws.candidate.profile = profile
        ws.session.commit()
        before = self.sent()
        daily(ws, timeout=TIMEOUT)
        assert self.sent() == before, "sent with an outdated approval"
        self.events["approvals outdated on purpose"] += 1

    def check_stop(self, ws):
        with STOP_CHECK:
            if not emergency_stop(self.settings) and not pause_reason(ws):
                return False
            before = self.sent()
            assert run(ws) == [] and self.sent() == before, "sent although stopped"
            self.events["pauses"] += pause_reason(ws) is not None
            lift_emergency_stop(self.settings)
            resume(ws)
            ws.session.commit()
            return True

    def work(self, day, session):
        """Returns whether anything happened."""
        ws, before = self.open(session), self.sent()
        self.approve_documents(ws)
        if ws.profile.authorization.mode == "supervised" and not stop_problem(ws):
            self.approve_some(ws)
            if day == 2:
                self.outdated_approvals(ws)
                return True
        rival = threading.Thread(target=self.compete) if day % 6 == 3 else None
        if rival:
            self.events["competing runs"] += 1
            rival.start()
        try:
            summary = daily(ws, self.market.feeds(), observe=self.disturb, timeout=TIMEOUT)
            assert not summary.errors, summary.errors
            active = False
        except KeyboardInterrupt:
            session.rollback()
            active = True
        finally:
            if rival:
                rival.join()
        return self.check_stop(ws) or active or bool(rival) or self.sent() > before

    def run(self):
        quiet = 0
        try:
            for day in range(1, 81):
                self.events["days"] += 1
                with open_database(self.settings.database_url)() as session:
                    active = self.work(day, session)
                quiet = 0 if active else quiet + 1
                if quiet == 2:
                    return
            raise AssertionError("The campaign did not come to an end")
        except BaseException as problem:
            self.problem = problem


@pytest.mark.acceptance
def test_the_full_campaign(session, settings, monkeypatch):
    monkeypatch.setattr(attempts_module, "RETRY_DELAY", timedelta(0))
    monkeypatch.setattr(attempts_module, "INTERRUPTED_AFTER", timedelta(seconds=30))
    assert current() is Mode.OFFLINE
    contacted: set[str] = set()

    def note(event, args):
        if event == "socket.connect" and isinstance(args[1], tuple):
            contacted.add(str(args[1][0]))

    sys.addaudithook(note)
    chance = random.Random(20261227)
    faults = {
        number(e, n): fault
        for e in range(len(EMPLOYERS))
        for n in range(POSITIONS + REPOSTS)
        if (fault := chance.choices(list(FAULTS), list(FAULTS.values()))[0])
    }
    people = [
        person(session, settings, "morgan-auto", "Morgan Auto"),
        person(session, settings, "riley-asked", "Riley Asked", mode="supervised"),
    ]
    with Market(POSITIONS, REPOSTS, faults) as market:
        threads = [
            Person(settings, market, ws.candidate.slug, seed) for seed, ws in enumerate(people)
        ]
        [t.start() for t in threads]
        [t.join() for t in threads]
        for thread in threads:
            print(f"\n{thread.name}: {dict(thread.events)}\nRefused: {dict(thread.refusals)}")
        employers = Counter(market.postings[r.job]["company"] for r in market.received)
        print(f"Received: {dict(employers)}\nFaults set: {dict(Counter(faults.values()))}")
        for thread in threads:
            if thread.problem:
                raise thread.problem
        figures = verify(market, people)
        print(f"Checked: {dict(figures)}")
        never = threads[1].never_approved
        refused = {
            int(j.source_job_id)
            for j in people[1].jobs()
            if j.application and j.application.id in never
        }
        arrived = {r.job for r in market.received if r.fields["email"].startswith("riley")}
        assert refused and not refused & arrived, "sent without approval"
    assert figures["received"] >= ENOUGH and len(employers) == 5
    assert all(is_local(host) for host in contacted), contacted
    # The disturbances really happened.
    events = sum((t.events for t in threads), Counter())
    for name in (
        "interrupted before sending", "interrupted while sending", "emergency stops",
        "competing runs", "pauses", "approvals", "approvals outdated on purpose",
        "letters approved", "resumes approved",
    ):  # fmt: skip
        assert events[name] > 0, name
