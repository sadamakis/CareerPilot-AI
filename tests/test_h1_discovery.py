"""Offline tests for explicit job discovery; every employer and posting is fictional."""

import sqlite3
from datetime import UTC, date, datetime
from types import SimpleNamespace

import httpx
import pytest
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from streamlit.testing.v1 import AppTest
from test_dashboard import APP, open_page

from careerpilot import modes
from careerpilot.db import open_database
from careerpilot.discovery import (
    DiscoveryResult,
    EmployerResult,
    _enabled_employers,
    _run_sources,
    discover_now,
    last_discovery,
    possible_duplicate_jobs,
)
from careerpilot.history import find_duplicates, record_external, submissions
from careerpilot.resume import profile_from_yaml
from careerpilot.schemas import Discovery, DiscoveryEmployer, JobPosting, ProfileFile
from careerpilot.services import evaluate_jobs
from careerpilot.sources.feeds import FetchReport, GreenhouseBoard, LeverSite, requisition_key
from careerpilot.sources.http import make_client
from careerpilot.workflow import shortlist
from careerpilot.workspace import CandidateWorkspace


def client(handler):
    return make_client(httpx.MockTransport(handler))


def employer(provider="greenhouse", identifier="example", enabled=True):
    return DiscoveryEmployer(
        name="Example Workshop", provider=provider, identifier=identifier, enabled=enabled
    )


class FakeSource:
    label = "fictional"

    def __init__(self, postings=(), error=None):
        self.postings = postings
        self.error = error

    def fetch(self):
        if self.error:
            raise self.error
        yield from self.postings

    def fetch_report(self):
        postings = list(self.fetch())
        return FetchReport(postings, len(postings), 0)


def posting(identifier="1", **changes):
    values = {
        "source": "greenhouse:example", "source_job_id": identifier, "title": "Lantern Maker",
        "company": "Example Workshop", "platform": "greenhouse",
        "url": f"https://jobs.example.test/{identifier}",
        "description": "Build lanterns.", "source_metadata": {"department": "Crafts"},
    }
    return JobPosting(**(values | changes))


def test_greenhouse_normalizes_multiple_jobs_and_missing_content():
    raw = [
        {
            "id": 11, "title": "Maker", "location": {"name": "Example City"},
            "absolute_url": "https://jobs.example.test/11",
            "content": "&lt;h2&gt;Duties&lt;/h2&gt;&lt;li&gt;Build&lt;/li&gt;"
                       "&lt;script&gt;bad()&lt;/script&gt;",
            "departments": [{"name": "Crafts"}],
        },
        {"id": 12, "title": "Designer"},
    ]
    seen = []
    with client(lambda request: (seen.append(request), httpx.Response(200, json={"jobs": raw}))[1]) as c:
        jobs = list(GreenhouseBoard(c, "example", company="Example Workshop").fetch())
    assert len(seen) == 1 and seen[0].url.params["content"] == "true"
    assert jobs[0].company == "Example Workshop"
    assert jobs[0].description == "## Duties\n- Build"
    assert jobs[0].source_metadata["departments"] == [{"name": "Crafts"}]
    assert jobs[1].description_complete is False and jobs[1].arrangement is None


def test_greenhouse_empty_response():
    with client(lambda _: httpx.Response(200, json={"jobs": []})) as c:
        assert list(GreenhouseBoard(c, "example", company="Example Workshop").fetch()) == []


@pytest.mark.parametrize("provider,payload", [("greenhouse", {"jobs": {}}), ("lever", {})])
def test_malformed_posting_lists_are_rejected(provider, payload):
    with client(lambda _: httpx.Response(200, json=payload)) as c:
        source = (GreenhouseBoard(c, "example", company="Example Workshop")
                  if provider == "greenhouse" else LeverSite(c, "example"))
        with pytest.raises(ValueError):
            list(source.fetch())


@pytest.mark.parametrize("failure", ["invalid", "http", "timeout"])
def test_greenhouse_failures_are_reported_by_the_connector(failure):
    def respond(request):
        if failure == "invalid":
            return httpx.Response(200, text="not json")
        if failure == "http":
            return httpx.Response(404)
        raise httpx.ReadTimeout("fictional timeout", request=request)

    with client(respond) as c:
        with pytest.raises((ValueError, httpx.HTTPError)):
            list(GreenhouseBoard(c, "example", company="Example Workshop").fetch())


