"""The daily run: repeatable, interruptible, alone, and never a way around the rules."""

import subprocess
import sys
import threading
import time
from datetime import timedelta

import pytest
from test_simulation import person, verify

from careerpilot import attempts as attempts_module
from careerpilot.automation.market import Market
from careerpilot.cli import main
from careerpilot.daily import AlreadyRunning, daily, only_one
from careerpilot.db import AuditEvent, open_database
from careerpilot.history import submissions
from careerpilot.packages import latest_package
from careerpilot.safety import pause_reason, resume, stop_everything
from careerpilot.workspace import CandidateWorkspace

STEPS = ["recover", "discover", "evaluate", "submit", "prepare kits", "summary"]


@pytest.fixture
def me(session, settings):
    return person(session, settings, "morgan-daily", "Morgan Daily")


@pytest.fixture
def market():
    with Market(positions=1) as market:
        yield market


@pytest.fixture
def at_once(monkeypatch):
    """No waiting before interrupted or failed attempts may be tried again."""
    monkeypatch.setattr(attempts_module, "RETRY_DELAY", timedelta(0))
    monkeypatch.setattr(attempts_module, "INTERRUPTED_AFTER", timedelta(0))


def test_a_day_from_search_to_summary(me, market, make_job):
    me.save_job(make_job(platform="greenhouse"))  # Only the candidate can submit this one.
    seen = []
    summary = daily(me, market.feeds(), on_step=seen.append)
    assert (seen, summary.errors) == (STEPS, {})
    assert sum(r.new for r in summary.sources) == 5
    assert [r.state for r in summary.results] == ["submitted"] * 5
    assert summary.kits == ["Director, Data Analytics at Acme Lending (questions not known)"]
    verify_only_market(market, me)

    again = daily(me, market.feeds())
    assert (again.results, again.kits, sum(r.new for r in again.sources)) == ([], [], 0)
    assert len(market.received) == 5


def verify_only_market(market, ws):
    """`verify` knows the simulated jobs only."""
    for job in ws.jobs():
        if job.platform != "testsite":
            assert job.application.state == "shortlisted"
            assert latest_package(ws, job.application.id).authorized_at is None
    assert len(market.received) == len({r.job for r in market.received})
    assert len(submissions(ws)) == len(market.received)


@pytest.mark.parametrize("step", STEPS)
def test_interrupted_before_any_step_it_can_be_repeated(me, market, at_once, step):
    def interrupt(name):
        if name == step:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        daily(me, market.feeds(), on_step=interrupt)
    me.session.rollback()
    assert daily(me, market.feeds()).errors == {}
    assert verify(market, [me])["submitted"] == 5


@pytest.mark.parametrize("moment", ["filled", "submitting"])
def test_interrupted_in_the_middle_of_an_application(me, market, at_once, moment):
    interrupted = []

    def interrupt(name, _):
        if name == moment and not interrupted:
            interrupted.append(name)
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        daily(me, market.feeds(), observe=interrupt)
    summary = daily(me, market.feeds())
    if moment == "submitting":
        # Uncertain, so everything waits for the candidate, and that one is never repeated.
        assert "uncertain" in summary.stopped and summary.results == []
        resume(me)
        me.session.commit()
        daily(me, market.feeds())
    figures = verify(market, [me])
    assert figures["submitted"] == (5 if moment == "filled" else 4)


CHILD = """
import sys
from careerpilot.automation.market import EMPLOYERS, Feed
from careerpilot.daily import daily
from careerpilot.db import open_database
from careerpilot.settings import Settings
from careerpilot.workspace import CandidateWorkspace
from pathlib import Path
url, folder, database, moment = sys.argv[1:]
settings = Settings("dev", Path(folder), database)
class Site: pass
site = Site(); site.url = url
def report(step, _):
    if step == moment:
        print("NOW", flush=True)
        import time; time.sleep(60)
with open_database(database)() as session:
    ws = CandidateWorkspace.open(session, "morgan-daily", settings)
    daily(ws, [Feed(site, e) for e in EMPLOYERS], observe=report)
"""


@pytest.mark.parametrize("moment", ["filled", "submitting"])
def test_the_program_is_killed(me, market, settings, at_once, moment):
    """Not an exception: the process disappears, as in a power failure."""
    child = subprocess.Popen(
        [sys.executable, "-c", CHILD, market.url, str(settings.data_dir), settings.database_url, moment],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )  # fmt: skip
    try:
        assert child.stdout.readline().strip() == "NOW", child.stderr.read()
        with pytest.raises(AlreadyRunning):
            daily(me)
    finally:
        child.kill()
        child.wait(timeout=20)
        child.stdout.close()
        child.stderr.close()
    time.sleep(0.5)
    me.session.expire_all()
    summary = daily(me, market.feeds())  # The lock went with the process.
    assert summary.recovered == 1
    if moment == "submitting":
        assert "uncertain" in pause_reason(me)
        resume(me)
        me.session.commit()
        daily(me, market.feeds())
    figures = verify(market, [me])
    assert figures["submission_unknown"] == (moment == "submitting")


def test_two_runs_at_once(me, market, settings):
    outcomes, barrier = [], threading.Barrier(2)

    def work():
        with open_database(settings.database_url)() as session:
            mine = CandidateWorkspace.open(session, "morgan-daily", settings)
            barrier.wait(timeout=30)
            try:
                daily(mine, market.feeds())
                outcomes.append("ran")
            except AlreadyRunning:
                outcomes.append("refused")

    threads = [threading.Thread(target=work) for _ in range(2)]
    [t.start() for t in threads]
    [t.join(timeout=180) for t in threads]
    assert sorted(outcomes) == ["ran", "refused"]
    assert verify(market, [me])["submitted"] == 5


def test_candidates_do_not_block_each_other(session, settings, me, market):
    other = person(session, settings, "riley-daily", "Riley Daily")
    with only_one(settings.data_dir / "locks" / f"daily-{other.candidate.id}"):
        assert daily(me, market.feeds()).errors == {}
        with pytest.raises(AlreadyRunning):
            daily(other)
    daily(other, market.feeds())
    assert verify(market, [me, other])["submitted"] == 10


def test_one_failing_step_does_not_stop_the_day(me, market, monkeypatch):
    def broken(*_):
        raise RuntimeError("secret detail")

    monkeypatch.setattr("careerpilot.daily.evaluate_jobs", broken)
    summary = daily(me, market.feeds())
    assert summary.errors == {"evaluate": "RuntimeError"}
    assert len(summary.results) == 5
    events = me.session.scalars(me.query(AuditEvent)).all()
    assert not any("secret" in str(e.detail) for e in events)


def test_a_stop_still_allows_everything_except_sending(me, market, settings):
    stop_everything(settings)
    summary = daily(me, market.feeds())
    assert sum(r.new for r in summary.sources) == 5
    assert (summary.results, market.received) == ([], [])
    assert any("NOTHING IS SENT" in line for line in summary.lines())


def test_daily_from_the_command_line(me, settings, monkeypatch, capsys):
    monkeypatch.setenv("CAREERPILOT_ENV", "dev")
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(settings.data_dir.parent))
    monkeypatch.setenv("CAREERPILOT_DATABASE_URL", settings.database_url)
    assert main(["daily"]) == 0
    text = capsys.readouterr().out
    assert "Morgan Daily:" in text and "OFFLINE" in text and "New jobs: 0" in text
    assert main(["daily", "nobody"]) == 2
