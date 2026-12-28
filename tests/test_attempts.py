"""Sending an application: packages, attempts, crashes, retries and races."""

import threading
from datetime import timedelta

import pytest
from conftest import start_validated as start_attempt
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from careerpilot.attempts import (
    Failure,
    SubmissionBlocked,
    attempts,
    begin_submission,
    finish_attempt,
    record_step,
    recover_interrupted,
)
from careerpilot.attempts import start_attempt as start_unchecked
from careerpilot.db import ApplicationAttempt, ApplicationPackage, open_database, utcnow
from careerpilot.history import Duplicates, submissions
from careerpilot.packages import PackageAnswer, content_of, describe_document, latest_package
from careerpilot.safety import resume
from careerpilot.workflow import (
    CANDIDATE,
    InvalidTransition,
    move,
    next_states,
    request_authorization,
    shortlist,
)
from careerpilot.workspace import CandidateWorkspace, NotFound, digest

LATER = timedelta(minutes=20)


@pytest.fixture
def approved(ws, authorize, application, prepared):
    decision = request_authorization(ws, prepared(application))
    assert decision.outcome == "authorized", decision.reasons
    return application


def elsewhere(ws):
    """The same candidate opened by another process."""
    session = open_database(ws.settings.database_url)()
    return CandidateWorkspace.open(session, ws.candidate.slug, ws.settings)


def test_successful_submission_is_recorded_everywhere(ws, approved):
    attempt = start_attempt(ws, approved.id, context={"browser": "chromium"})
    record_step(ws, attempt.id, "form_filled", {"page": 2})
    assert begin_submission(ws, attempt.id).status == "pending"
    finish_attempt(ws, attempt.id, confirmation="Ref 42")
    assert (approved.state, approved.confirmation) == ("submitted", "Ref 42")
    assert attempt.outcome == "submitted"
    assert attempt.context.items() >= {"browser": "chromium", "page": 2}.items()
    assert attempt.final_check["outcome"] == "authorized"
    [entry] = submissions(ws)
    assert (entry.origin, entry.status, entry.confirmation) == ("agent", "confirmed", "Ref 42")


# --- The final check ---


def test_turning_automation_off_elsewhere_stops_the_submission(ws, approved):
    attempt = start_attempt(ws, approved.id)
    other = elsewhere(ws)
    profile = other.profile.model_dump(mode="json")
    profile["authorization"]["mode"] = "off"
    other.candidate.profile = profile
    other.session.commit()
    other.session.close()
    with pytest.raises(SubmissionBlocked, match="turned off"):
        begin_submission(ws, attempt.id)
    assert (approved.state, attempt.outcome) == ("exception", "stopped")
    assert submissions(ws) == []


def test_rejecting_a_fact_behind_an_answer_stops_the_submission(
    ws, authorize, application, prepared
):
    fact = next(f for f in ws.facts() if f.kind == "answer")
    answer = PackageAnswer(question="Authorized to work?", answer="Yes", fact_ids=[fact.id])
    request_authorization(ws, prepared(application, answers=[answer]))
    attempt = start_attempt(ws, application.id)
    ws.set_fact_status(fact.id, "rejected")
    with pytest.raises(SubmissionBlocked, match="not supported by confirmed facts"):
        begin_submission(ws, attempt.id)


def test_changed_document_stops_the_submission(ws, authorize, application, prepared):
    document = ws.add_document("resume", "resume.docx", b"approved")
    request_authorization(ws, prepared(application, documents=[describe_document(document)]))
    attempt = start_attempt(ws, application.id)
    with open(document.stored_path, "wb") as file:
        file.write(b"something else")
    with pytest.raises(SubmissionBlocked, match="resume.docx has changed"):
        begin_submission(ws, attempt.id)


def test_withdrawing_while_the_form_is_being_filled_stops_the_submission(ws, approved):
    attempt = start_attempt(ws, approved.id)
    move(ws, approved.id, "withdrawn", CANDIDATE)
    with pytest.raises(SubmissionBlocked, match="withdrawn"):
        begin_submission(ws, attempt.id)
    assert (approved.state, attempt.outcome) == ("withdrawn", "stopped")


def test_daily_limit_does_not_count_the_application_itself(ws, authorize, approved):
    authorize(maximum_per_day=1)
    begin_submission(ws, start_attempt(ws, approved.id).id)
    assert approved.state == "submitting"


def test_daily_limit_counts_earlier_submissions(ws, authorize, approved, prepared, make_job):
    authorize(maximum_per_day=1)
    attempt = start_attempt(ws, approved.id)
    begin_submission(ws, attempt.id)
    finish_attempt(ws, attempt.id, confirmation="ok")
    job, _ = ws.save_job(
        make_job(
            source_job_id="2", url="https://boards.greenhouse.io/other/jobs/2", company="Other"
        )
    )
    decision = request_authorization(ws, prepared(shortlist(ws, job.id)))
    assert decision.reasons == ["The daily limit of 1 has been reached"]


# --- Where the form came from ---


