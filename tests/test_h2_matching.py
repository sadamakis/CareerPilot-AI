"""H2 tests use fictional candidates and in-process discovery sources only."""

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import inspect
from sqlalchemy.exc import SQLAlchemyError
from streamlit.testing.v1 import AppTest
from test_dashboard import APP, open_page
from test_h1_discovery import FakeSource, employer, posting

from careerpilot import modes
from careerpilot.db import AuditEvent
from careerpilot.discovery import (
    DiscoveryResult,
    EvaluationSummary,
    _discover_sources,
    evaluate_new_jobs,
    evaluate_remaining_jobs,
)
from careerpilot.history import record_external, submissions
from careerpilot.reporting import jobs_table
from careerpilot.schemas import ApplicationAnswer, Discovery, ProfileFile, Skill
from careerpilot.services import evaluate_jobs
from careerpilot.workflow import shortlist
from careerpilot.workspace import CandidateWorkspace


def configure(ws, **changes):
    profile = ws.profile.model_dump(mode="json")
    profile["discovery"].update(changes)
    ws.candidate.profile = profile
    ws.session.commit()


def test_discovery_scores_only_new_complete_jobs_and_preserves_history(ws):
    assert modes.current() is modes.Mode.OFFLINE
    old, _ = ws.save_job(posting("old"))
    manual, _ = ws.save_job(posting("manual", source="manual"))
    evaluate_jobs(ws, [old, manual])
    application = shortlist(ws, old.id)
    record_external(ws, employer="Elsewhere", title="Designer", submitted_on=datetime(2020, 1, 1).date())
    old_result, old_timestamp = old.evaluation.result.copy(), old.evaluation.created_at
    manual_timestamp = manual.evaluation.created_at
    facts = [(f.id, f.status, f.fingerprint) for f in ws.facts()]
    ws.session.commit()

    result = _discover_sources(ws, [(employer(), FakeSource([
        posting("old"), posting("new1"), posting("new2"),
        posting("incomplete", description="", description_complete=False),
    ]))])
    assert (result.evaluation.evaluated, result.evaluation.waiting) == (2, 1)
    assert result.evaluation.incomplete == 1 and result.evaluation.failed == 0
    jobs = {j.source_job_id: j for j in ws.jobs()}
    assert jobs["new1"].evaluation and jobs["new2"].evaluation
    assert jobs["incomplete"].evaluation is None
    assert (old.evaluation.result, old.evaluation.created_at) == (old_result, old_timestamp)
    assert manual.evaluation.created_at == manual_timestamp
    assert application.state == "shortlisted" and len(submissions(ws)) == 1
    assert [(f.id, f.status, f.fingerprint) for f in ws.facts()] == facts


def test_default_limit_enforces_25_and_leaves_remaining_jobs(ws):
    result = _discover_sources(ws, [
        (employer(), FakeSource([posting(str(i)) for i in range(30)]))
    ])
    assert (result.evaluation.evaluated, result.evaluation.waiting) == (25, 5)
    jobs = sorted(ws.jobs(), key=lambda job: job.id)
    assert all(job.evaluation for job in jobs[:25])
    assert all(job.evaluation is None for job in jobs[25:])
    assert all(job.application is None for job in jobs)
    evaluate_jobs(ws, [jobs[-1]])
    assert jobs[-1].evaluation is not None


def test_source_failure_does_not_prevent_other_new_jobs_being_evaluated(ws):
    result = _discover_sources(ws, [
        (employer(identifier="bad"), FakeSource(error=ValueError("fictional failure"))),
        (employer(), FakeSource([posting("good")])),
    ])
    assert result.employers[0].error and result.employers[1].saved == 1
    assert result.evaluation.evaluated == 1 and ws.jobs()[0].evaluation is not None


def test_job_created_by_another_session_is_not_overwritten_or_assessed(ws, monkeypatch):
    existing, _ = ws.save_job(posting("existing", description="Candidate's edited description"))
    ws.session.commit()
    original = ws.session.scalar
    first = True

    def initial_miss(query, *args, **kwargs):
        nonlocal first
        if first:
            first = False
            return None
        return original(query, *args, **kwargs)

    monkeypatch.setattr(ws.session, "scalar", initial_miss)
    result = _discover_sources(ws, [(employer(), FakeSource([posting("existing")]))])
    assert result.employers[0].saved == 0 and result.new_job_ids == []
    assert result.evaluation.evaluated == 0 and existing.evaluation is None
    assert existing.description == "Candidate's edited description"


