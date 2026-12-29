"""Stopping and pausing: nothing is sent afterwards, whoever pressed it and whatever was running."""

from datetime import timedelta

import pytest
from conftest import start_validated

from careerpilot import attempts as attempts_module
from careerpilot.attempts import (
    Failure,
    SubmissionBlocked,
    attempts,
    begin_submission,
    finish_attempt,
    recover_interrupted,
)
from careerpilot.automation.demo import demo_profile, give_resume
from careerpilot.automation.runner import run
from careerpilot.automation.testsite import LocalSite, import_test_job
from careerpilot.cli import main
from careerpilot.db import open_database, utcnow
from careerpilot.history import submissions
from careerpilot.readiness import CATEGORY_NAMES, measure
from careerpilot.safety import (
    emergency_stop,
    lift_emergency_stop,
    pause,
    pause_reason,
    resume,
    stop_everything,
    stop_file,
    stop_problem,
)
from careerpilot.services import evaluate_jobs
from careerpilot.workflow import CANDIDATE, move, request_authorization, shortlist
from careerpilot.workspace import CandidateWorkspace


@pytest.fixture
def ready(ws, authorize, make_job, prepared):
    """Create an authorized application for another position each time."""

    def build(number):
        job, _ = ws.save_job(
            make_job(
                source_job_id=str(number),
                url=f"https://boards.greenhouse.io/acme/jobs/{number}",
                title=f"Director {number} of Analytics",
            )
        )
        evaluate_jobs(ws, [job])
        application = shortlist(ws, job.id)
        assert request_authorization(ws, prepared(application)).outcome == "authorized"
        return application

    return build


def fail(ws, application, failure=Failure.UNSUPPORTED_FORM):
    finish_attempt(ws, start_validated(ws, application.id).id, failure=failure)


def succeed(ws, application):
    attempt = start_validated(ws, application.id)
    begin_submission(ws, attempt.id)
    finish_attempt(ws, attempt.id, confirmation="ok")


# --- Emergency stop ---


def test_the_emergency_stop_blocks_the_last_step(ws, ready, settings):
    application = ready(1)
    attempt = start_validated(ws, application.id)
    stop_everything(settings)
    with pytest.raises(SubmissionBlocked, match="emergency stop"):
        begin_submission(ws, attempt.id)
    assert submissions(ws) == []
    # Nothing is wrong with the application, so it continues after the stop is lifted.
    assert application.state == "authorized"
    assert lift_emergency_stop(settings) and not lift_emergency_stop(settings)
    begin_submission(ws, start_validated(ws, application.id).id)


def test_the_emergency_stop_applies_to_everyone(ws, session, example, settings):
    data = example.model_copy(update={"slug": "sam-example", "name": "Sam"})
    other = CandidateWorkspace.import_profile(session, data, settings)
    stop_file(settings).touch()  # Made by hand.
    assert stop_problem(ws) and stop_problem(other)
    lift_emergency_stop(settings)
    pause(ws, "Holiday")
    assert stop_problem(ws) and stop_problem(other) is None


def test_a_stop_that_cannot_be_checked_counts_as_a_stop(settings, monkeypatch):
    def broken(_):
        raise PermissionError

    monkeypatch.setattr("careerpilot.safety.os.stat", broken)
    assert emergency_stop(settings)


def test_a_stop_does_not_hide_other_problems(ws, ready, settings, authorize):
    application = ready(1)
    attempt = start_validated(ws, application.id)
    stop_everything(settings)
    authorize(mode="off")
    with pytest.raises(SubmissionBlocked):
        begin_submission(ws, attempt.id)
    assert application.state == "exception"


# --- Automatic pause ---


def test_one_uncertain_outcome_pauses(ws, ready):
    first, second = ready(1), ready(2)
    attempt = start_validated(ws, first.id)
    begin_submission(ws, attempt.id)
    finish_attempt(ws, attempt.id, failure=Failure.TIMEOUT)
    assert "uncertain" in pause_reason(ws)
    with pytest.raises(SubmissionBlocked, match="paused"):
        start_validated(ws, second.id)
    assert second.state == "authorized"
    resume(ws)
    begin_submission(ws, start_validated(ws, second.id).id)
    # Resuming does not free the uncertain one.
    assert first.state == "submission_unknown"


def test_a_crash_while_sending_pauses_too(ws, ready):
    begin_submission(ws, start_validated(ws, ready(1).id).id)
    recover_interrupted(ws, now=utcnow() + timedelta(minutes=20))
    assert "uncertain" in pause_reason(ws)


def test_three_failures_in_a_row_pause(ws, ready):
    for number in (1, 2):
        fail(ws, ready(number))
        assert pause_reason(ws) is None
    third, fourth = ready(3), ready(4)
    fail(ws, third)
    assert "3 applications in a row" in pause_reason(ws)
    with pytest.raises(SubmissionBlocked):
        start_validated(ws, fourth.id)