def test_lever_paginates_and_preserves_metadata(monkeypatch):
    monkeypatch.setattr(LeverSite, "PAGE", 2)
    offsets = []

    def respond(request):
        offsets.append(int(request.url.params["skip"]))
        page = [
            {"id": "a", "text": "Maker", "description": "<p>Build</p>",
             "categories": {"department": "Crafts", "team": "Lanterns"},
             "workplaceType": "hybrid", "hostedUrl": "https://jobs.example.test/a"},
            {"id": "b", "text": "Designer"},
        ] if offsets[-1] == 0 else []
        return httpx.Response(200, json=page)

    with client(respond) as c:
        jobs = list(LeverSite(c, "example", company="Example Workshop").fetch())
    assert offsets == [0, 2] and len(jobs) == 2
    assert jobs[0].source_metadata == {
        "department": "Crafts", "team": "Lanterns", "workplace_type": "hybrid"
    }
    assert jobs[0].arrangement == "hybrid"
    assert jobs[1].description_complete is False and jobs[1].arrangement is None


def test_lever_fails_closed_when_pagination_never_ends(monkeypatch):
    monkeypatch.setattr(LeverSite, "PAGE", 1)
    monkeypatch.setattr(LeverSite, "MAX_PAGES", 2)
    with client(lambda _: httpx.Response(200, json=[{"id": "a", "text": "Maker"}])) as c:
        with pytest.raises(ValueError, match="pagination"):
            list(LeverSite(c, "example", company="Example Workshop").fetch())


@pytest.mark.parametrize(
    "provider,raw",
    [
        ("greenhouse", [{"id": 11, "title": "Maker"}, {"title": "Broken"},
                        {"id": 12, "title": "Designer"}, {"id": None, "title": "Broken"}]),
        ("lever", [{"id": "a", "text": "Maker"}, {"text": "Broken"},
                   {"id": "b", "text": "Designer"}, {"id": "", "text": "Broken"}]),
    ],
)
def test_invalid_postings_do_not_discard_valid_postings(ws, provider, raw):
    payload = {"jobs": raw} if provider == "greenhouse" else raw
    with client(lambda _: httpx.Response(200, json=payload)) as c:
        source = (GreenhouseBoard(c, "example", company="Example Workshop")
                  if provider == "greenhouse" else LeverSite(c, "example"))
        [result] = _run_sources(ws, [(employer(provider=provider), source)]).employers
    assert (result.retrieved, result.invalid, result.saved, result.error) == (4, 2, 2, None)
    assert {job.title for job in ws.jobs()} == {"Maker", "Designer"}
    assert last_discovery(ws).detail["invalid"] == 2


def test_malformed_later_lever_page_does_not_save_partial_results(ws, monkeypatch):
    monkeypatch.setattr(LeverSite, "PAGE", 1)

    def respond(request):
        return httpx.Response(200, json=(
            [{"id": "a", "text": "Maker"}] if request.url.params["skip"] == "0" else {}
        ))

    with client(respond) as c:
        [result] = _run_sources(ws, [(employer("lever"), LeverSite(c, "example"))]).employers
    assert result.error and result.saved == 0 and ws.jobs() == []


@pytest.mark.parametrize("failure", ["invalid", "http", "timeout"])
def test_lever_failures_are_reported_by_the_connector(failure):
    def respond(request):
        if failure == "invalid":
            return httpx.Response(200, text="not json")
        if failure == "http":
            return httpx.Response(404)
        raise httpx.ConnectTimeout("fictional timeout", request=request)

    with client(respond) as c:
        with pytest.raises((ValueError, httpx.HTTPError)):
            list(LeverSite(c, "example", company="Example Workshop").fetch())


def test_config_is_candidate_specific_and_disabled_by_default(ws, session, settings):
    data = profile_from_yaml(
        "slug: robin-example\nname: Robin Example\ndiscovery:\n  employers:\n"
        "    - {name: Example Workshop, provider: greenhouse, identifier: example}\n"
    )
    other = CandidateWorkspace.import_profile(session, data, settings)
    assert other.profile.discovery.employers == [employer(enabled=False)]
    assert _enabled_employers(other) == []
    assert ws.profile.discovery.employers == []


def test_duplicate_employer_identifiers_are_rejected():
    with pytest.raises(ValidationError):
        Discovery(employers=[employer(), employer(identifier="EXAMPLE")])


