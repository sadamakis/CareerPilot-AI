"""Readiness: every condition must be shown to hold, and the figures follow the real rules."""

import json
from pathlib import Path

import httpx
import pytest
from conftest import start_validated as start_attempt

from careerpilot.ai import WORK_RIGHTS
from careerpilot.attempts import begin_submission, finish_attempt
from careerpilot.automation.demo import demo_profile, give_resume
from careerpilot.automation.runner import TEST_SITE, prepare, run
from careerpilot.automation.testsite import LocalSite, import_test_job
from careerpilot.db import ReadinessSnapshot
from careerpilot.history import record_external
from careerpilot.policy import FormField, FormReport
from careerpilot.readiness import (
    CATEGORY_NAMES,
    Readiness,
    Status,
    measure,
    open_questions,
    read_published_forms,
    record_snapshot,
    refresh,
    snapshots,
)
from careerpilot.reporting import export_workbook
from careerpilot.schemas import ApplicationAnswer
from careerpilot.services import evaluate_jobs
from careerpilot.sources.http import make_client
from careerpilot.workflow import (
    CANDIDATE,
    move,
    prepare_package,
    request_authorization,
    shortlist,
)
from careerpilot.workspace import CandidateWorkspace

RAW = json.loads((Path(__file__).parent / "fixtures" / "greenhouse_form.json").read_text("utf-8"))


@pytest.fixture
def me(session, settings):
    ws = CandidateWorkspace.import_profile(session, demo_profile(), settings, confirm_facts=True)
    give_resume(ws)
    session.commit()
    return ws


@pytest.fixture
def job(me, make_job):
    job, _ = me.save_job(make_job())
    evaluate_jobs(me, [job])
    return job


def change_rules(ws, **changes):
    profile = ws.profile.model_dump(mode="json")
    profile["authorization"] |= changes
    ws.candidate.profile = profile


def with_form(ws, job, inspected=True, **form):
    application = job.application or shortlist(ws, job.id)
    fields = form.pop("fields", [])
    report = FormReport(fields=[FormField(**f) for f in fields], **form)
    prepare_package(ws, application.id, documents=[], answers=[], form=report, inspected=inspected)
    return refresh(ws)[job.id]


EMAIL = {"name": "e", "label": "Email", "kind": "text", "required": True}
PET = {"name": "p", "label": "Name of your first pet?", "kind": "text", "required": True}


# --- The conditions ---


def test_ready_only_when_everything_holds(me, job):
    first = refresh(me)[job.id]
    assert (first.status, first.ready_to_submit) == (Status.NOT_ASSESSED, False)
    ready = with_form(me, job, fields=[EMAIL])
    assert (ready.status, ready.blockers) == (Status.EXECUTABLE, [])
    assert ready.ready_to_prepare and ready.ready_to_submit
    metrics = measure(me)
    assert (metrics.readiness.count, metrics.readiness.total, metrics.readiness.share) == (
        1,
        1,
        1.0,
    )
    # The figure and the real decision agree.
    assert request_authorization(me, job.application.id).outcome == "authorized"


@pytest.mark.parametrize(
    ("form", "rules", "status", "category"),
    [
        ({"fields": [PET]}, {}, Status.INFORMATION, "information"),
        ({"unsupported_fields": ["Signature"]}, {}, Status.UNSUPPORTED, "unsupported"),
        ({"human_verification": "challenge"}, {}, Status.VERIFICATION, "verification"),
        ({"human_verification": "invisible"}, {}, Status.VERIFICATION, "verification"),
        ({"requires_account": True}, {}, Status.VERIFICATION, "verification"),
        ({"incomplete": True}, {}, Status.INFORMATION, "information"),
        ({}, {"mode": "off"}, Status.INFORMATION, "authorization"),
        ({}, {"mode": "dry_run"}, Status.INFORMATION, "authorization"),
        ({}, {"expires": "2020-01-01"}, Status.INFORMATION, "authorization"),
        ({}, {"allowed_platforms": []}, Status.INFORMATION, "authorization"),
    ],
)
def test_each_unmet_condition_prevents_readiness(me, job, form, rules, status, category):
    change_rules(me, **rules)
    result = with_form(me, job, **form)
    assert not result.ready_to_submit
    assert (result.status, {b.category for b in result.blockers}) == (status, {category})


