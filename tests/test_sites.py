"""Platform and employer rules: reviewed evidence, stricter than anything a candidate wants."""

from datetime import date, timedelta
from pathlib import Path

import pytest

import careerpilot.sites as sites
from careerpilot.automation.runner import SITES
from careerpilot.history import employer_limits, record_external, stated_limits
from careerpilot.readiness import refresh
from careerpilot.services import evaluate_jobs
from careerpilot.sites import CAPABILITIES, employers, matrix, platforms, site_rule
from careerpilot.sources.http import is_no_automation_url
from careerpilot.sources.links import PLATFORM_DOMAINS
from careerpilot.workflow import request_authorization, shortlist

TODAY = date(2026, 12, 26)
PERMITTED = {"status": "authorized", "basis": "Test"}


@pytest.fixture
def registry(monkeypatch):
    """Replace the registry for one test."""

    def use(platforms, employers=None):
        data = {"platforms": platforms, "employers": employers or {}}
        rules = {g: {k: sites.SiteRule(**v) for k, v in d.items()} for g, d in data.items()}
        monkeypatch.setattr(sites, "_registry", lambda: rules)

    return use


# --- The registry itself ---


def test_every_claim_has_a_source_and_an_end_date():
    for key, rule in (platforms() | employers()).items():
        claims = {getattr(rule, c).status for c in CAPABILITIES}
        if key != "testsite" and claims & {"authorized", "conditional"}:
            assert rule.sources and rule.reviewed and rule.review_by, key


def test_the_browser_only_knows_websites_that_permit_it():
    for platform in SITES:
        rule = site_rule(platform)
        assert (rule.complete.status, rule.submit.status) == ("authorized", "authorized")


def test_sites_closed_to_reading_are_refused_by_the_http_client():
    closed = {k for k, r in platforms().items() if r.discover.status == "manual_only"}
    assert closed == {"linkedin", "indeed", "glassdoor"}
    for platform in closed:
        assert all(is_no_automation_url(f"https://{d}/x") for d in PLATFORM_DOMAINS[platform])


def test_built_in_sources_may_be_read():
    assert site_rule("greenhouse", today=TODAY).discover.status == "authorized"
    assert site_rule("lever", today=TODAY).discover.status == "authorized"


def test_documented_matrix_matches_the_registry():
    page = Path(__file__).parents[1] / "docs" / "PLATFORMS.md"
    assert matrix(TODAY) in page.read_text(encoding="utf-8")


# --- Which rule applies ---


def test_anything_unlisted_is_unknown():
    for platform in ("something new", None):
        rule = site_rule(platform)
        assert {getattr(rule, c).status for c in CAPABILITIES} == {"unknown"}


@pytest.mark.parametrize(
    ("submit", "api", "expected"),
    [
        ("authorized", "unknown", "authorized"),
        ("unknown", "conditional", "conditional"),
        ("manual_only", "conditional", "conditional"),
        ("manual_only", "unknown", "manual_only"),
        ("unknown", "unknown", "unknown"),
    ],
)
def test_overall_classification(submit, api, expected):
    rule = sites.SiteRule(submit={"status": submit}, api={"status": api})
    assert rule.classification == expected


def test_a_permission_ends_when_its_review_is_out_of_date(registry):
    rule = {"submit": PERMITTED, "complete": {"status": "manual_only"}, "review_by": TODAY}
    registry({"p": rule})
    assert site_rule("p", today=TODAY - timedelta(days=1)).submit.status == "authorized"
    late = site_rule("p", today=TODAY)
    assert late.submit.status == "unknown"
    assert late.complete.status == "manual_only"  # A prohibition does not expire.


def test_an_employer_can_only_make_a_rule_stricter(registry):
    registry(
        {"open": {"submit": PERMITTED}, "closed": {"submit": {"status": "manual_only"}}},
        {
            "strict": {"submit": {"status": "manual_only", "basis": "Ours"}},
            "generous": {"submit": PERMITTED},
        },
    )
    assert site_rule("open", "strict").submit.basis == "Ours"
    assert site_rule("open", "someone else").submit.status == "authorized"
    assert site_rule("closed", "generous").submit.status == "manual_only"
    assert site_rule("unlisted", "generous").submit.status == "unknown"


# --- Effect on authorization ---