def test_a_success_or_resuming_starts_counting_again(ws, ready):
    fail(ws, ready(1))
    fail(ws, ready(2))
    succeed(ws, ready(3))
    fail(ws, ready(4))
    fail(ws, ready(5))
    assert pause_reason(ws) is None
    fail(ws, ready(6))
    assert pause_reason(ws)
    resume(ws)
    fail(ws, ready(7))
    fail(ws, ready(8))
    assert pause_reason(ws) is None


def test_waiting_for_a_person_is_not_a_failure(ws, ready):
    for number in range(1, 5):
        fail(ws, ready(number), Failure.CAPTCHA)
    assert pause_reason(ws) is None


def test_the_candidates_own_uncertain_submission_does_not_pause(ws, ready):
    """It blocks that position, but says nothing about the agent."""
    application = ready(1)
    move(ws, application.id, "handed_over", CANDIDATE)
    move(ws, application.id, "submission_unknown", CANDIDATE)
    assert pause_reason(ws) is None


def test_failures_of_one_candidate_do_not_pause_another(ws, ready, session, example, settings):
    data = example.model_copy(update={"slug": "sam-example", "name": "Sam"})
    other = CandidateWorkspace.import_profile(session, data, settings)
    for number in (1, 2, 3):
        fail(ws, ready(number))
    assert pause_reason(ws) and pause_reason(other) is None


def test_readiness_shows_the_pause(ws, ready):
    ready(1)
    before = measure(ws).blockers
    pause(ws, "Holiday")
    assert CATEGORY_NAMES["stopped"] not in before
    assert measure(ws).blockers[CATEGORY_NAMES["stopped"]] == 1


# --- In a real browser ---


@pytest.fixture
def me(session, settings):
    ws = CandidateWorkspace.import_profile(session, demo_profile(), settings, confirm_facts=True)
    give_resume(ws)
    session.commit()
    return ws


@pytest.mark.parametrize("moment", ["opened", "filled", "verified"])
def test_stopping_a_run_at_any_moment_sends_nothing(me, settings, moment, monkeypatch):
    monkeypatch.setattr(attempts_module, "RETRY_DELAY", timedelta(0))
    with LocalSite() as site:
        jobs = [import_test_job(me, site), import_test_job(me, site, number=201)]
        jobs[1].requisition_keys = []  # Another position, so both are attempted.
        jobs[1].title = "Head of Analytics"
        me.session.commit()

        def press_stop(step, _):
            if step == moment:
                stop_everything(settings)

        results = run(me, observe=press_stop)
        assert site.received == []
        assert len(results) == 1  # The next one was not started.
        assert run(me) == []
        [attempt] = attempts(me, results[0].application_id)
        assert attempt.failure == "stopped"
        lift_emergency_stop(settings)
        assert pause_reason(me) is None
        assert {r.state for r in run(me)} == {"submitted"}
        assert len(site.received) == 2


def test_no_page_is_stored_after_a_stop(me, settings):
    profile = me.profile.model_dump(mode="json")
    profile["authorization"]["allow_saving_drafts"] = True
    me.candidate.profile = profile
    me.session.commit()
    with LocalSite() as site:
        import_test_job(me, site, number=401)
        stored = []

        def press_stop(step, _):
            if step == "opened":
                stored.append(len(site.drafts))  # From reading the form before approval.
                other = open_database(settings.database_url)()
                pause(CandidateWorkspace.open(other, "demo-candidate", settings), "Pressed")
                other.commit()
                other.close()

        run(me, observe=press_stop)
        assert (len(site.drafts), site.received) == (stored[0], [])


# --- Command line ---


def test_stop_and_resume_from_the_command_line(ws, settings, monkeypatch, capsys):
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(settings.data_dir.parent))
    monkeypatch.setenv("CAREERPILOT_ENV", "dev")
    monkeypatch.setenv("CAREERPILOT_DATABASE_URL", settings.database_url)
    ws.candidate.profile = ws.profile.model_dump(mode="json") | {"authorization": {"mode": "auto"}}
    ws.session.commit()
    assert main(["stop", "--reason", "Test"]) == 0
    assert main(["run", "alex-example"]) == 1
    assert "emergency stop" in capsys.readouterr().out
    assert main(["resume"]) == 0
    assert main(["pause", "alex-example"]) == 0
    assert main(["run", "alex-example"]) == 1
    assert "paused" in capsys.readouterr().out
    assert main(["resume", "alex-example"]) == 0
    assert "may continue" in capsys.readouterr().out
    assert main(["run", "alex-example"]) == 0
