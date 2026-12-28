"""Handing an application over to the candidate, and what they say about it afterwards."""

import socket
from datetime import date, timedelta

import pytest
from sqlalchemy import update

from careerpilot.attempts import start_attempt
from careerpilot.automation.runner import run
from careerpilot.db import Application, open_database, utcnow
from careerpilot.history import employer_limits, record_external, submissions
from careerpilot.services import evaluate_jobs
from careerpilot.workflow import (
    AGENT,
    CANDIDATE,
    InvalidTransition,
    move,
    next_states,
    request_authorization,
    shortlist,
    void_submission,
    waiting_handoffs,
)
from careerpilot.workspace import CandidateWorkspace

YESTERDAY = date.today() - timedelta(days=1)


@pytest.fixture
def handed(ws, authorize, application):
    return move(ws, application.id, "handed_over", CANDIDATE)


@pytest.fixture
def twin(ws, make_job):
    """The same position, found through another link."""
    job, _ = ws.save_job(make_job(source="link", source_job_id="x"))
    evaluate_jobs(ws, [job])
    return shortlist(ws, job.id)


def test_tests_cannot_leave_this_computer():
    with pytest.raises(RuntimeError, match="must not contact"):
        socket.create_connection(("192.0.2.1", 80), timeout=1)
    with pytest.raises(RuntimeError, match="must not contact"):
        socket.getaddrinfo("example.com", 443)
    with pytest.raises(RuntimeError, match="must not contact"):
        socket.gethostbyaddr("127.0.0.2")


# --- While the candidate is dealing with it ---


def test_handing_over_is_not_submitting(ws, handed):
    assert handed.state == "handed_over"
    assert handed.submitted_at is None
    assert submissions(ws) == []


def test_the_agent_stays_away(ws, handed, prepared):
    assert next_states(handed, AGENT) == []
    for action in (
        lambda: request_authorization(ws, handed.id),
        lambda: start_attempt(ws, handed.id),
        lambda: prepared(handed),
    ):
        with pytest.raises(InvalidTransition):
            action()
    assert run(ws) == []
    assert handed.state == "handed_over"


def test_the_agent_cannot_hand_over(ws, application):
    with pytest.raises(InvalidTransition):
        move(ws, application.id, "handed_over", AGENT)


def test_an_application_being_sent_cannot_be_handed_over(ws, authorize, application, prepared):
    request_authorization(ws, prepared(application))
    start_attempt(ws, application.id)
    with pytest.raises(InvalidTransition):
        move(ws, application.id, "handed_over", CANDIDATE)
    assert application.state == "applying"


def test_only_one_of_handing_over_and_starting_succeeds(ws, authorize, application, prepared):
    """The candidate's page was loaded before the agent started."""
    request_authorization(ws, prepared(application))
    ws.session.commit()
    with open_database(ws.settings.database_url)() as session:
        other = CandidateWorkspace.open(session, ws.candidate.slug, ws.settings)
        start_attempt(other, application.id)
    assert application.state == "authorized"  # What this session still believes.
    with pytest.raises(InvalidTransition, match="in the meantime"):
        move(ws, application.id, "handed_over", CANDIDATE)
    assert application.state == "applying"


def test_another_posting_of_the_position_is_blocked(ws, handed, twin, prepared):
    decision = request_authorization(ws, prepared(twin))
    assert any("in progress" in r for r in decision.reasons)
    with pytest.raises(InvalidTransition, match="in progress"):
        move(ws, twin.id, "handed_over", CANDIDATE)
    assert twin.state == "exception"


def test_a_position_already_applied_to_cannot_be_handed_over(ws, application):
    record_external(ws, url="https://boards.greenhouse.io/acme/jobs/1")
    with pytest.raises(InvalidTransition, match="Already applied"):
        move(ws, application.id, "handed_over", CANDIDATE)
    assert application.state == "shortlisted"


def test_it_counts_towards_the_employers_limit(ws, handed, make_job):
    limit = "\nApplication Limit: Candidates may submit no more than 1 application in any 90 days."
    job, _ = ws.save_job(
        make_job(
            source_job_id="2",
            url="https://boards.greenhouse.io/acme/jobs/2",
            title="Head of Risk",
            description=make_job().description + limit,
        )
    )
    assert len(employer_limits(ws, job)) == 1
    move(ws, handed.id, "shortlisted", CANDIDATE)
    assert employer_limits(ws, job) == []


