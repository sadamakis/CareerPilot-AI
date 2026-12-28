import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from careerpilot.db import Application, AuditEvent, Job
from careerpilot.policy import FormReport
from careerpilot.services import evaluate_jobs
from careerpilot.workflow import (
    AGENT,
    InvalidTransition,
    move,
    request_authorization,
    shortlist,
)
from careerpilot.workspace import CandidateWorkspace, NotFound


def test_authorized_when_every_rule_holds(ws, authorize, application, prepared):
    decision = request_authorization(ws, prepared(application))
    assert decision.outcome == "authorized", decision.reasons
    assert application.state == "authorized"


def test_nothing_is_authorized_by_default(ws, application, prepared):
    assert request_authorization(ws, prepared(application)).outcome == "exception"


def test_dry_run_never_authorizes(ws, authorize, application, prepared):
    authorize(mode="dry_run")
    assert request_authorization(ws, prepared(application)).outcome == "dry_run"
    assert application.state == "shortlisted"


@pytest.mark.parametrize(
    ("rules", "form", "reason"),
    [
        ({}, None, "form has not been inspected"),
        ({"expires": "2020-01-01"}, FormReport(), "expired"),
        ({"minimum_score": 100}, FormReport(), "Score"),
        ({"allowed_platforms": []}, FormReport(), "allowed list"),
        ({"maximum_per_day": 0}, FormReport(), "daily limit"),
        ({}, FormReport(unanswered_questions=["Notice period?"]), "unanswered"),
        ({}, FormReport(unsupported_answers=["Managed 500 people"]), "confirmed fact"),
        ({}, FormReport(declarations=["I certify everything"]), "pre-approved"),
        ({}, FormReport(human_verification="invisible"), "checks silently"),
        ({}, FormReport(requires_account=True), "new account"),
    ],
)
def test_any_failed_rule_goes_to_the_exception_queue(
    ws, authorize, application, prepared, rules, form, reason
):
    authorize(**rules)
    decision = request_authorization(ws, prepared(application, form))
    assert application.state == "exception"
    assert any(reason in r for r in decision.reasons)


def test_approved_declaration_must_match_the_exact_wording(ws, authorize, application, prepared):
    authorize(approved_declarations=["I certify that my answers are true."])
    form = FormReport(declarations=["I certify that  my answers are TRUE."])
    assert request_authorization(ws, prepared(application, form)).outcome == "authorized"


def test_linkedin_cannot_be_allowed_by_the_candidate(ws, authorize, prepared, make_job):
    authorize(allowed_platforms=["linkedin"])
    job, _ = ws.save_job(make_job(platform="linkedin"))
    decision = request_authorization(ws, prepared(shortlist(ws, job.id)))
    assert decision.outcome == "exception"
    assert any("does not permit" in r for r in decision.reasons)


def test_agent_cannot_skip_authorization(ws, application):
    for target in ("authorized", "applying", "submitting", "submitted"):
        with pytest.raises(InvalidTransition):
            move(ws, application.id, target, AGENT)


# --- Isolation, retention and audit ---


@pytest.fixture
def other(session, example, settings):
    data = example.model_copy(update={"slug": "sam-example", "name": "Sam Example"})
    return CandidateWorkspace.import_profile(session, data, settings)


def test_candidates_cannot_see_each_other(ws, other, application):
    assert other.jobs() == []
    with pytest.raises(NotFound):
        other.get(Job, application.job_id)
    with pytest.raises(NotFound):
        shortlist(other, application.job_id)


def test_database_rejects_cross_candidate_links(ws, other, make_job, session):
    job, _ = ws.save_job(make_job())
    session.add(Application(candidate_id=other.candidate.id, job_id=job.id))
    with pytest.raises(IntegrityError):
        session.flush()


def test_deleting_a_candidate_leaves_others_intact(ws, other, application, session, settings):
    document = ws.add_document("resume", "..\\..\\resume.docx", b"content")
    kept = other.add_document("resume", "resume.docx", b"content")
    folder = ws.documents_dir
    assert document.stored_path.startswith(str(folder))
    evaluate_jobs(ws)
    session.commit()
    with pytest.raises(ValueError, match="confirm"):
        ws.delete_candidate(confirm="yes")
    ws.delete_candidate(confirm="alex-example")
    assert not folder.exists()
    assert other.documents_dir.exists() and kept.id
    assert session.scalars(select(Job)).all() == []
    assert len(other.facts()) > 0


def test_purge_keeps_jobs_with_applications(ws, application, make_job):
    ws.save_job(make_job(source_job_id="2", title="Other"))
    assert ws.purge_stale_jobs(-1) == 1
    assert [j.id for j in ws.jobs()] == [application.job_id]


def test_audit_events_cannot_be_changed(ws, session):
    event = session.scalar(select(AuditEvent).limit(1))
    event.action = "tampered"
    with pytest.raises(RuntimeError):
        session.flush()


def test_reimport_keeps_confirmations_and_flags_changed_facts(ws, example, session, settings):
    changed = example.model_copy(deep=True)
    changed.skills[0].years = 20
    again = CandidateWorkspace.import_profile(session, changed, settings)
    unverified = again.facts("unverified")
    assert [f.content["name"] for f in unverified] == ["Python"]
    assert len(again.facts()) == len(example.facts())


def test_snippet_does_not_overwrite_a_supplied_description(ws, make_job):
    lead = make_job(description="", description_complete=False, company=None)
    job, _ = ws.save_job(lead)
    ws.complete_lead(job.id, description="Full text, hybrid role", company="Acme")
    ws.save_job(lead)
    assert (job.description, job.company) == ("Full text, hybrid role", "Acme")
    assert job.arrangement == "remote"
