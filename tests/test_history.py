"""CareerPilot must never automatically apply twice to the same position."""

from datetime import date

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from conftest import start_validated as start_attempt
from sqlalchemy import create_engine, text

from careerpilot.attempts import begin_submission, finish_attempt
from careerpilot.db import Base, open_database
from careerpilot.history import (
    Position,
    compare,
    confirm_distinct,
    find_duplicates,
    import_history,
    record_external,
    submissions,
    url_keys,
)
from careerpilot.reporting import jobs_table
from careerpilot.sources.feeds import requisition_key
from careerpilot.sources.links import canonical_url
from careerpilot.workflow import CANDIDATE, move, request_authorization, shortlist, void_submission
from careerpilot.workspace import CandidateWorkspace, list_candidates

UUID = "11111111-2222-3333-4444-555555555555"


# --- Recognizing the same position ---


@pytest.mark.parametrize(
    ("url", "key"),
    [
        ("https://job-boards.greenhouse.io/acme/jobs/123?gh_src=x", "greenhouse:123"),
        ("https://careers.acme.com/role?gh_jid=123", "greenhouse:123"),
        ("https://boards.greenhouse.io/embed/job_app?for=acme&token=123", "greenhouse:123"),
        (f"https://jobs.lever.co/acme/{UUID}/apply", f"lever:{UUID}"),
        (f"https://jobs.ashbyhq.com/acme/{UUID}/application", f"ashby:{UUID}"),
        (
            "https://acme.wd5.myworkdayjobs.com/en-US/Ext/job/Tampa/Director_R-12345-1/apply",
            "workday:acme:r-12345",
        ),
        ("https://www.linkedin.com/comm/jobs/view/director-at-acme-99?trk=a", "linkedin:99"),
        ("https://www.adzuna.com/land/ad/55?v=ABC&se=xyz", "adzuna:55"),
        ("https://www.acme.com/jobs/director/?utm_source=x#apply", "url:acme.com/jobs/director"),
    ],
)
def test_links_identify_positions(url, key):
    assert key in url_keys(url)


def test_a_general_careers_page_does_not_identify_a_position():
    assert url_keys("https://acme.com/careers/") == set()
    assert url_keys("https://acme.com") == set()


def test_placeholder_requisition_numbers_are_ignored():
    assert requisition_key("Stripe", "See Opening ID") == []
    assert requisition_key("Stripe", None) == []
    assert requisition_key("Acme, Inc.", "JR 104") == requisition_key("ACME", "jr104")
    assert requisition_key("Acme", "104") != requisition_key("Other", "104")


def test_embedded_greenhouse_links_keep_the_job_id():
    url = "https://boards.greenhouse.io/embed/job_app?for=acme&token=123&gh_src=x"
    assert canonical_url(url) == "https://boards.greenhouse.io/acme/jobs/123"


def position(employer="Acme", title="Director of Analytics", location="Tampa, FL", *keys):
    return Position(employer, title, location, frozenset(keys))


@pytest.mark.parametrize(
    ("other", "expected"),
    [
        (position("Acme", "Renamed", "Elsewhere", "greenhouse:1"), "same"),
        (
            position("ACME Inc.", "Director, Analytics", "Tampa, Florida", "greenhouse:2"),
            "possible",
        ),
        (position("Acme", "Director of Analytics", None, "linkedin:9"), "possible"),
        # A new requisition: its own ID in the same system and another place.
        (position("Acme", "Director of Analytics", "Dallas, TX", "greenhouse:2"), "different"),
        # Another place alone is not proof, because other sites word locations differently.
        (position("Acme", "Director of Analytics", "Dallas, TX", "linkedin:9"), "possible"),
        (position("Acme", "Director of Finance", "Tampa, FL", "greenhouse:2"), "different"),
        (position("Other", "Director of Analytics", "Tampa, FL", "greenhouse:2"), "different"),
    ],
)
def test_comparing_positions(other, expected):
    known = position("Acme", "Director of Analytics", "Tampa, FL", "greenhouse:1")
    assert compare(known, other) == compare(other, known) == expected


def test_differently_worded_locations_are_still_possible_duplicates():
    a = position("Acme", "Director", "Remote US", "greenhouse:1")
    b = position("Acme", "Director", "Remote - United States", "greenhouse:2")
    assert compare(a, b) == "possible"


# --- Never applying again ---


def reasons(ws, prepared, application):
    decision = request_authorization(ws, prepared(application))
    assert decision.outcome == "exception"
    return decision.reasons