def test_unreviewed_websites_are_never_ready(me, make_job):
    change_rules(me, allowed_platforms=["greenhouse", "newplatform"])
    for number, platform in enumerate(("greenhouse", "newplatform", None)):
        job, _ = me.save_job(
            make_job(
                platform=platform,
                source_job_id=str(number),
                url=f"https://x.com/j/{number}?a=1",
                title=f"Director {number} of Analytics",
            )
        )
        evaluate_jobs(me, [job])
        result = with_form(me, job)
        assert "permission" in {b.category for b in result.blockers}
        assert not result.ready_to_submit


def test_unclear_requirements_do_not_count_as_satisfied(me, make_job):
    text = make_job().description.replace(
        "- Strong SQL and Python", "- Strong SQL\n- Calm under pressure"
    )
    job, _ = me.save_job(make_job(description=text))
    evaluate_jobs(me, [job])
    change_rules(me, allow_unconfirmed_requirements=True, minimum_confidence=0.5)
    result = with_form(me, job)
    # The candidate accepts the risk, so it may be sent, but it is not "satisfied".
    assert request_authorization(me, job.application.id).outcome == "authorized"
    assert {b.category for b in result.blockers} == {"eligibility"}


def test_published_questions_allow_preparing_but_not_submitting(me, make_job):
    job, _ = me.save_job(make_job(source="greenhouse:fictional", source_job_id="501"))
    evaluate_jobs(me, [job])
    raw = RAW | {"questions": RAW["questions"][:4], "data_compliance": [], "location_questions": []}
    client = make_client(httpx.MockTransport(lambda _: httpx.Response(200, json=raw)))
    assert read_published_forms(me, client, 5) == 1
    assert read_published_forms(me, client, 5) == 0  # Recently read.
    result = refresh(me)[job.id]
    assert (result.ready_to_prepare, result.ready_to_submit) == (True, False)
    assert result.form_source == "published"
    metrics = measure(me)
    assert metrics.answerability.share == 1.0
    assert metrics.form_coverage.share is None  # Not known, so not claimed.


# --- What counts ---


def test_only_eligible_applications_are_counted(me, job, make_job):
    def add(number, **changes):
        url = f"https://boards.greenhouse.io/acme/jobs/{number}"
        other, _ = me.save_job(make_job(source_job_id=str(number), url=url, **changes))
        evaluate_jobs(me, [other])
        return refresh(me)[other.id]

    cpa = make_job().description.replace("Strong SQL", "Must have a CPA; SQL")
    assert add(2, title="Manager One", description=cpa) == "A mandatory requirement is not met"
    assert (
        add(3, title="Director B", location="Paris, France")
        == "Does not fit the candidate's preferences"
    )
    assert add(4, title="Director C", description_complete=False) == "Not evaluated yet"
    metrics = measure(me)
    assert metrics.readiness.total == 1
    assert sum(metrics.excluded.values()) == 3


def test_nothing_to_measure_is_not_zero_percent(me):
    metrics = measure(me)
    assert metrics.readiness.share is None and metrics.submission_success.share is None


def test_answerability_and_intervention(me, job):
    result = with_form(me, job, fields=[EMAIL, PET], unsupported_fields=["Signature"])
    assert (result.answered_questions, result.required_questions) == (1, 3)
    assert (result.fillable_fields, result.required_fields) == (2, 3)
    metrics = measure(me)
    assert metrics.human_intervention.share == 1.0
    assert metrics.blockers == {CATEGORY_NAMES["information"]: 1, CATEGORY_NAMES["unsupported"]: 1}


