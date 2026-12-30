"""Fictional broad-discovery tests; all provider responses are in-process."""

from types import SimpleNamespace

import httpx
import pytest
from streamlit.testing.v1 import AppTest
from test_dashboard import APP, open_page
from test_h1_discovery import FakeSource, client, employer, posting

from careerpilot import modes
from careerpilot.broad_discovery import check_preferences
from careerpilot.discovery import (
    BroadSearch,
    DiscoveryResult,
    _broad_sources,
    _discover_sources,
    _run_sources,
    discover_now,
)
from careerpilot.history import record_external, submissions
from careerpilot.matching.config import load_scoring
from careerpilot.schemas import AdzunaSearch, Preferences, ProfileFile, Salary
from careerpilot.services import evaluate_jobs
from careerpilot.sites import site_rule
from careerpilot.sources.feeds import Adzuna
from careerpilot.workflow import shortlist
from careerpilot.workspace import CandidateWorkspace


def configure(ws, **preferences):
    profile = ws.profile.model_dump(mode="json")
    profile["preferences"] = Preferences(**preferences).model_dump(mode="json")
    profile["discovery"]["broad_country"] = "us"
    ws.candidate.profile = profile
    ws.session.commit()


def allow_fictional_sources(monkeypatch):
    monkeypatch.setattr("careerpilot.discovery._permitted", lambda _: True)


def check(ws, job):
    return check_preferences(job, ws.profile, load_scoring(ws.profile.scoring))


@pytest.mark.parametrize(
    ("preferences", "changes"),
    [
        ({"excluded_companies": ["Example Workshop"]}, {}),
        ({"excluded_title_keywords": ["sales"]}, {"title": "Sales Maker"}),
        ({"employment_types": ["permanent"]}, {"employment_type": "contract"}),
        ({"arrangements": ["remote"]}, {"arrangement": "onsite"}),
        (
            {"compensation": {"minimum": 100000, "currency": "USD", "period": "year"}},
            {"salary": Salary(minimum=70000, maximum=80000, currency="USD", period="year")},
        ),
    ],
)
def test_clear_preference_conflicts_are_excluded(ws, preferences, changes):
    configure(ws, **preferences)
    assert check(ws, posting(**changes)).status == "excluded"


@pytest.mark.parametrize(
    ("preferences", "changes", "reason"),
    [
        ({"target_titles": ["Lantern Maker"]}, {"title": "Pottery Designer"}, "Title"),
        ({"minimum_level": "director"}, {"title": "Lantern Maker"}, "Seniority"),
        ({"minimum_level": "director"}, {"title": "Junior Lantern Maker"}, "Seniority"),
        (
            {"arrangements": ["remote"], "remote_regions": ["United States"]},
            {"arrangement": "remote", "location": "Canada"},
            "Remote eligibility",
        ),
        (
            {"remote_regions": ["United States"]},
            {"arrangement": None, "location": None},
            "Remote eligibility",
        ),
        (
            {"locations": ["Example City"], "arrangements": ["hybrid"]},
            {"location": "Other City", "arrangement": "hybrid"},
            "Location",
        ),
        (
            {"compensation": {"minimum": 100000}},
            {"salary": Salary(minimum=70000, currency="USD", period="year")},
            "Compensation",
        ),
        ({"employment_types": ["permanent"]}, {}, "Employment type"),
        ({"requires_people_leadership": True}, {"description_complete": False}, "leadership"),
    ],
)
def test_ambiguous_preferences_preserve_jobs_for_verification(ws, preferences, changes, reason):
    configure(ws, **preferences)
    result = check(ws, posting(**changes))
    assert result.status == "needs_verification"
    assert any(reason.casefold() in item.casefold() for item in result.reasons)


def test_matching_complete_job_is_potential(ws):
    configure(
        ws, target_titles=["Lantern Maker"], arrangements=["remote"],
        locations=["United States"], remote_regions=["United States"],
        employment_types=["permanent"], compensation={"minimum": 100000},
    )
    result = check(ws, posting(
        location="United States", arrangement="remote", employment_type="permanent",
        salary=Salary(minimum=120000, maximum=140000, currency="USD", period="year"),
    ))
    assert result.status == "potential"