def send(ws, application, prepared):
    assert request_authorization(ws, prepared(application)).outcome == "authorized"
    attempt = start_attempt(ws, application.id)
    begin_submission(ws, attempt.id)
    finish_attempt(ws, attempt.id, confirmation="ok")


def test_withdrawn_application_is_never_sent_again(ws, authorize, application, prepared):
    send(ws, application, prepared)
    move(ws, application.id, "withdrawn", CANDIDATE)
    move(ws, application.id, "shortlisted", CANDIDATE)
    assert any("Already applied" in r for r in reasons(ws, prepared, application))
    assert submissions(ws)[0].status == "confirmed"


def test_rejected_position_is_blocked_when_posted_again(ws, authorize, prepared, make_job):
    """Reposted under a new posting ID, title and place, but the same requisition."""
    keys = ["greenhouse-job:77"]
    job, _ = ws.save_job(make_job(requisition_keys=keys))
    first = shortlist(ws, job.id)
    send(ws, first, prepared)
    move(ws, first.id, "rejected", CANDIDATE)
    repost, _ = ws.save_job(
        make_job(
            source_job_id="2",
            url="https://boards.greenhouse.io/acme/jobs/2",
            title="Director, Analytics and Insights",
            requisition_keys=keys,
        )
    )
    assert any("Already applied" in r for r in reasons(ws, prepared, shortlist(ws, repost.id)))


def test_manual_submission_blocks_automatic_ones(ws, authorize, application, prepared, make_job):
    move(ws, application.id, "submitted", CANDIDATE, "Sent by email")
    [entry] = submissions(ws)
    assert (entry.origin, entry.status) == ("manual", "confirmed")
    twin, _ = ws.save_job(make_job(source="link", source_job_id="x"))
    assert any("Already applied" in r for r in reasons(ws, prepared, shortlist(ws, twin.id)))


def test_external_application_blocks_even_after_authorization(ws, authorize, application, prepared):
    request_authorization(ws, prepared(application))
    attempt = start_attempt(ws, application.id)
    record_external(ws, url="https://careers.acme.com/role?gh_jid=1")
    with pytest.raises(Exception, match="Already applied"):
        begin_submission(ws, attempt.id)
    assert application.state == "exception"


def test_uncertain_submission_blocks_other_postings(ws, authorize, application, prepared, make_job):
    request_authorization(ws, prepared(application))
    attempt = start_attempt(ws, application.id)
    begin_submission(ws, attempt.id)
    finish_attempt(ws, attempt.id)
    twin, _ = ws.save_job(make_job(source="link", source_job_id="x"))
    found = reasons(ws, prepared, shortlist(ws, twin.id))
    assert any("outcome unknown" in r for r in found)


def test_possible_duplicate_waits_for_the_candidate(ws, authorize, application, prepared):
    entry, _ = record_external(
        ws, employer="Acme Lending Inc", title="Director Data Analytics", location="Remote US"
    )
    assert any("Possible duplicate" in r for r in reasons(ws, prepared, application))
    confirm_distinct(ws, application.id, entry.id)
    assert request_authorization(ws, application.id).outcome == "authorized"


def test_confirmed_duplicate_cannot_be_dismissed(ws, application):
    entry, _ = record_external(ws, url="https://boards.greenhouse.io/acme/jobs/1")
    with pytest.raises(ValueError, match="same position"):
        confirm_distinct(ws, application.id, entry.id)


def test_new_requisition_is_not_blocked(ws, authorize, prepared, make_job):
    old = {"location": "Dallas, TX (Hybrid)", "source_job_id": "9"}
    job, _ = ws.save_job(make_job(**old, url="https://boards.greenhouse.io/acme/jobs/9"))
    move(ws, shortlist(ws, job.id).id, "submitted", CANDIDATE)
    new, _ = ws.save_job(make_job())
    assert request_authorization(ws, prepared(shortlist(ws, new.id))).outcome == "authorized"


def test_position_without_an_identifier_is_not_automated(ws, authorize, prepared, make_job):
    job, _ = ws.save_job(make_job(source="link", url="https://acme.com/careers"))
    assert any("no ID or link" in r for r in reasons(ws, prepared, shortlist(ws, job.id)))


# --- Keeping history ---


def test_history_survives_and_cannot_be_rewritten(ws, application):
    move(ws, application.id, "submitted", CANDIDATE)
    for target in ("under_review", "rejected"):
        move(ws, application.id, target, CANDIDATE)
    [entry] = submissions(ws)
    entry.title = "Something else"
    with pytest.raises(RuntimeError, match="cannot be rewritten"):
        ws.session.flush()
    ws.session.rollback()