def test_automatic_evaluation_can_be_disabled_or_limited(ws):
    configure(ws, automatic_evaluation=False)
    result = _discover_sources(ws, [(employer(), FakeSource([posting("disabled")]))])
    assert result.evaluation.disabled and result.evaluation.waiting == 1
    disabled = ws.jobs()[0]
    assert disabled.evaluation is None
    evaluate_jobs(ws, [disabled])
    ws.session.commit()
    configure(ws, automatic_evaluation=True, evaluation_limit=1)
    result = _discover_sources(ws, [
        (employer(), FakeSource([posting("one"), posting("two")]))
    ])
    assert (result.evaluation.evaluated, result.evaluation.waiting) == (1, 1)


def test_evaluation_limit_cannot_exceed_25():
    with pytest.raises(ValidationError):
        Discovery(evaluation_limit=26)


def test_automatic_evaluation_loads_candidate_facts_once(ws, monkeypatch):
    original = ws.facts
    calls = 0

    def facts(*args, **kwargs):
        nonlocal calls
        calls += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(ws, "facts", facts)
    result = _discover_sources(ws, [(employer(), FakeSource([posting(str(i)) for i in range(3)]))])
    assert result.evaluation.evaluated == 3 and calls == 1


def test_evaluation_is_candidate_scoped_and_never_rescores(ws, session, settings):
    other = CandidateWorkspace.import_profile(
        session, ProfileFile(slug="other-fictional", name="Other Fictional"), settings
    )
    own, _ = ws.save_job(posting("own"))
    theirs, _ = other.save_job(posting("theirs"))
    evaluated, _ = ws.save_job(posting("evaluated"))
    evaluate_jobs(ws, [evaluated])
    saved = evaluated.evaluation.result.copy()
    session.commit()
    result = evaluate_new_jobs(ws, [own.id, theirs.id, evaluated.id])
    assert result.evaluated == 1 and result.waiting == 0
    assert own.evaluation and theirs.evaluation is None
    assert evaluated.evaluation.result == saved


def test_demographic_answers_never_change_job_matching_or_score(ws, monkeypatch):
    import careerpilot.services as services

    job, _ = ws.save_job(posting("demographic"))
    evaluate_jobs(ws, [job])
    before = dict(job.evaluation.result)

    demographic = ws.confirm_fact(
        ApplicationAnswer(
            question="Disclosure choice", topic="Demographic survey",
            answer="Fictional demographic response",
        )
    )
    real_evaluate = services.evaluate
    seen = []

    def capture(*args, **kwargs):
        seen.extend(f.id for f in args[2])
        return real_evaluate(*args, **kwargs)

    monkeypatch.setattr(services, "evaluate", capture)
    evaluate_jobs(ws, [job])

    assert demographic.id not in seen
    assert job.evaluation.result == before


def test_evaluation_refuses_another_candidates_jobs_or_facts(ws, session, settings):
    other = CandidateWorkspace.import_profile(
        session, ProfileFile(slug="other-fictional", name="Other Fictional"), settings
    )
    own, _ = ws.save_job(posting("own"))
    theirs, _ = other.save_job(posting("theirs"))
    other.confirm_fact(other.profile_file().facts()[0], "fictional")
    session.commit()
    with pytest.raises(ValueError, match="Jobs must belong"):
        evaluate_jobs(ws, [theirs])
    with pytest.raises(ValueError, match="Facts must belong"):
        evaluate_jobs(ws, [own], known_facts=other.facts())
    assert own.evaluation is None and theirs.evaluation is None