def test_idempotency_preserves_edits_scoring_status_and_history(ws):
    record_external(ws, employer="Another Workshop", title="Designer", submitted_on=date(2020, 1, 1))
    [first] = _run_sources(ws, [(employer(), FakeSource([posting()]))]).employers
    [job] = ws.jobs()
    assert (first.saved, job.evaluation) == (1, None)
    evaluate_jobs(ws, [job])
    application = shortlist(ws, job.id)
    job.description = "Candidate edited this description."
    job.last_seen_at = datetime(2020, 1, 1, tzinfo=UTC)
    job.discovered_at = datetime(2019, 1, 1, tzinfo=UTC)
    old_score = job.evaluation.score
    ws.session.commit()
    discovered_at = job.discovered_at
    [second] = _run_sources(ws, [(employer(), FakeSource([posting()]))]).employers
    assert (second.saved, second.skipped, second.updated) == (0, 1, 0)
    assert len(ws.jobs()) == 1
    assert job.last_seen_at > datetime(2020, 1, 1, tzinfo=UTC)
    assert job.discovered_at == discovered_at
    assert (job.description, job.evaluation.score, application.state) == (
        "Candidate edited this description.", old_score, "shortlisted"
    )
    assert len(submissions(ws)) == 1
    [third] = _run_sources(
        ws, [(employer(), FakeSource([posting(source_metadata={"team": "Lanterns"})]))]
    ).employers
    assert third.updated == 1 and job.source_metadata == {"department": "Crafts", "team": "Lanterns"}
    assert job.description == "Candidate edited this description."
    assert last_discovery(ws).detail["updated"] == 1


def test_source_failure_is_isolated_and_not_logged_with_sensitive_details(ws):
    bad = FakeSource(error=ValueError("sensitive source data"))
    result = _run_sources(ws, [(employer(identifier="bad"), bad), (employer(), FakeSource([posting()]))])
    assert result.employers[0].error and "sensitive" not in result.employers[0].error
    assert result.employers[1].saved == 1


def test_persistence_failure_rolls_back_that_employer(ws, monkeypatch):
    original = ws.save_job

    def fail_second(p, **kwargs):
        if p.source_job_id == "2":
            raise SQLAlchemyError("fictional database error")
        return original(p, **kwargs)

    monkeypatch.setattr(ws, "save_job", fail_second)
    [report] = _run_sources(ws, [(employer(), FakeSource([posting("1"), posting("2")]))]).employers
    assert report.error and report.saved == 0 and ws.jobs() == []


def test_commit_failure_rolls_back_jobs_and_reports_failure(ws, monkeypatch):
    original = ws.session.commit
    calls = 0

    def fail_first_commit():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise SQLAlchemyError("fictional failure")
        original()

    monkeypatch.setattr(ws.session, "commit", fail_first_commit)
    [report] = _run_sources(ws, [(employer(), FakeSource([posting()]))]).employers
    assert report.error and report.saved == 0 and ws.jobs() == []


def test_validation_error_rolls_back_one_employer_and_others_continue(ws, monkeypatch):
    original = ws.save_job

    def fail_second(p, **kwargs):
        if p.source_job_id == "bad":
            raise ValueError("private validation details")
        return original(p, **kwargs)

    monkeypatch.setattr(ws, "save_job", fail_second)
    reports = _run_sources(ws, [
        (employer(identifier="first"), FakeSource([posting("first")])),
        (employer(identifier="broken"), FakeSource([posting("partial"), posting("bad")])),
        (employer(identifier="last"), FakeSource([posting("last")])),
    ]).employers
    assert [r.saved for r in reports] == [1, 0, 1]
    assert reports[1].error and "private" not in reports[1].error
    assert {job.source_job_id for job in ws.jobs()} == {"first", "last"}


def test_database_failure_rolls_back_refresh_and_other_employers_continue(ws, monkeypatch):
    [original_job] = _run_sources(
        ws, [(employer(identifier="first"), FakeSource([posting("existing")]))]
    ).employers
    assert original_job.saved == 1
    [job] = ws.jobs()
    job.last_seen_at = datetime(2020, 1, 1, tzinfo=UTC)
    ws.session.commit()
    original_save = ws.save_job

    def fail_insert(p, **kwargs):
        if p.source_job_id == "bad":
            raise SQLAlchemyError("fictional failure")
        return original_save(p, **kwargs)

    monkeypatch.setattr(ws, "save_job", fail_insert)
    result = _run_sources(ws, [
        (employer(identifier="broken"), FakeSource([posting("existing"), posting("bad")])),
        (employer(identifier="last"), FakeSource([posting("last")])),
    ])
    assert result.employers[0].error and result.employers[1].saved == 1
    assert job.last_seen_at == datetime(2020, 1, 1, tzinfo=UTC)
    assert {item.source_job_id for item in ws.jobs()} == {"existing", "last"}