def test_published_questions_never_allow_submitting(ws, authorize, application, prepared):
    decision = request_authorization(ws, prepared(application, inspected=False))
    assert decision.outcome == "exception"
    assert [p.category for p in decision.problems] == ["form"]


def test_an_approval_from_before_provenance_was_recorded_does_not_count(ws, approved):
    package = latest_package(ws, approved.id)
    old = {k: v for k, v in package.content.items() if k != "provenance"}
    ws.session.execute(
        update(ApplicationPackage).values(content=old, content_hash=digest(old)),
        execution_options={"synchronize_session": False},
    )
    ws.session.expire_all()
    assert content_of(package).provenance == "published"
    with pytest.raises(SubmissionBlocked, match="has not been inspected") as blocked:
        start_attempt(ws, approved.id)
    assert "altered" not in str(blocked.value)  # Still intact, only not good enough.


def test_the_live_form_must_be_checked_in_the_same_attempt(ws, approved):
    first = start_attempt(ws, approved.id)  # Checked, then the browser crashed.
    finish_attempt(ws, first.id, failure=Failure.BROWSER_CRASH)
    second = start_unchecked(ws, approved.id, now=utcnow() + LATER)
    with pytest.raises(SubmissionBlocked, match="not checked .* in this attempt"):
        begin_submission(ws, second.id)
    assert (approved.state, submissions(ws)) == ("exception", [])


def test_an_old_check_of_the_live_form_does_not_count(ws, approved, monkeypatch):
    attempt = start_attempt(ws, approved.id)
    monkeypatch.setattr("careerpilot.attempts.VALIDATION_LIFETIME", timedelta(0))
    with pytest.raises(SubmissionBlocked, match="too old"):
        begin_submission(ws, attempt.id)


# --- Packages ---


@pytest.mark.parametrize(
    "change",
    [
        {"content": {"answers": []}},
        {"content_hash": "x"},
        {"decision": {"outcome": "authorized", "reasons": ["rewritten"]}},
        {"authorized_at": None},
    ],
)
def test_packages_are_frozen(ws, approved, change):
    package = latest_package(ws, approved.id)
    assert package.rules["authorization"]["mode"] == "auto"
    ws.session.commit()
    ws.session.expire_all()  # The guard must work even when the old value is not loaded.
    for name, value in change.items():
        setattr(package, name, value)
    with pytest.raises(RuntimeError, match="cannot be changed"):
        ws.session.flush()


def test_changed_content_needs_a_new_authorization(ws, approved, prepared):
    prepared(approved, answers=[PackageAnswer(question="Q", answer="A", fact_ids=[])])
    assert approved.state == "shortlisted"
    with pytest.raises(InvalidTransition):
        start_attempt(ws, approved.id)
    decision = request_authorization(ws, approved.id)
    assert any("not supported" in r for r in decision.reasons)


def test_each_approval_keeps_its_own_version(ws, authorize, approved):
    authorize(mode="off")
    with pytest.raises(SubmissionBlocked):
        start_attempt(ws, approved.id)
    authorize()
    first = latest_package(ws, approved.id)
    assert request_authorization(ws, approved.id).outcome == "authorized"
    second = latest_package(ws, approved.id)
    assert (first.version, second.version) == (1, 2)
    assert content_of(first) == content_of(second)


# --- Failures, crashes and retries ---


@pytest.mark.parametrize("failure", [Failure.TIMEOUT, Failure.BROWSER_CRASH])
def test_temporary_failures_are_retried_with_limits(ws, approved, failure):
    now = None
    for number in (1, 2, 3):
        attempt = start_attempt(ws, approved.id, now=now)
        assert attempt.number == number
        finish_attempt(ws, attempt.id, failure=failure)
        assert approved.state == "failed"
        if number < 3:
            with pytest.raises(InvalidTransition, match="too soon"):
                start_attempt(ws, approved.id, now=attempt.finished_at + timedelta(minutes=14))
        now = attempt.finished_at + timedelta(minutes=15)
    with pytest.raises(InvalidTransition, match="All 3 attempts"):
        start_attempt(ws, approved.id, now=now)


@pytest.mark.parametrize(
    ("failure", "state"),
    [
        (Failure.UNSUPPORTED_FORM, "failed"),
        (Failure.UPLOAD_REJECTED, "failed"),
        (Failure.LOGIN_REQUIRED, "exception"),
        (Failure.NEW_QUESTION, "exception"),
    ],
)
def test_other_failures_are_not_retried(ws, approved, failure, state):
    finish_attempt(ws, start_attempt(ws, approved.id).id, failure=failure)
    assert approved.state == state
    with pytest.raises(InvalidTransition):
        start_attempt(ws, approved.id, now=utcnow() + LATER)


def test_crash_before_submitting_is_safe_to_retry(ws, approved):
    start_attempt(ws, approved.id)
    assert recover_interrupted(ws) == 0  # Still alive.
    assert recover_interrupted(ws, now=utcnow() + LATER) == 1
    assert approved.state == "failed"
    assert submissions(ws) == []
    assert start_attempt(ws, approved.id, now=utcnow() + LATER).number == 2