def test_history_cannot_be_deleted(ws):
    entry, _ = record_external(ws, employer="Acme", title="Director")
    ws.session.commit()
    ws.session.delete(entry)
    with pytest.raises(RuntimeError, match="cannot be deleted"):
        ws.session.flush()


def test_mistaken_entry_is_voided_not_removed(ws, authorize, application, prepared):
    move(ws, application.id, "submitted", CANDIDATE)
    [entry] = submissions(ws)
    void_submission(ws, entry.id, "Clicked the wrong job")
    assert (entry.status, application.state) == ("void", "shortlisted")
    assert submissions(ws, include_void=True) == [entry]
    assert request_authorization(ws, prepared(application)).outcome == "authorized"


def test_voiding_one_of_two_entries_keeps_the_position_blocked(ws, application):
    link = "https://boards.greenhouse.io/acme/jobs/1"
    first, _ = record_external(ws, url=link, submitted_on=date(2025, 1, 1))
    second, created = record_external(ws, url=link, submitted_on=date(2025, 6, 1))
    assert created
    void_submission(ws, first.id, "Wrong date")
    job = ws.jobs()[0]
    assert find_duplicates(ws, job, application).same == [second]


def test_agent_submissions_cannot_be_voided(ws, authorize, application, prepared):
    send(ws, application, prepared)
    with pytest.raises(ValueError, match="stays in the history"):
        void_submission(ws, submissions(ws)[0].id, "Pretend it never happened")


def test_history_is_private_to_each_candidate(ws, authorize, application, prepared, example):
    data = example.model_copy(update={"slug": "sam-example", "name": "Sam"})
    other = CandidateWorkspace.import_profile(ws.session, data, ws.settings)
    record_external(other, url="https://boards.greenhouse.io/acme/jobs/1")
    assert request_authorization(ws, prepared(application)).outcome == "authorized"


# --- Recording and importing ---


def test_import_reports_every_row_and_can_be_repeated(ws, application):
    content = (
        "\ufeffApplication Date,Company Name,Job Title,Job Url\n"
        '"1/14/25, 3:05 PM",Acme Lending,Director,https://boards.greenhouse.io/acme/jobs/1?gh_src=a\n'
        "2025-02-01,Beta,Head of Data,\n"
        "not a date,Gamma,VP Data,\n"
        ",,,\n"
        "2025-02-01,Delta,,\n"
    ).encode()
    report = import_history(ws, "Job Applications.csv", content)
    assert (report.added, report.known) == (3, 0)
    assert [p.split(":")[0] for p in report.problems] == ["Row 4", "Row 6"]
    assert {s.submitted_on for s in submissions(ws)} == {date(2025, 1, 14), date(2025, 2, 1), None}
    again = import_history(ws, "Job Applications.csv", content)
    assert (again.added, again.known) == (0, 3)


def test_unusable_records_are_refused(ws):
    with pytest.raises(ValueError, match="employer and title"):
        record_external(ws, employer="Acme")
    with pytest.raises(ValueError, match="future"):
        record_external(ws, employer="A", title="B", submitted_on=date(2999, 1, 1))
    with pytest.raises(ValueError, match="Employer and Title"):
        import_history(ws, "x.csv", b"a,b\n1,2\n")
    with pytest.raises(ValueError, match="Could not read"):
        import_history(ws, "x.xlsx", b"not a workbook")


def test_job_list_shows_what_was_already_applied_to(ws, make_job):
    ws.save_job(make_job())
    ws.save_job(make_job(source="link", source_job_id="z", url="https://x.com/j/5", title="Other"))
    record_external(ws, url="https://boards.greenhouse.io/acme/jobs/1")
    table = jobs_table(ws)
    assert dict(zip(table["Title"], table["Status"], strict=True)) == {
        "Director, Data Analytics": "already applied",
        "Other": "new",
    }


def test_upgrading_keeps_existing_data(tmp_path):
    url = f"sqlite:///{(tmp_path / 'old.db').as_posix()}"
    config = Config()
    config.set_main_option("script_location", "careerpilot:migrations")
    engine = create_engine(url)
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0001")
        connection.execute(
            text("INSERT INTO candidates VALUES (1, 'old-one', 'Old One', '{}', '2026-01-01')")
        )
    engine.dispose()
    factory = open_database(url)
    with factory() as session:
        assert [c.name for c in list_candidates(session)] == ["Old One"]
        assert (
            compare_metadata(MigrationContext.configure(session.connection()), Base.metadata) == []
        )
    factory.kw["bind"].dispose()


def test_migrations_match_the_models(session):
    context = MigrationContext.configure(session.connection())
    assert compare_metadata(context, Base.metadata) == []