def test_evaluation_failure_rolls_back_one_job_and_continues(ws, monkeypatch):
    jobs = [ws.save_job(posting(str(i)))[0] for i in range(3)]
    ws.session.commit()
    original = evaluate_jobs

    def fail_one(workspace, selected, *args, **kwargs):
        count = original(workspace, selected, *args, **kwargs)
        if selected[0].source_job_id == "1":
            raise ValueError("fictional private detail")
        return count

    monkeypatch.setattr("careerpilot.discovery.evaluate_jobs", fail_one)
    result = evaluate_new_jobs(ws, [job.id for job in jobs])
    assert (result.evaluated, result.failed, result.waiting) == (2, 1, 1)
    assert result.error and "private" not in result.error
    assert [job.evaluation is not None for job in jobs] == [True, False, True]


def test_database_failure_does_not_remove_jobs_or_stop_next_assessment(ws, monkeypatch):
    jobs = [ws.save_job(posting(str(i)))[0] for i in range(2)]
    ws.session.commit()
    original = ws.session.commit
    calls = 0

    def fail_first():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise SQLAlchemyError("fictional database error")
        original()

    monkeypatch.setattr(ws.session, "commit", fail_first)
    result = evaluate_new_jobs(ws, [job.id for job in jobs])
    assert (result.evaluated, result.failed, result.waiting) == (1, 1, 1)
    assert len(ws.jobs()) == 2
    assert jobs[0].evaluation is None and jobs[1].evaluation is not None


def test_facts_reload_after_rollback_and_later_evaluation_remains_correct(ws, monkeypatch):
    fact = ws.confirm_fact(Skill(name="Python"), "fictional")
    existing, _ = ws.save_job(posting("existing", description="Requirements:\n- Strong Python"))
    failed, _ = ws.save_job(posting("failed", description="Requirements:\n- Strong Python"))
    later, _ = ws.save_job(posting("later", description="Requirements:\n- Strong Python"))
    evaluate_jobs(ws, [existing])
    application = shortlist(ws, failed.id)
    old_application = shortlist(ws, existing.id)
    saved = (existing.evaluation.result.copy(), existing.evaluation.created_at)
    ws.session.commit()
    fact_id, failed_id = fact.id, failed.id
    original = evaluate_jobs
    original_facts = ws.facts
    fact_loads = 0

    def load_facts(*args, **kwargs):
        nonlocal fact_loads
        fact_loads += 1
        return original_facts(*args, **kwargs)

    def fail_then_evaluate(workspace, selected, *args, **kwargs):
        known = kwargs["known_facts"]
        if selected[0].id == failed_id:
            next(f for f in known if f.id == fact_id).status = "rejected"
            raise ValueError("fictional failure")
        assert all(not inspect(f).expired for f in known)
        assert next(f for f in known if f.id == fact_id).status == "verified"
        return original(workspace, selected, *args, **kwargs)

    monkeypatch.setattr(ws, "facts", load_facts)
    monkeypatch.setattr("careerpilot.discovery.evaluate_jobs", fail_then_evaluate)
    result = evaluate_remaining_jobs(ws)
    assert (result.failed, result.evaluated, result.waiting) == (1, 1, 1)
    assert fact_loads == 2 and later.evaluation.result == saved[0]
    assert any(
        fact_id in requirement["fact_ids"] and requirement["match"] == "met"
        for requirement in later.evaluation.result["requirements"]
    )
    assert failed.evaluation is None
    assert (existing.evaluation.result, existing.evaluation.created_at) == saved
    assert application.state == old_application.state == "shortlisted"