def test_success_counts_only_submissions_without_a_person(me, job, make_job):
    with_form(me, job)
    request_authorization(me, job.application.id)
    attempt = start_attempt(me, job.application.id)
    begin_submission(me, attempt.id)
    finish_attempt(me, attempt.id)  # No confirmation.
    assert measure(me).submission_success.share == 0.0
    attempt.context = {"person": True}
    assert measure(me).submission_success.total == 0


# --- Keeping it current ---


def test_recalculated_when_something_changes(me, job, monkeypatch):
    assert with_form(me, job, fields=[PET]).status is Status.INFORMATION
    calls = []
    import careerpilot.readiness as module

    original = module.assess
    monkeypatch.setattr(module, "assess", lambda *a: calls.append(1) or original(*a))
    refresh(me)
    assert calls == []  # Nothing changed.
    me.confirm_fact(ApplicationAnswer(question=PET["label"], answer="Rex"))
    result = refresh(me)[job.id]
    assert (len(calls), result.answered_questions) == (1, 1)
    change_rules(me, mode="off")
    assert "authorization" in {b.category for b in refresh(me)[job.id].blockers}


def test_open_questions_lead_with_the_most_useful(me, make_job):
    for number in (1, 2):
        url = f"https://boards.greenhouse.io/acme/jobs/{number}"
        job, _ = me.save_job(
            make_job(source_job_id=str(number), url=url, title=f"Director Analytics {number}")
        )
        evaluate_jobs(me, [job])
        rare = {"name": "r", "label": "Something rare?", "kind": "text", "required": True}
        with_form(me, job, fields=[PET, rare] if number == 1 else [PET])
    found = open_questions(me, refresh(me))
    assert [(q.label, q.count) for q in found] == [(PET["label"], 2), ("Something rare?", 1)]


def test_history_shows_progress_and_skips_repeats(me, job):
    assert record_snapshot(me, measure(me), "Before")
    assert not record_snapshot(me, measure(me))
    with_form(me, job)
    assert record_snapshot(me, measure(me), "After")
    before, after = snapshots(me)
    assert (before.label, before.metrics["readiness"]["count"]) == ("Before", 0)
    assert (after.label, after.metrics["readiness"]["count"]) == ("After", 1)
    assert export_workbook(me)


def test_measured_separately_for_each_candidate(me, job, session, example, settings):
    other = CandidateWorkspace.import_profile(session, example, settings, confirm_facts=True)
    with_form(me, job)
    record_snapshot(me, measure(me))
    assert measure(other).readiness.total == 0
    assert snapshots(other) == []


# --- Assisted readiness is a separate question ---


@pytest.mark.parametrize(
    ("form", "assisted", "autonomous"),
    [
        ({"fields": [EMAIL]}, True, True),
        ({"fields": [EMAIL], "inspected": False}, True, False),
        ({"human_verification": "invisible"}, True, False),
        ({"unsupported_fields": ["Signature"]}, True, False),
        ({"fields": [PET]}, False, False),
        ({"incomplete": True}, False, False),
    ],
)
def test_assisted_and_autonomous_readiness_differ(me, job, form, assisted, autonomous):
    result = with_form(me, job, **form)
    assert (result.assisted_ready, result.ready_to_submit) == (assisted, autonomous)


def test_assisted_readiness_does_not_need_permission_for_software(me, make_job):
    job, _ = me.save_job(make_job(platform="greenhouse"))
    evaluate_jobs(me, [job])
    result = with_form(me, job, fields=[EMAIL])
    assert (result.assisted_ready, result.routes) == (True, [])
    metrics = measure(me)
    assert (metrics.assisted_readiness.share, metrics.readiness.share) == (1.0, 0.0)
    assert (metrics.blocked_by_platform.count, metrics.authorized_routes.count) == (1, 0)
    record_external(me, url=job.url)
    assert refresh(me)[job.id] == "Already applied or closed"


