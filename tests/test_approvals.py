"""Supervised mode: nothing is sent without the candidate's approval of exactly this application."""

from datetime import timedelta

import pytest
from conftest import start_validated
from sqlalchemy import update

from careerpilot import approvals, modes
from careerpilot import sites as sites_module
from careerpilot.approvals import LIFETIME, MISSING
from careerpilot.attempts import (
    Failure,
    SubmissionBlocked,
    attempts,
    begin_submission,
    finish_attempt,
)
from careerpilot.automation.demo import demo_profile, give_resume
from careerpilot.automation.runner import run
from careerpilot.automation.testsite import LocalSite, import_test_job
from careerpilot.cli import main
from careerpilot.db import Application, utcnow
from careerpilot.history import record_external, submissions
from careerpilot.packages import PackageAnswer, describe_document, latest_package
from careerpilot.readiness import measure
from careerpilot.schemas import AuthorizationRules
from careerpilot.workflow import (
    InvalidTransition,
    approve,
    awaiting_approval,
    move,
    request_authorization,
    withdraw_approval,
)
from careerpilot.workspace import CandidateWorkspace, NotFound


@pytest.fixture
def waiting(ws, authorize, application, prepared):
    """Prepared and allowed by every rule, but not approved."""
    authorize(mode="supervised")
    document = ws.add_document("resume", "resume.docx", b"resume")
    fact = next(f for f in ws.facts() if f.kind == "contact")
    answer = PackageAnswer(question="Email", answer="alex@example.com", fact_ids=[fact.id])
    prepared(application, documents=[describe_document(document)], answers=[answer])
    assert request_authorization(ws, application.id).outcome == "needs_approval"
    return application


def approve_latest(ws, application):
    return approve(ws, application.id, latest_package(ws, application.id).version)


def blocked(ws, application):
    """Try to send it. Returns the reasons it was refused."""
    with pytest.raises(SubmissionBlocked) as refused:
        begin_submission(ws, start_validated(ws, application.id).id)
    assert submissions(ws) == []
    return str(refused.value)


def test_operating_modes_have_plain_names():
    assert AuthorizationRules().mode == "off"
    assert AuthorizationRules(mode="assisted").mode == "off"
    assert AuthorizationRules(mode="supervised").mode == "supervised"
    assert AuthorizationRules(mode="autonomous").mode == "auto"


# --- Giving approval ---


def test_nothing_is_sent_before_approval(ws, waiting):
    assert (waiting.state, awaiting_approval(ws)) == ("shortlisted", [waiting])
    with pytest.raises(InvalidTransition):
        start_validated(ws, waiting.id)
    assert request_authorization(ws, waiting.id).reasons == [MISSING]


def test_an_approved_application_is_sent_once(ws, waiting):
    assert approve_latest(ws, waiting).outcome == "authorized"
    assert awaiting_approval(ws) == []
    attempt = start_validated(ws, waiting.id)
    begin_submission(ws, attempt.id)
    finish_attempt(ws, attempt.id, confirmation="ok")
    assert (waiting.state, len(submissions(ws))) == ("submitted", 1)


def test_only_the_version_that_was_read_can_be_approved(ws, waiting, prepared):
    read = latest_package(ws, waiting.id).version
    prepared(waiting)  # Prepared again with other contents in the meantime.
    request_authorization(ws, waiting.id)
    with pytest.raises(ValueError, match="not the current version"):
        approve(ws, waiting.id, read)


def test_approval_cannot_replace_another_rule(ws, waiting, authorize):
    authorize(mode="supervised", allowed_platforms=[])
    with pytest.raises(ValueError, match="cannot be approved.*allowed list"):
        approve_latest(ws, waiting)
    authorize(mode="supervised")
    record_external(ws, url="https://boards.greenhouse.io/acme/jobs/1")
    with pytest.raises(ValueError, match="Already applied"):
        approve_latest(ws, waiting)