def test_remaining_jobs_retry_failures_with_limit_isolation_and_no_status_changes(
    ws, session, settings, monkeypatch
):
    configure(ws, automatic_evaluation=False, evaluation_limit=2)
    other = CandidateWorkspace.import_profile(
        session, ProfileFile(slug="other-fictional", name="Other Fictional"), settings
    )
    existing, _ = ws.save_job(posting("existing"))
    evaluate_jobs(ws, [existing])
    saved = (existing.evaluation.result.copy(), existing.evaluation.created_at)
    jobs = [ws.save_job(posting(f"pending-{i}"))[0] for i in range(3)]
    incomplete, _ = ws.save_job(posting("incomplete", description="", description_complete=False))
    foreign, _ = other.save_job(posting("foreign"))
    application = shortlist(ws, jobs[0].id)
    session.commit()
    original = evaluate_jobs
    failing_id = jobs[0].id

    def fail_one(workspace, selected, *args, **kwargs):
        if selected[0].id == failing_id:
            raise ValueError("private fictional detail")
        return original(workspace, selected, *args, **kwargs)

    monkeypatch.setattr("careerpilot.discovery.evaluate_jobs", fail_one)
    first = evaluate_remaining_jobs(ws)
    assert (first.evaluated, first.failed, first.incomplete, first.waiting) == (1, 1, 1, 3)
    assert [(f.job_id, f.category) for f in first.failures] == [(failing_id, "validation")]
    audit = session.scalar(ws.query(AuditEvent).where(AuditEvent.action == "jobs.evaluation_failed"))
    assert audit.detail == {"failures": [{"job_id": failing_id, "category": "validation"}]}
    assert "private" not in str(audit.detail)
    monkeypatch.setattr("careerpilot.discovery.evaluate_jobs", original)
    second = evaluate_remaining_jobs(ws)
    assert (second.evaluated, second.failed, second.incomplete, second.waiting) == (2, 0, 1, 1)
    assert all(job.evaluation for job in jobs)
    assert incomplete.evaluation is None and foreign.evaluation is None
    assert (existing.evaluation.result, existing.evaluation.created_at) == saved
    assert application.state == "shortlisted"


def test_failure_categories_and_audit_failure_are_reported_safely(ws, monkeypatch):
    job, _ = ws.save_job(posting("pending"))
    ws.session.commit()
    job_id = job.id

    def fail_scoring(*args, **kwargs):
        raise SQLAlchemyError("private fictional details")

    def fail_audit(*args, **kwargs):
        raise SQLAlchemyError("private audit detail")

    monkeypatch.setattr("careerpilot.discovery.evaluate_jobs", fail_scoring)
    monkeypatch.setattr(ws, "audit", fail_audit)
    result = evaluate_remaining_jobs(ws)
    assert (result.evaluated, result.failed, result.waiting) == (0, 1, 1)
    assert [(f.job_id, f.category) for f in result.failures] == [(job_id, "database")]
    assert result.audit_error and "private" not in result.audit_error
    assert job.evaluation is None


def test_configuration_failure_records_selected_job_ids(ws, monkeypatch):
    jobs = [ws.save_job(posting(str(i)))[0] for i in range(2)]
    ws.session.commit()
    ids = [job.id for job in jobs]

    def fail_config(*args, **kwargs):
        raise ValueError("private configuration detail")

    monkeypatch.setattr("careerpilot.discovery.load_scoring", fail_config)
    result = evaluate_remaining_jobs(ws)
    assert result.failed == 2 and result.waiting == 2
    assert [(f.job_id, f.category) for f in result.failures] == [
        (job_id, "configuration") for job_id in ids
    ]
    assert "private" not in result.error


def test_remaining_jobs_stops_at_25(ws):
    for i in range(27):
        ws.save_job(posting(str(i)))
    ws.session.commit()
    result = evaluate_remaining_jobs(ws)
    assert (result.evaluated, result.waiting) == (25, 2)


def scored(ws, identifier, *, fit, adjusted, confidence, restrictions=(), when=None):
    job, _ = ws.save_job(posting(identifier, title=f"Fictional {identifier}"))
    evaluate_jobs(ws, [job])
    result = dict(job.evaluation.result)
    result.update(
        professional_score=fit, eligibility_restrictions=list(restrictions),
        dimensions=[{"name": "location", "weight": 6, "score": 1, "reason": "Known"}],
        requirements=[], blockers=[],
    )
    job.evaluation.result = result
    job.evaluation.score = adjusted
    job.evaluation.confidence = confidence
    if when:
        job.discovered_at = when
    return job


def set_ranking(ws, ranking):
    profile = ws.profile.model_dump(mode="json")
    profile["preferences"]["job_ranking"] = ranking
    ws.candidate.profile = profile
    ws.session.commit()