@pytest.mark.parametrize(
    ("preferences", "changes"),
    [
        ({"locations": ["Example City"], "arrangements": ["hybrid"]}, {"location": None}),
        ({"locations": ["Example City"], "arrangements": ["hybrid"]}, {"location": "TBD"}),
        ({"minimum_level": "director"}, {"title": "Lantern Maker"}),
        ({"compensation": {"minimum": 100000}}, {"salary": None}),
        (
            {"compensation": {"minimum": 100000}},
            {"salary": Salary(maximum=80000, currency=None, period="year")},
        ),
        (
            {"compensation": {"minimum": 100000}},
            {"salary": Salary(minimum=120000, maximum=80000, currency="USD", period="year")},
        ),
        ({}, {"salary": Salary(minimum=120000, maximum=80000, currency="USD", period="year")}),
        (
            {"compensation": {"minimum": 100000}},
            {"salary": Salary(maximum=-1, currency="USD", period="year")},
        ),
        (
            {"compensation": {"minimum": 100000}},
            {"salary": Salary(minimum=float("nan"), maximum=80000, currency="USD", period="year")},
        ),
        (
            {"compensation": {"minimum": 100000}, "contract_compensation": {"minimum": 50000}},
            {"employment_type": None,
             "salary": Salary(maximum=80000, currency="USD", period="year")},
        ),
        (
            {"compensation": {"minimum": 50000}, "contract_compensation": {"minimum": 100000}},
            {"employment_type": None,
             "salary": Salary(maximum=80000, currency="USD", period="year")},
        ),
        (
            {"compensation": {"minimum": 100000}, "contract_compensation": {}},
            {"employment_type": None,
             "salary": Salary(maximum=80000, currency="USD", period="year")},
        ),
        ({"employment_types": ["permanent"]}, {"employment_type": None}),
    ],
)
def test_missing_or_ambiguous_information_is_saved_for_review(ws, monkeypatch, preferences, changes):
    configure(ws, **preferences)
    allow_fictional_sources(monkeypatch)
    result = _discover_sources(ws, [(BroadSearch("Fictional"), FakeSource([posting(**changes)]))])
    assert result.employers[0].excluded == 0
    assert result.employers[0].needs_verification == 1
    assert result.evaluation.evaluated == 0 and result.evaluation.waiting == 1
    [job] = ws.jobs()
    assert job.source_metadata["careerpilot_preference_check"]["status"] == "needs_verification"


def test_unknown_employment_may_be_excluded_if_both_compensation_floors_conflict(ws):
    configure(ws, compensation={"minimum": 100000}, contract_compensation={"minimum": 90000})
    result = check(ws, posting(
        employment_type=None, salary=Salary(maximum=80000, currency="USD", period="year")
    ))
    assert result.status == "excluded"


def test_unreviewed_provider_is_blocked_before_credentials_or_fetch(ws, monkeypatch):
    configure(ws, target_titles=["Lantern Maker"])
    assert site_rule("adzuna").discover.status != "authorized"

    def forbidden(*args, **kwargs):
        raise AssertionError("Neither credentials nor the provider should be accessed")

    monkeypatch.setattr("careerpilot.discovery.get_secret", forbidden)
    with client(forbidden) as mock_client:
        [report] = _run_sources(ws, _broad_sources(ws, mock_client)).employers
    assert report.error and "not authorized" in report.error
    assert report.retrieved == report.saved == 0


def test_broad_search_uses_candidate_titles_without_employers_and_counts_bad_records(ws, monkeypatch):
    configure(ws, target_titles=["Lantern Maker"])
    allow_fictional_sources(monkeypatch)
    monkeypatch.setattr("careerpilot.discovery.get_secret", lambda *_: "fictional")
    seen = []

    def respond(request):
        seen.append(request)
        return httpx.Response(200, json={"results": [
            {"id": 1, "title": "Lantern Maker", "description": "A snippet",
             "company": {"display_name": "Example Workshop"},
             "redirect_url": "https://jobs.example.test/1"},
            {"id": 2, "title": ""},
            {"title": "Missing ID"},
            {"id": 3, "title": "<script>not a title</script>"},
        ]})

    with client(respond) as mock_client:
        result = _discover_sources(ws, _broad_sources(ws, mock_client))
    [report] = result.employers
    assert seen[0].url.params["what"] == "Lantern Maker"
    assert (report.retrieved, report.invalid, report.saved, report.needs_verification) == (4, 3, 1, 1)
    assert (result.evaluation.evaluated, result.evaluation.waiting, result.evaluation.incomplete) == (
        0, 1, 1
    )
    [job] = ws.jobs()
    assert job.source == "adzuna" and job.url == "https://jobs.example.test/1"
    assert job.source_metadata["careerpilot_preference_check"]["status"] == "needs_verification"