def test_audit_commit_failure_reports_saved_employers_without_losing_them(ws, monkeypatch):
    original = ws.session.commit
    calls = 0

    def fail_audit_commit():
        nonlocal calls
        calls += 1
        if calls == 3:
            raise SQLAlchemyError("private database details")
        original()

    monkeypatch.setattr(ws.session, "commit", fail_audit_commit)
    result = _run_sources(ws, [
        (employer(identifier="first"), FakeSource([posting("first")])),
        (employer(identifier="second"), FakeSource([posting("second")])),
    ])
    assert result.audit_error and "private" not in result.audit_error
    assert [r.saved for r in result.employers] == [1, 1]
    assert {job.source_job_id for job in ws.jobs()} == {"first", "second"}
    assert last_discovery(ws) is None


def test_jobs_are_isolated_and_reliable_cross_source_duplicates_are_flagged(ws, session, settings):
    other = CandidateWorkspace.import_profile(
        session, ProfileFile(slug="robin-example", name="Robin Example"), settings
    )
    _run_sources(ws, [(employer(), FakeSource([posting()]))])
    _run_sources(other, [(employer(), FakeSource([posting()]))])
    [job] = ws.jobs()
    other_job, _ = ws.save_job(posting(
        "other", source="lever:example", platform="lever", url=job.url
    ))
    assert possible_duplicate_jobs(ws, job) == [other_job]
    assert len(other.jobs()) == 1 and other.jobs()[0].candidate_id != job.candidate_id


def test_manual_and_cross_provider_duplicates_are_flagged_not_merged(ws):
    job, _ = ws.save_job(posting(
        "123", url="https://boards.greenhouse.io/example/jobs/123?utm_source=alert",
        requisition_keys=requisition_key("Example Workshop", "REQ-42"),
    ))
    manual, _ = ws.save_job(posting(
        "manual", source="manual", platform=None,
        url="https://boards.greenhouse.io/example/jobs/123", requisition_keys=[],
    ))
    lever, _ = ws.save_job(posting(
        "other", source="lever:example", platform="lever", url="https://jobs.example.test/other",
        requisition_keys=requisition_key("Example Workshop", "REQ-42"),
    ))
    uncertain, _ = ws.save_job(posting(
        "uncertain", source="manual", platform=None, url=None, requisition_keys=[],
    ))
    unrelated, _ = ws.save_job(posting(
        "unrelated", source="manual", platform=None, company="Other Workshop",
        url=None, requisition_keys=[],
    ))
    duplicates = possible_duplicate_jobs(ws, job)
    assert set(duplicates) == {manual, lever, uncertain}
    assert unrelated not in duplicates and len(ws.jobs()) == 5


def test_discovery_checks_application_history_with_requisition_and_uncertain_title(ws):
    record_external(ws, employer="Example Workshop", title="Previous Maker", requisition_id="REQ-42")
    record_external(ws, employer="Example Workshop", title="Lantern Maker")
    job, _ = ws.save_job(posting(requisition_keys=requisition_key("Example Workshop", "REQ-42")))
    matches = find_duplicates(ws, job)
    assert len(matches.same) == 1 and len(matches.possible) == 1


def test_offline_discovery_stops_before_creating_a_client(ws, monkeypatch):
    def forbidden():
        raise AssertionError("A client must not be created offline")

    monkeypatch.setattr("careerpilot.discovery.make_client", forbidden)
    with pytest.raises(modes.ModeError, match="OFFLINE"):
        discover_now(ws)


def test_jobs_dashboard_shows_disabled_discovery_without_a_browser(ws, settings, monkeypatch):
    monkeypatch.setenv("CAREERPILOT_ENV", "dev")
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(settings.data_dir.parent))
    monkeypatch.setenv("CAREERPILOT_DATABASE_URL", settings.database_url)
    ws.session.commit()
    app = open_page(AppTest.from_file(str(APP), default_timeout=30).run(), "Jobs")
    assert not app.exception
    button = next(b for b in app.button if b.label == "Discover jobs now")
    assert button.disabled
    assert any("offline" in info.value.lower() for info in app.info)