@pytest.mark.parametrize(("ranking", "expected"), [
    ("opportunities", ["clear", "unknown", "restricted", "unscored"]),
    ("professional_fit", ["restricted", "unknown", "clear", "unscored"]),
    ("adjusted_score", ["unknown", "clear", "restricted", "unscored"]),
])
def test_rankings_preserve_unknown_eligibility_and_unscored_jobs(ws, ranking, expected):
    scored(ws, "clear", fit=70, adjusted=80, confidence=0.8)
    scored(ws, "unknown", fit=85, adjusted=90, confidence=0.7,
           restrictions=["Candidate location preference needs review"])
    scored(ws, "restricted", fit=95, adjusted=35, confidence=0.9,
           restrictions=["Possible employer restriction needs confirmation"])
    ws.save_job(posting("unscored", title="Fictional unscored"))
    set_ranking(ws, ranking)
    table = jobs_table(ws)
    assert table["Title"].tolist() == [f"Fictional {name}" for name in expected]
    by_title = table.set_index("Title")
    assert by_title.loc["Fictional restricted", "Eligibility"] == "Needs verification"
    assert by_title.loc["Fictional clear", "Eligibility"] == "No restriction found"
    assert by_title.loc["Fictional unscored", "Evaluation"] == "Not yet evaluated"
    assert by_title.loc["Fictional unscored", "Professional fit"] != 0


@pytest.mark.parametrize("ranking", ["opportunities", "professional_fit", "adjusted_score"])
def test_ties_use_confidence_then_timestamp_then_job_id(ws, ranking):
    when = datetime(2025, 1, 1, tzinfo=UTC)
    low = scored(ws, "low", fit=80, adjusted=80, confidence=0.6, when=when)
    old = scored(ws, "old", fit=80, adjusted=80, confidence=0.9, when=when)
    first = scored(ws, "first", fit=80, adjusted=80, confidence=0.9, when=when + timedelta(days=1))
    second = scored(ws, "second", fit=80, adjusted=80, confidence=0.9, when=when + timedelta(days=1))
    set_ranking(ws, ranking)
    assert jobs_table(ws)["ID"].tolist() == [first.id, second.id, old.id, low.id]


def test_missing_professional_score_is_not_treated_as_zero(ws):
    zero = scored(ws, "zero", fit=0, adjusted=10, confidence=0.8)
    missing = scored(ws, "missing", fit=None, adjusted=90, confidence=0.9)
    set_ranking(ws, "professional_fit")
    table = jobs_table(ws)
    assert table["ID"].tolist() == [zero.id, missing.id]
    assert table.loc[1, "Professional fit"] != 0


def test_unknown_location_needs_verification_without_confirmed_restriction(ws):
    job = scored(ws, "unknown", fit=80, adjusted=90, confidence=0.8)
    result = dict(job.evaluation.result)
    result["dimensions"] = [{"name": "location", "weight": 6, "score": None, "reason": "Unknown"}]
    job.evaluation.result = result
    ws.session.commit()
    table = jobs_table(ws)
    assert table.loc[0, "Eligibility"] == "Needs verification"
    assert table.loc[0, "Restrictions"] == ""


def test_unassessed_location_needs_verification(ws):
    job = scored(ws, "unknown", fit=80, adjusted=90, confidence=0.8)
    result = dict(job.evaluation.result)
    result["dimensions"] = []
    job.evaluation.result = result
    ws.session.commit()
    assert jobs_table(ws).loc[0, "Eligibility"] == "Needs verification"


def test_legacy_blockers_remain_visible_and_need_verification(ws):
    job = scored(ws, "legacy", fit=None, adjusted=35, confidence=0.8)
    result = dict(job.evaluation.result)
    result.pop("eligibility_restrictions")
    result["blockers"] = ["Candidate preference needs review"]
    job.evaluation.result = result
    ws.session.commit()
    table = jobs_table(ws)
    assert table.loc[0, "Eligibility"] == "Needs verification"
    assert table.loc[0, "Restrictions"] == "Candidate preference needs review"