def test_waiting_only_leads_to_a_reminder(ws, handed):
    assert waiting_handoffs(ws) == []
    old = utcnow() - timedelta(days=4)
    ws.session.execute(update(Application).values(updated_at=old))
    assert waiting_handoffs(ws) == [handed]
    run(ws)
    assert handed.state == "handed_over"


# --- What the candidate says afterwards ---


def test_confirming_records_the_real_date(ws, handed, twin, prepared):
    move(ws, handed.id, "submitted", CANDIDATE, "Ref 7", YESTERDAY)
    [entry] = submissions(ws)
    assert (entry.origin, entry.status, entry.confirmation) == ("manual", "confirmed", "Ref 7")
    assert entry.submitted_on == YESTERDAY
    assert handed.submitted_at.astimezone().date() == YESTERDAY
    decision = request_authorization(ws, prepared(twin))
    assert any("Already applied" in r for r in decision.reasons)


def test_releasing_needs_a_new_authorization(ws, authorize, application, prepared):
    request_authorization(ws, prepared(application))
    move(ws, application.id, "handed_over", CANDIDATE)
    move(ws, application.id, "shortlisted", CANDIDATE)
    assert submissions(ws, include_void=True) == []
    with pytest.raises(InvalidTransition):
        start_attempt(ws, application.id)
    assert request_authorization(ws, application.id).outcome == "authorized"


def test_an_uncertain_outcome_blocks_every_way_of_applying_again(ws, handed, twin, prepared):
    move(ws, handed.id, "submission_unknown", CANDIDATE, "The page froze", YESTERDAY)
    [entry] = submissions(ws)
    assert (entry.origin, entry.status, entry.note) == ("manual", "pending", "The page froze")
    assert "handed_over" not in next_states(handed)
    with pytest.raises(InvalidTransition):
        prepared(handed)
    with pytest.raises(InvalidTransition, match="outcome unknown"):
        move(ws, twin.id, "handed_over", CANDIDATE)
    decision = request_authorization(ws, prepared(twin))
    assert any("outcome unknown" in r for r in decision.reasons)


def test_an_uncertain_outcome_turns_out_to_be_sent(ws, handed):
    move(ws, handed.id, "submission_unknown", CANDIDATE)
    move(ws, handed.id, "submitted", CANDIDATE, "Email received")
    [entry] = submissions(ws, include_void=True)
    assert (entry.status, entry.submitted_on) == ("confirmed", date.today())


def test_a_corrected_date_replaces_the_entry_without_rewriting_it(ws, handed, twin):
    move(ws, handed.id, "submission_unknown", CANDIDATE)
    move(ws, handed.id, "submitted", CANDIDATE, None, YESTERDAY)
    new, old = submissions(ws, include_void=True)
    assert (new.status, new.submitted_on) == ("confirmed", YESTERDAY)
    assert (old.status, old.submitted_on) == ("void", date.today())
    with pytest.raises(InvalidTransition, match="Already applied"):
        move(ws, twin.id, "handed_over", CANDIDATE)


def test_an_uncertain_outcome_turns_out_not_to_be_sent(ws, handed):
    move(ws, handed.id, "submission_unknown", CANDIDATE)
    move(ws, handed.id, "exception", CANDIDATE, "The employer has nothing")
    [entry] = submissions(ws, include_void=True)
    assert entry.status == "void" and "The employer has nothing" in entry.note
    move(ws, handed.id, "handed_over", CANDIDATE)


def test_undoing_an_uncertain_entry_from_the_history(ws, handed):
    move(ws, handed.id, "submission_unknown", CANDIDATE)
    void_submission(ws, submissions(ws)[0].id, "Wrong job")
    assert handed.state == "shortlisted"


def test_impossible_dates_are_refused(ws, handed):
    with pytest.raises(ValueError, match="future"):
        move(ws, handed.id, "submitted", CANDIDATE, None, date.today() + timedelta(days=1))
    with pytest.raises(ValueError, match="only belongs"):
        move(ws, handed.id, "shortlisted", CANDIDATE, None, YESTERDAY)
    assert handed.state == "handed_over"