@pytest.mark.parametrize("status", ["conditional", "manual_only", "unknown"])
@pytest.mark.parametrize("step", ["complete", "submit"])
def test_candidate_permission_never_overrides_the_platform(
    ws, application, prepared, authorize, registry, step, status
):
    prepared(application)
    allowed = {"complete": PERMITTED, "submit": PERMITTED}
    registry({"testsite": allowed | {step: {"status": status}}})
    decision = request_authorization(ws, application.id)
    assert decision.outcome == "exception"
    assert [p.category for p in decision.problems] == ["permission"]
    registry({"testsite": allowed})
    assert request_authorization(ws, application.id).outcome == "authorized"


def test_employer_rule_applies_on_a_permitted_platform(
    ws, application, prepared, authorize, registry
):
    prepared(application)
    strict = {"status": "manual_only", "basis": "No robots, says Acme."}
    registry(
        {"testsite": {"complete": PERMITTED, "submit": PERMITTED}},
        {"acmelending": {"submit": strict}},
    )
    (problem,) = request_authorization(ws, application.id).problems
    assert problem.category == "permission" and "says Acme" in problem.text


def test_readiness_follows_a_changed_registry(ws, application, prepared, authorize, monkeypatch):
    prepared(application)
    ready = refresh(ws)[application.job_id]
    assert "permission" not in {b.category for b in ready.blockers}
    closed = {"platforms": {"testsite": sites.SiteRule()}, "employers": {}}
    monkeypatch.setattr(sites, "_registry", lambda: closed)
    monkeypatch.setattr("careerpilot.readiness.registry_text", lambda: "changed")
    assert "permission" in {b.category for b in refresh(ws)[application.job_id].blockers}


# --- Limits employers state in their postings ---


@pytest.mark.parametrize(
    ("text", "limits"),
    [
        # Wordings published by three employers, seen on 2026-12-26.
        ("Application Limit: Candidates may submit no more than 3 applications in any 90 days. "
         "Within that time, they may apply to each role only once.", [(3, 90)]),
        ("- Application Limit: Candidates may submit a maximum of 3 applications within a 6-month "
         "period.", [(3, 186)]),
        ("- Candidates may submit up to 5 applications during any rolling 30-day period.\n"
         "- Candidates may not reapply to the same role within 90 days of receiving a rejection.",
         [(5, 30)]),
        ("You may apply to at most two applications per year.", [(2, 366)]),
        # A limit that cannot be read is treated as a strict one.
        ("Application limits: please see our careers page.", [(1, 366)]),
        # Duties of the job, not limits.
        ("You will review up to 50 applications per day.", []),
        ("You will submit up to 20 loan applications per week.", []),
        ("Requirements\n- Strong SQL", []),
        (None, []),
    ],
)  # fmt: skip
def test_stated_limits(text, limits):
    assert stated_limits(text) == limits


LIMIT = "\nApplication Limit: Candidates may submit no more than 2 applications in any 90 days."


@pytest.fixture
def limited(ws, make_job, authorize, prepared):
    """Create a ready application to an employer that accepts two in 90 days."""

    def build(number, **changes):
        text = make_job().description + LIMIT
        url = f"https://boards.greenhouse.io/acme/jobs/{number}"
        values = {"source_job_id": str(number), "url": url, "description": text}
        values["title"] = f"Director {number} of Data Analytics"
        job, _ = ws.save_job(make_job(**values | changes))
        evaluate_jobs(ws, [job])
        application = shortlist(ws, job.id)
        prepared(application)
        return application

    return build


def test_applications_from_anywhere_count_towards_the_limit(ws, limited):
    application = limited(1)
    recent, old = date.today() - timedelta(days=80), date.today() - timedelta(days=95)
    record_external(ws, employer="Acme Lending, Inc.", title="Analyst", submitted_on=recent)
    record_external(ws, employer="Acme Lending", title="Clerk", submitted_on=old)
    record_external(ws, employer="Other Company", title="Clerk", submitted_on=recent)
    assert employer_limits(ws, application.job, application) == []
    record_external(ws, employer="Acme Lending", title="Manager")  # Date unknown.
    (problem,) = request_authorization(ws, application.id).problems
    assert problem.category == "limit" and "at most 2" in problem.text


def test_approved_applications_use_up_the_limit(ws, limited):
    applications = [limited(n) for n in (1, 2, 3)]
    outcomes = [request_authorization(ws, a.id).outcome for a in applications]
    assert outcomes == ["authorized", "authorized", "exception"]