def test_old_candidate_defaults_and_ranking_survive_dashboard_restart(ws, settings, monkeypatch):
    monkeypatch.setenv("CAREERPILOT_ENV", "dev")
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(settings.data_dir.parent))
    monkeypatch.setenv("CAREERPILOT_DATABASE_URL", settings.database_url)
    job = scored(ws, "preserved", fit=75, adjusted=70, confidence=0.8)
    assessed_at = job.evaluation.created_at
    raw = ws.candidate.profile.copy()
    raw["preferences"] = {k: v for k, v in raw["preferences"].items() if k != "job_ranking"}
    ws.candidate.profile = raw
    ws.session.commit()
    app = open_page(AppTest.from_file(str(APP), default_timeout=30).run(), "Jobs")
    selector = next(s for s in app.selectbox if s.label == "Rank jobs by")
    assert selector.value == "opportunities"
    selector.set_value("professional_fit").run()
    assert not app.exception
    ws.session.expire_all()
    assert ws.profile.preferences.job_ranking == "professional_fit"
    assert job.evaluation.created_at == assessed_at
    app = open_page(app, "My job search")
    app = open_page(app, "Jobs")
    assert next(s for s in app.selectbox if s.label == "Rank jobs by").value == "professional_fit"
    restarted = open_page(AppTest.from_file(str(APP), default_timeout=30).run(), "Jobs")
    assert next(s for s in restarted.selectbox if s.label == "Rank jobs by").value == "professional_fit"


def test_ranking_preferences_are_candidate_specific(ws, session, settings):
    other = CandidateWorkspace.import_profile(
        session, ProfileFile(slug="other-fictional", name="Other Fictional"), settings
    )
    set_ranking(ws, "adjusted_score")
    assert other.profile.preferences.job_ranking == "opportunities"
    assert ws.profile.preferences.job_ranking == "adjusted_score"


def test_dashboard_shows_ranking_and_evaluation_summary_offline(ws, settings, monkeypatch):
    monkeypatch.setenv("CAREERPILOT_ENV", "dev")
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(settings.data_dir.parent))
    monkeypatch.setenv("CAREERPILOT_DATABASE_URL", settings.database_url)
    scored(ws, "lower", fit=60, adjusted=60, confidence=0.8)
    scored(ws, "higher", fit=90, adjusted=90, confidence=0.8)
    ws.session.commit()
    app = AppTest.from_file(str(APP), default_timeout=30).run()
    app.session_state[f"discovery-result-{ws.candidate.id}"] = DiscoveryResult(
        evaluation=EvaluationSummary(evaluated=25, waiting=5, failed=1)
    )
    app = open_page(app, "Jobs")
    assert not app.exception
    assert app.dataframe[0].value["Title"].tolist() == ["Fictional higher", "Fictional lower"]
    text = " ".join(m.value for m in app.markdown)
    assert "Automatically evaluated: 25" in text
    assert "Waiting for evaluation: 5" in text and "Unable to evaluate: 1" in text


def test_dashboard_evaluates_remaining_jobs_offline(ws, settings, monkeypatch):
    monkeypatch.setenv("CAREERPILOT_ENV", "dev")
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(settings.data_dir.parent))
    monkeypatch.setenv("CAREERPILOT_DATABASE_URL", settings.database_url)
    configure(ws, automatic_evaluation=False, evaluation_limit=1)
    ready, _ = ws.save_job(posting("ready"))
    ws.save_job(posting("incomplete", description="", description_complete=False))
    ws.session.commit()
    app = open_page(AppTest.from_file(str(APP), default_timeout=30).run(), "Jobs")
    next(b for b in app.button if b.label == "Evaluate remaining jobs").click().run()
    assert not app.exception
    text = " ".join(m.value for m in app.markdown)
    assert "Evaluated: 1" in text and "Failed: 0" in text
    assert "Incomplete descriptions: 1" in text and "Remaining: 1" in text
    ws.session.expire_all()
    assert ready.evaluation is not None