def test_only_new_potential_jobs_are_scored_and_existing_data_is_preserved(ws, monkeypatch):
    configure(ws, target_titles=["Lantern Maker"])
    allow_fictional_sources(monkeypatch)
    old, _ = ws.save_job(posting("old"))
    evaluate_jobs(ws, [old])
    application = shortlist(ws, old.id)
    record_external(ws, employer="Elsewhere", title="Designer")
    ws.session.commit()
    previous = old.evaluation.result.copy(), old.evaluation.created_at
    facts = [(f.id, f.fingerprint) for f in ws.facts()]
    authorization = ws.profile.authorization.model_dump()

    result = _discover_sources(ws, [(BroadSearch("Fictional"), FakeSource([
        posting("old"), posting("new"), posting("uncertain", title="Pottery Designer"),
        posting("excluded", company="Forbidden Workshop"),
    ]))])
    assert result.employers[0].saved == 3 and result.employers[0].skipped == 1
    assert (result.evaluation.evaluated, result.evaluation.waiting) == (2, 1)
    jobs = {job.source_job_id: job for job in ws.jobs()}
    assert jobs["new"].evaluation and jobs["uncertain"].evaluation is None
    assert (old.evaluation.result, old.evaluation.created_at) == previous
    assert application.state == "shortlisted" and len(submissions(ws)) == 1
    assert [(f.id, f.fingerprint) for f in ws.facts()] == facts
    assert ws.profile.authorization.model_dump() == authorization


def test_broad_filtering_and_overlapping_sources_do_not_merge(ws, monkeypatch):
    configure(ws, target_titles=["Lantern Maker"], excluded_companies=["Forbidden Workshop"])
    allow_fictional_sources(monkeypatch)
    first = posting("1", source="adzuna", company="Example Workshop")
    overlap = posting("2", source="greenhouse:example", url=first.url)
    result = _discover_sources(ws, [
        (BroadSearch("Fictional broad"), FakeSource([
            first, posting("3", source="adzuna", company="Forbidden Workshop")
        ])),
        (employer(), FakeSource([overlap])),
    ])
    assert (result.employers[0].excluded, result.employers[0].saved) == (1, 1)
    assert result.employers[1].saved == 1 and len(ws.jobs()) == 2
    repeated = _discover_sources(ws, [(BroadSearch("Fictional broad"), FakeSource([first]))])
    assert repeated.employers[0].skipped == 1 and repeated.evaluation.evaluated == 0


def test_broad_automatic_scoring_obeys_candidate_batch_limit(ws, monkeypatch):
    configure(ws, target_titles=["Lantern Maker"])
    profile = ws.profile.model_dump(mode="json")
    profile["discovery"]["evaluation_limit"] = 1
    ws.candidate.profile = profile
    ws.session.commit()
    allow_fictional_sources(monkeypatch)
    result = _discover_sources(ws, [(BroadSearch("Fictional"), FakeSource([
        posting("1"), posting("2"),
    ]))])
    assert (result.evaluation.evaluated, result.evaluation.waiting) == (1, 1)


def test_discovery_keywords_are_used_when_target_titles_are_missing(ws, monkeypatch):
    configure(ws)
    profile = ws.profile.model_dump(mode="json")
    profile["discovery"]["title_keywords"] = ["Lantern Maker"]
    ws.candidate.profile = profile
    ws.session.commit()
    with client(lambda _: pytest.fail("No request expected")) as mock_client:
        [(_, source)] = _broad_sources(ws, mock_client)
    assert source.search.what == "Lantern Maker"
    assert check(ws, posting(title="Pottery Designer")).status == "needs_verification"


def test_candidate_isolation_for_identical_broad_postings(ws, session, settings, monkeypatch):
    configure(ws, target_titles=["Lantern Maker"])
    other = CandidateWorkspace.import_profile(
        session, ProfileFile(slug="robin-example", name="Robin Example"), settings
    )
    configure(other, target_titles=["Lantern Maker"])
    allow_fictional_sources(monkeypatch)
    sources = [(BroadSearch("Fictional"), FakeSource([posting(source="adzuna")]))]
    _discover_sources(ws, sources)
    _discover_sources(other, sources)
    assert len(ws.jobs()) == len(other.jobs()) == 1
    assert ws.jobs()[0].candidate_id != other.jobs()[0].candidate_id


def test_missing_credentials_and_source_failure_do_not_prevent_other_sources(ws, monkeypatch):
    configure(ws, target_titles=["Lantern Maker"])
    allow_fictional_sources(monkeypatch)
    monkeypatch.setattr("careerpilot.discovery.get_secret", lambda *_: None)
    with client(lambda _: pytest.fail("No request should be sent")) as mock_client:
        sources = _broad_sources(ws, mock_client)
        sources.append((employer(), FakeSource([posting("good")])))
        result = _discover_sources(ws, sources)
    assert "credentials" in result.employers[0].error
    assert result.employers[1].saved == 1 and result.evaluation.evaluated == 1