def test_unscored_discovered_job_is_visible_in_jobs(ws, settings, monkeypatch):
    _run_sources(ws, [(employer(), FakeSource([posting()]))])
    monkeypatch.setenv("CAREERPILOT_ENV", "dev")
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(settings.data_dir.parent))
    monkeypatch.setenv("CAREERPILOT_DATABASE_URL", settings.database_url)
    app = open_page(AppTest.from_file(str(APP), default_timeout=30).run(), "Jobs")
    assert not app.exception
    assert "Lantern Maker" in app.dataframe[0].value["Title"].tolist()


def test_dashboard_invokes_only_once_for_one_click(ws, settings, monkeypatch):
    import careerpilot.dashboard.discovery as dashboard

    profile = ws.candidate.profile.copy()
    profile["discovery"] = {"employers": [employer().model_dump(mode="json")]}
    ws.candidate.profile = profile
    ws.session.commit()
    calls = []
    monkeypatch.setenv("CAREERPILOT_ENV", "dev")
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(settings.data_dir.parent))
    monkeypatch.setenv("CAREERPILOT_DATABASE_URL", settings.database_url)
    monkeypatch.setattr(
        dashboard, "modes",
        SimpleNamespace(Mode=modes.Mode, ModeError=modes.ModeError, current=lambda: modes.Mode.TESTING),
    )
    monkeypatch.setattr(
        dashboard, "discover_now", lambda workspace: (calls.append(workspace.candidate.id), DiscoveryResult())[1]
    )
    app = open_page(AppTest.from_file(str(APP), default_timeout=30).run(), "Jobs")
    next(b for b in app.button if b.label == "Discover jobs now").click().run()
    assert not app.exception and calls == [ws.candidate.id]
    app.run()
    assert calls == [ws.candidate.id]


def test_dashboard_displays_invalid_posting_and_audit_errors(ws, settings, monkeypatch):
    import careerpilot.dashboard.discovery as dashboard

    profile = ws.candidate.profile.copy()
    profile["discovery"] = {"employers": [employer().model_dump(mode="json")]}
    ws.candidate.profile = profile
    ws.session.commit()
    monkeypatch.setenv("CAREERPILOT_ENV", "dev")
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(settings.data_dir.parent))
    monkeypatch.setenv("CAREERPILOT_DATABASE_URL", settings.database_url)
    monkeypatch.setattr(
        dashboard, "modes",
        SimpleNamespace(Mode=modes.Mode, ModeError=modes.ModeError, current=lambda: modes.Mode.TESTING),
    )
    result = DiscoveryResult(
        employers=[EmployerResult("Example Workshop", "greenhouse", retrieved=2, saved=1, invalid=1)],
        audit_error="The discovery audit could not be saved.",
    )
    monkeypatch.setattr(dashboard, "discover_now", lambda _: result)
    app = open_page(AppTest.from_file(str(APP), default_timeout=30).run(), "Jobs")
    next(b for b in app.button if b.label == "Discover jobs now").click().run()
    assert not app.exception
    assert any("audit could not be saved" in e.value for e in app.error)
    assert any("1 invalid posting" in w.value for w in app.warning)


def test_0005_migrates_existing_fictional_job_without_loss(tmp_path):
    path = tmp_path / "fictional.db"
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    config = Config()
    config.set_main_option("script_location", "careerpilot:migrations")
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0005")
    engine.dispose()
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO candidates (id, slug, name, profile, created_at) "
            "VALUES (1, 'fictional', 'Fictional', '{}', '2020-01-01')"
        )
        connection.execute(
            "INSERT INTO jobs (id, candidate_id, source, source_job_id, title, description, "
            "description_complete, requisition_keys, discovered_at, last_seen_at) "
            "VALUES (1, 1, 'manual', '1', 'Original', 'Kept', 1, '[]', '2020-01-01', '2020-01-01')"
        )
    url = f"sqlite:///{path.as_posix()}"
    for _ in range(2):
        open_database(url).kw["bind"].dispose()
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT title, description, source_metadata FROM jobs").fetchone() == (
            "Original", "Kept", "{}"
        )
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == ("0006",)