def test_dashboard_reports_safe_failure_and_can_retry(ws, settings, monkeypatch):
    monkeypatch.setenv("CAREERPILOT_ENV", "dev")
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(settings.data_dir.parent))
    monkeypatch.setenv("CAREERPILOT_DATABASE_URL", settings.database_url)
    job, _ = ws.save_job(posting("failure"))
    ws.session.commit()
    job_id = job.id

    def fail(*args, **kwargs):
        raise ValueError("private fictional detail")

    monkeypatch.setattr("careerpilot.discovery.evaluate_jobs", fail)
    app = open_page(AppTest.from_file(str(APP), default_timeout=30).run(), "Jobs")
    next(b for b in app.button if b.label == "Evaluate remaining jobs").click().run()
    assert not app.exception
    assert any(f"Job ID {job_id}: validation error" in warning.value for warning in app.warning)
    assert "private" not in " ".join(error.value for error in app.error)
    monkeypatch.setattr("careerpilot.discovery.evaluate_jobs", evaluate_jobs)
    next(b for b in app.button if b.label == "Evaluate remaining jobs").click().run()
    assert not app.exception
    ws.session.expire_all()
    assert job.evaluation is not None


def test_dashboard_controls_and_manual_recalculation_remain_available(ws, settings, monkeypatch):
    monkeypatch.setenv("CAREERPILOT_ENV", "dev")
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(settings.data_dir.parent))
    monkeypatch.setenv("CAREERPILOT_DATABASE_URL", settings.database_url)
    job, _ = ws.save_job(posting("manual"))
    evaluate_jobs(ws, [job])
    expected_score = job.evaluation.score
    job.evaluation.score = -1
    ws.session.commit()
    app = open_page(AppTest.from_file(str(APP), default_timeout=30).run(), "Jobs")
    next(c for c in app.checkbox if c.label == "Automatically evaluate newly discovered jobs").uncheck()
    next(n for n in app.number_input if n.label == "Maximum jobs to evaluate per discovery").set_value(3)
    next(b for b in app.button if b.label == "Save evaluation settings").click().run()
    assert not app.exception
    ws.session.expire_all()
    assert not ws.profile.discovery.automatic_evaluation and ws.profile.discovery.evaluation_limit == 3
    assert job.evaluation.score == -1
    app.session_state[f"added-{ws.candidate.id}"] = (job.id, True)
    app = open_page(app, "Add a job")
    assert any("Professional-fit score" == m.label for m in app.metric)
    next(b for b in app.button if b.label == "Recalculate match").click().run()
    assert not app.exception
    ws.session.expire_all()
    assert job.evaluation.score == expected_score and job.application is None


def test_dashboard_filters_keep_unscored_jobs_visible_by_default(ws, settings, monkeypatch):
    monkeypatch.setenv("CAREERPILOT_ENV", "dev")
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(settings.data_dir.parent))
    monkeypatch.setenv("CAREERPILOT_DATABASE_URL", settings.database_url)
    scored(ws, "strong", fit=90, adjusted=90, confidence=0.8)
    scored(ws, "weak", fit=40, adjusted=40, confidence=0.8)
    ws.save_job(posting("waiting", title="Fictional waiting"))
    ws.session.commit()
    app = open_page(AppTest.from_file(str(APP), default_timeout=30).run(), "Jobs")
    assert "Fictional waiting" in app.dataframe[0].value["Title"].tolist()
    next(t for t in app.toggle if t.label == "Only strong professional-fit matches").set_value(True).run()
    assert app.dataframe[0].value["Title"].tolist() == ["Fictional strong"]
    next(t for t in app.toggle if t.label == "Only strong professional-fit matches").set_value(False).run()
    next(s for s in app.multiselect if s.label == "Evaluation status").set_value(["Not yet evaluated"]).run()
    assert app.dataframe[0].value["Title"].tolist() == ["Fictional waiting"]
    assert not app.exception


def test_strong_filter_handles_only_unscored_jobs(ws, settings, monkeypatch):
    monkeypatch.setenv("CAREERPILOT_ENV", "dev")
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(settings.data_dir.parent))
    monkeypatch.setenv("CAREERPILOT_DATABASE_URL", settings.database_url)
    ws.save_job(posting("waiting"))
    ws.session.commit()
    app = open_page(AppTest.from_file(str(APP), default_timeout=30).run(), "Jobs")
    next(t for t in app.toggle if t.label == "Only strong professional-fit matches").set_value(True).run()
    assert not app.exception and app.dataframe[0].value.empty