def test_three_kinds_of_obstacles_are_counted_separately(me, job):
    with_form(
        me, job, fields=[PET], unsupported_fields=["Signature"], human_verification="invisible"
    )
    metrics = measure(me)
    counts = [
        getattr(metrics, f"blocked_by_{x}").count for x in ("information", "technology", "platform")
    ]
    assert counts == [1, 1, 1]
    assert metrics.authorized_routes.share == 1.0


def test_the_test_website_never_counts_as_a_real_submission(me, job):
    with_form(me, job)
    request_authorization(me, job.application.id)
    attempt = start_attempt(me, job.application.id, context={"platform": "testsite"})
    begin_submission(me, attempt.id)
    finish_attempt(me, attempt.id, confirmation="ok")
    metrics = measure(me)
    assert (metrics.submission_success.count, metrics.autonomous_submissions.total) == (1, 0)


def test_handed_over_applications_are_not_counted(me, job):
    with_form(me, job)
    move(me, job.application.id, "handed_over", CANDIDATE)
    assert measure(me).excluded == {"Handed over to the candidate": 1}


def test_older_measurements_can_still_be_shown(me):
    old = {
        k: v for k, v in measure(me).model_dump(mode="json").items() if k != "assisted_readiness"
    }
    me.session.add(ReadinessSnapshot(candidate_id=me.candidate.id, label="Phase D", metrics=old))
    me.session.flush()
    assert export_workbook(me)


# --- With the real browser ---


def test_figures_follow_a_real_application(me):
    with LocalSite() as site:
        job = import_test_job(me, site, number=201)
        prepare(me, shortlist(me, job.id).id, TEST_SITE)
        result = refresh(me)[job.id]
        assert isinstance(result, Readiness) and result.ready_to_submit, result.blockers
        assert measure(me).form_coverage.share == 1.0
        assert run(me)[0].state == "submitted"
    metrics = measure(me)
    assert metrics.submission_success.share == 1.0
    assert metrics.readiness.total == 0
    assert metrics.excluded == {"Already applied or closed": 1}


def test_search_box_without_a_match_stays_open(me):
    with LocalSite(fault="ambiguous_place") as site:
        job = import_test_job(me, site, number=201)
        prepare(me, shortlist(me, job.id).id, TEST_SITE)
    result = refresh(me)[job.id]
    assert not result.ready_to_prepare
    assert "Location" in [q["label"] for q in result.open_questions]


def test_allowed_ai_answers_count_as_answers(me):
    me.confirm_fact(
        ApplicationAnswer(question="Favorite product of ours?", answer="Example Product")
    )

    class Helper:
        name, model = "scripted", "test"

        def complete(self, instructions, data, reply):
            fact = next(f["id"] for f in data["facts"] if "Example Product" in f["fact"])
            return reply.model_validate({"fact_id": fact, "confidence": 1})

    with LocalSite(fault="new_question") as site:
        job = import_test_job(me, site)
        prepare(me, shortlist(me, job.id).id, TEST_SITE, provider=Helper())
        assert refresh(me)[job.id].status is Status.INFORMATION
        change_rules(me, allow_ai_matched_answers=True)
        prepare(me, job.application.id, TEST_SITE, provider=Helper())
        result = refresh(me)[job.id]
        assert result.ready_to_submit, result.blockers
        assert request_authorization(me, job.application.id).outcome == "authorized"


# --- Generic and candidate-specific stay apart ---


def test_generic_code_contains_no_candidate(example):
    """Configuration and evidence live in profiles. Demo data is the only exception."""
    package = Path(__file__).parents[1] / "src" / "careerpilot"
    code = "\n".join(
        p.read_text(encoding="utf-8")
        for pattern in ("*.py", "*.yaml", "*.md", "*.txt")
        for p in package.rglob(pattern)
        if p.name != "demo_candidate.yaml"
    )
    for profile in (example, demo_profile()):
        private = [profile.name, profile.contact.email, profile.contact.phone]
        private += [e.company for e in profile.experience]
        assert [p for p in private if p in code] == []
    assert WORK_RIGHTS  # Topics are generic knowledge; answers to them are not in the code.