def test_a_kit_cannot_be_approved_for_submission(ws, authorize, application, prepared):
    authorize(mode="supervised")
    prepared(application, inspected=False)
    with pytest.raises(ValueError, match="has not been inspected"):
        approve_latest(ws, application)


def test_approval_only_exists_in_supervised_mode(ws, waiting, authorize):
    for mode in ("off", "dry_run", "auto"):
        authorize(mode=mode)
        with pytest.raises(ValueError, match="only used in supervised"):
            approve_latest(ws, waiting)


# --- When it ends ---


def test_it_expires_after_24_hours(ws, waiting, monkeypatch):
    approve_latest(ws, waiting)
    now = utcnow()
    assert LIFETIME == timedelta(hours=24)
    monkeypatch.setattr(approvals, "utcnow", lambda: now + timedelta(hours=23, minutes=59))
    attempt = start_validated(ws, waiting.id)
    # It runs out while the form is being filled in.
    monkeypatch.setattr(approvals, "utcnow", lambda: now + timedelta(hours=24, seconds=1))
    with pytest.raises(SubmissionBlocked, match="expired"):
        begin_submission(ws, attempt.id)
    assert (waiting.state, submissions(ws)) == ("exception", [])
    assert awaiting_approval(ws) == [waiting]
    monkeypatch.undo()
    assert approve_latest(ws, waiting).outcome == "authorized"


def test_a_clock_set_back_does_not_extend_it(ws, waiting, monkeypatch):
    approve_latest(ws, waiting)
    monkeypatch.setattr(approvals, "utcnow", lambda: utcnow() - timedelta(hours=5))
    assert "expired" in blocked(ws, waiting)


@pytest.mark.parametrize(
    "change",
    ["answer", "document", "destination", "employer", "rules", "scoring", "platform rule", "mode"],
)
def test_it_ends_when_something_changes(ws, waiting, authorize, prepared, monkeypatch, change):
    approve_latest(ws, waiting)
    if change == "answer":
        fact = next(f for f in ws.facts() if f.kind == "contact")
        ws.set_fact_status(fact.id, "rejected")
    elif change == "document":
        document = latest_package(ws, waiting.id).content["documents"][0]["document_id"]
        from careerpilot.db import Document

        with open(ws.get(Document, document).stored_path, "wb") as file:
            file.write(b"other")
    elif change == "destination":
        waiting.job.apply_url = "https://boards.greenhouse.io/other/jobs/1"
    elif change == "employer":
        waiting.job.company = "Another Lender"
    elif change == "rules":
        authorize(mode="supervised", maximum_per_day=4)
    elif change == "scoring":
        profile = ws.profile.model_dump(mode="json")
        ws.candidate.profile = profile | {"scoring": {"weights": {"industry": 1}}}
    elif change == "platform rule":
        allowed = {"status": "authorized", "basis": "Reviewed again"}
        rules = {
            "platforms": {"testsite": sites_module.SiteRule(complete=allowed, submit=allowed)},
            "employers": {},
        }
        monkeypatch.setattr(sites_module, "_registry", lambda: rules)
    else:
        monkeypatch.setattr(modes, "current", lambda: modes.Mode.TESTING)
    ws.session.commit()
    assert blocked(ws, waiting)
    assert waiting.state == "exception"


def test_new_contents_need_a_new_approval(ws, waiting, prepared):
    approve_latest(ws, waiting)
    prepared(waiting)
    assert request_authorization(ws, waiting.id).outcome == "needs_approval"


def test_it_can_be_withdrawn_until_the_last_moment(ws, waiting):
    approve_latest(ws, waiting)
    withdraw_approval(ws, waiting.id)
    assert waiting.state == "shortlisted"
    approve_latest(ws, waiting)
    attempt = start_validated(ws, waiting.id)
    withdraw_approval(ws, waiting.id)  # The form is being filled in.
    with pytest.raises(SubmissionBlocked, match="withdrew"):
        begin_submission(ws, attempt.id)
    assert submissions(ws) == []