def test_adzuna_invalid_later_page_does_not_save_partial_source(ws, monkeypatch):
    configure(ws, target_titles=["Lantern Maker"])
    allow_fictional_sources(monkeypatch)
    raw = [{"id": i, "title": "Lantern Maker"} for i in range(50)]
    with client(lambda request: httpx.Response(
        200, json={"results": raw} if request.url.path.endswith("/1") else {"results": {}}
    )) as mock_client:
        source = Adzuna(mock_client, AdzunaSearch(what="Lantern Maker", pages=2), "id", "key")
        result = _discover_sources(ws, [
            (BroadSearch("Fictional"), source),
            (employer(), FakeSource([posting("good")])),
        ])
    assert result.employers[0].error and result.employers[0].retrieved == 50
    assert result.employers[0].saved == 0 and result.employers[1].saved == 1
    assert [job.source_job_id for job in ws.jobs()] == ["good"]


def test_unverified_salary_is_not_treated_as_employer_stated():
    with client(lambda _: httpx.Response(200, json={"results": [
        {"id": 1, "title": "Maker", "salary_max": 50000},
        {"id": 2, "title": "Maker", "salary_max": 50000, "salary_is_predicted": "0"},
    ]})) as mock_client:
        report = Adzuna(mock_client, AdzunaSearch(what="Maker"), "id", "key").fetch_report()
    assert report.postings[0].salary is None
    assert report.postings[1].salary.maximum == 50000


def test_offline_broad_discovery_does_not_create_client(ws, monkeypatch):
    configure(ws, target_titles=["Lantern Maker"])
    monkeypatch.setattr("careerpilot.discovery.make_client", lambda: pytest.fail("Network client"))
    with pytest.raises(modes.ModeError, match="OFFLINE"):
        discover_now(ws)


def test_dashboard_shows_broad_option_and_offline_boundary(ws, settings, monkeypatch):
    configure(ws, target_titles=["Lantern Maker"])
    monkeypatch.setenv("CAREERPILOT_ENV", "dev")
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(settings.data_dir.parent))
    monkeypatch.setenv("CAREERPILOT_DATABASE_URL", settings.database_url)
    app = open_page(AppTest.from_file(str(APP), default_timeout=30).run(), "Jobs")
    assert not app.exception
    assert next(item for item in app.button if item.label == "Discover jobs now").disabled
    assert any("provider access has not been authorized" in item.value for item in app.info)
    assert any(item.label == "Broad-search country" for item in app.selectbox)


@pytest.mark.parametrize(
    ("configured_employer", "employer_authorized", "broad_authorized", "available"),
    [
        (False, False, False, False),
        (True, False, False, False),
        (True, True, False, True),
        (False, False, True, True),
    ],
)
def test_dashboard_requires_at_least_one_authorized_configured_source(
    ws, settings, monkeypatch, configured_employer, employer_authorized, broad_authorized, available
):
    import careerpilot.dashboard.discovery as dashboard

    configure(ws, target_titles=["Lantern Maker"])
    profile = ws.profile.model_dump(mode="json")
    if configured_employer:
        profile["discovery"]["employers"] = [employer().model_dump(mode="json")]
    ws.candidate.profile = profile
    ws.session.commit()
    monkeypatch.setenv("CAREERPILOT_ENV", "dev")
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(settings.data_dir.parent))
    monkeypatch.setenv("CAREERPILOT_DATABASE_URL", settings.database_url)
    monkeypatch.setattr(
        dashboard, "modes",
        SimpleNamespace(Mode=modes.Mode, ModeError=modes.ModeError, current=lambda: modes.Mode.TESTING),
    )
    monkeypatch.setattr(dashboard, "_permitted", lambda _: employer_authorized)
    monkeypatch.setattr(
        dashboard, "site_rule",
        lambda _: SimpleNamespace(discover=SimpleNamespace(
            status="authorized" if broad_authorized else "unknown"
        )),
    )
    calls = []
    monkeypatch.setattr(
        dashboard, "discover_now",
        lambda workspace: (calls.append(workspace.candidate.id), DiscoveryResult())[1],
    )
    app = open_page(AppTest.from_file(str(APP), default_timeout=30).run(), "Jobs")
    assert not app.exception
    button = next(item for item in app.button if item.label == "Discover jobs now")
    assert button.disabled != available
    assert any("no configured discovery source is authorized" in item.value.lower()
               for item in app.info) != available
    if available:
        button.click().run()
        assert not app.exception and calls == [ws.candidate.id]
    else:
        assert not calls