def test_crash_after_submitting_is_unknown_and_never_retried(ws, approved, prepared):
    attempt = start_attempt(ws, approved.id)
    begin_submission(ws, attempt.id)
    recover_interrupted(ws, now=utcnow() + LATER)
    assert (approved.state, attempt.outcome) == ("submission_unknown", "unknown")
    for action in (
        lambda: start_attempt(ws, approved.id, now=utcnow() + LATER),
        lambda: request_authorization(ws, approved.id),
        lambda: prepared(approved),
    ):
        with pytest.raises(InvalidTransition):
            action()
    assert next_states(approved, "agent") == []


@pytest.mark.parametrize("failure", [None, Failure.TIMEOUT, Failure.SITE_UNAVAILABLE])
def test_any_unclear_result_after_submitting_is_unknown(ws, approved, failure):
    attempt = start_attempt(ws, approved.id)
    begin_submission(ws, attempt.id)
    finish_attempt(ws, attempt.id, failure=failure)
    assert approved.state == "submission_unknown"
    assert submissions(ws)[0].status == "pending"


def test_candidate_resolves_an_unknown_submission(ws, approved):
    attempt = start_attempt(ws, approved.id)
    begin_submission(ws, attempt.id)
    finish_attempt(ws, attempt.id)
    move(ws, approved.id, "exception", CANDIDATE, "Employer has no record of it")
    assert submissions(ws) == []
    assert submissions(ws, include_void=True)[0].status == "void"
    # Settling it does not lift the pause that the uncertain outcome caused.
    assert request_authorization(ws, approved.id).only_stopped
    resume(ws)
    assert request_authorization(ws, approved.id).outcome == "authorized"
    begin_submission(ws, start_attempt(ws, approved.id).id)


def test_explicit_rejection_by_the_site_is_not_a_submission(ws, approved):
    attempt = start_attempt(ws, approved.id)
    begin_submission(ws, attempt.id)
    finish_attempt(ws, attempt.id, failure=Failure.REJECTED_BY_SITE)
    assert approved.state == "failed"
    assert submissions(ws) == []
    with pytest.raises(InvalidTransition, match="needs your attention"):
        start_attempt(ws, approved.id, now=utcnow() + LATER)


# --- Races ---


def test_a_recovered_attempt_cannot_come_back_and_submit(ws, approved):
    slow = start_attempt(ws, approved.id)
    recover_interrupted(ws, now=utcnow() + LATER)
    start_attempt(ws, approved.id, now=utcnow() + LATER)
    with pytest.raises(SubmissionBlocked, match="no longer running"):
        begin_submission(ws, slow.id)
    assert submissions(ws) == []


def test_only_one_attempt_can_run(ws, approved):
    first = start_attempt(ws, approved.id)
    with pytest.raises(InvalidTransition):
        start_attempt(ws, approved.id)
    ws.session.add(
        ApplicationAttempt(
            candidate_id=ws.candidate.id,
            application_id=approved.id,
            package_id=first.package_id,
            number=2,
        )
    )
    with pytest.raises(IntegrityError):
        ws.session.flush()


def test_simultaneous_submissions_send_only_once(ws, approved):
    attempt_id = start_attempt(ws, approved.id).id
    barrier, results = threading.Barrier(4), []

    def submit():
        mine = elsewhere(ws)
        try:
            barrier.wait(timeout=20)
            begin_submission(mine, attempt_id)
            results.append("sent")
        except Exception as error:
            results.append(type(error).__name__)
        finally:
            mine.session.close()

    threads = [threading.Thread(target=submit) for _ in range(4)]
    [t.start() for t in threads]
    [t.join(timeout=60) for t in threads]
    assert len(results) == 4
    assert results.count("sent") == 1
    ws.session.expire_all()
    assert len(submissions(ws)) == 1


def test_database_blocks_a_twin_even_if_the_lookup_misses_it(
    ws, approved, prepared, make_job, monkeypatch
):
    """Two postings of one requisition, both already being filled in."""
    twin, _ = ws.save_job(
        make_job(source="greenhouse:acme-eu", url="https://careers.acme.com/x?gh_jid=1")
    )
    monkeypatch.setattr("careerpilot.workflow.find_duplicates", lambda *_: Duplicates())
    second = shortlist(ws, twin.id)
    assert request_authorization(ws, prepared(second)).outcome == "authorized"
    one, two = start_attempt(ws, approved.id), start_attempt(ws, second.id)
    begin_submission(ws, one.id)
    with pytest.raises(SubmissionBlocked, match="Already applied"):
        begin_submission(ws, two.id)
    assert (approved.state, second.state) == ("submitting", "exception")
    assert len(submissions(ws)) == 1


def test_attempts_belong_to_one_candidate(ws, approved, session, example, settings):
    attempt = start_attempt(ws, approved.id)
    data = example.model_copy(update={"slug": "sam-example", "name": "Sam"})
    other = CandidateWorkspace.import_profile(session, data, settings)
    with pytest.raises(NotFound):
        begin_submission(other, attempt.id)
    assert attempts(other, approved.id) == []
    begin_submission(ws, attempt.id)
    ws.delete_candidate(confirm="alex-example")
    assert submissions(other) == []