def test_it_serves_one_submission_only(ws, waiting):
    """The site refuses the form. Trying again is the candidate's decision."""
    approve_latest(ws, waiting)
    attempt = start_validated(ws, waiting.id)
    begin_submission(ws, attempt.id)
    finish_attempt(ws, attempt.id, failure=Failure.REJECTED_BY_SITE)
    move(ws, waiting.id, "shortlisted", "candidate")
    decision = request_authorization(ws, waiting.id)
    assert (decision.outcome, decision.reasons) == (
        "needs_approval",
        ["Your approval has already been used for one submission"],
    )


def test_a_crash_before_sending_does_not_use_it_up(ws, waiting):
    approve_latest(ws, waiting)
    first = start_validated(ws, waiting.id)
    finish_attempt(ws, first.id, failure=Failure.BROWSER_CRASH)
    later = utcnow() + timedelta(minutes=20)
    begin_submission(ws, start_validated(ws, waiting.id, now=later).id)


# --- Separate people ---


def test_an_approval_belongs_to_one_candidate_and_one_application(
    ws, waiting, session, example, settings, make_job
):
    approve_latest(ws, waiting)
    data = example.model_copy(update={"slug": "sam-example", "name": "Sam"})
    other = CandidateWorkspace.import_profile(session, data, settings, confirm_facts=True)
    with pytest.raises(NotFound):
        approve(other, waiting.id, 1)
    with pytest.raises(NotFound):
        withdraw_approval(other, waiting.id)
    assert awaiting_approval(other) == []
    # Even an application that looks the same is not covered.
    ws.session.execute(update(Application).values(decision=None))
    assert (
        approvals.approval_problem(other, waiting, waiting.job, latest_package(ws, waiting.id))
        == MISSING
    )


# --- In a real browser ---


@pytest.fixture
def me(session, settings):
    ws = CandidateWorkspace.import_profile(session, demo_profile(), settings, confirm_facts=True)
    give_resume(ws)
    profile = ws.profile.model_dump(mode="json")
    profile["authorization"]["mode"] = "supervised"
    ws.candidate.profile = profile
    session.commit()
    return ws


def test_the_agent_prepares_waits_and_then_submits(me, settings, monkeypatch, capsys):
    monkeypatch.setenv("CAREERPILOT_ENV", "dev")
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(settings.data_dir.parent))
    monkeypatch.setenv("CAREERPILOT_DATABASE_URL", settings.database_url)
    with LocalSite() as site:
        job = import_test_job(me, site)
        for _ in range(2):  # Repeating the run does not count as approval.
            [result] = run(me)
            assert (result.state, result.detail, site.received) == ("shortlisted", MISSING, [])
        assert latest_package(me, job.application.id).version == 1
        me.session.commit()

        assert main(["approve", "demo-candidate"]) == 0
        assert f"#{job.id}" in capsys.readouterr().out
        assert main(["approve", "demo-candidate", str(job.id)]) == 1
        shown = capsys.readouterr().out
        assert "morgan.demo@example.com" in shown and "--confirm 1" in shown
        assert "I certify that" in shown and job.apply_url in shown
        assert main(["approve", "demo-candidate", str(job.id), "--confirm", "1"]) == 0
        me.session.expire_all()

        [result] = run(me)
        assert (result.state, len(site.received)) == ("submitted", 1)
        assert run(me) == []
        assert len(site.received) == 1
    [attempt] = attempts(me, job.application.id)
    assert (attempt.context["mode"], attempt.context["platform"]) == ("supervised", "testsite")
    metrics = measure(me)
    # Neither autonomous nor real.
    for name in ("submission_success", "autonomous_submissions", "supervised_submissions"):
        assert getattr(metrics, name).total == 0


def test_a_form_that_changes_after_approval_is_not_sent(me):
    with LocalSite() as site:
        job = import_test_job(me, site)
        run(me)
        approve_latest(me, job.application)
        me.session.commit()
        site.fault = "new_question"
        [result] = run(me)
        assert (result.state, site.received) == ("exception", [])
