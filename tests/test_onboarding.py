"""The start page must always name the right next step, for the right person."""

import pytest
from streamlit.testing.v1 import AppTest
from test_dashboard import APP

from careerpilot.followup import add_message
from careerpilot.history import record_external
from careerpilot.onboarding import first_steps, nothing_applied_before, tasks
from careerpilot.packages import latest_package
from careerpilot.schemas import (
    Experience,
    ProfileFile,
    Residence,
    Skill,
    WorkAuthorization,
)
from careerpilot.services import add_job
from careerpilot.workflow import move, prepare_package, shortlist
from careerpilot.workspace import CandidateWorkspace


@pytest.fixture
def new(session, settings):
    data = ProfileFile(
        slug="morgan-new", name="Morgan New",
        experience=[Experience(title="Clerk", company="Shop", start="2020-01")],
    )  # fmt: skip
    ws = CandidateWorkspace.import_profile(session, data, settings)
    session.commit()
    return ws


def upcoming(ws):
    return next((s.title for s in first_steps(ws) if not s.done), None)


def test_the_steps_lead_to_the_first_application(new, ws):
    assert upcoming(new) == "Check your facts"
    for fact in new.facts():
        new.set_fact_status(fact.id, "verified")
    assert upcoming(new) == "Say what you are looking for"
    new.candidate.profile = new.profile.model_copy(
        update={"preferences": new.profile.preferences.model_copy(update={"target_titles": ["Clerk"]})}
    ).model_dump(mode="json")  # fmt: skip
    assert upcoming(new) == "Answer the usual questions once"
    new.confirm_fact(Residence(city="Tampa", country="United States"))
    new.confirm_fact(
        WorkAuthorization(country="United States", authorized=True, needs_sponsorship=False)
    )
    assert upcoming(new) == "Record where you already applied"
    nothing_applied_before(new)
    assert upcoming(new) == "Add your first job"
    job, _ = add_job(
        new, url="", title="Clerk", company="Example Bank", location="", description="Clerk wanted."
    )
    assert upcoming(new) == "Prepare an application"
    application = shortlist(new, job.id)
    prepare_package(new, application.id, documents=[], answers=[], form=None)
    assert latest_package(new, application.id) and upcoming(new) == "Apply, and say what happened"
    move(new, application.id, "handed_over", "candidate")
    move(new, application.id, "submitted", "candidate")
    assert upcoming(new) is None
    # The other person is still where they were.
    assert upcoming(ws) == "Answer the usual questions once"


def test_a_new_unconfirmed_fact_reopens_the_first_step(ws):
    assert next(s for s in first_steps(ws) if s.title == "Check your facts").done
    ws.add_fact(Skill(name="Forklift"), "resume: new.docx")
    step = first_steps(ws)[0]
    assert not step.done and step.hint.startswith("1 fact waits for you")


def test_an_application_from_before_counts_as_history(new):
    step = lambda: next(s for s in first_steps(new) if s.page == "History").done  # noqa: E731
    assert not step()
    record_external(new, employer="Example Bank", title="Clerk")
    assert step()


def test_tasks_belong_to_one_person_and_name_the_page(new, ws, application):
    assert [t.page for t in tasks(new)] == ["My facts"]
    move(ws, application.id, "handed_over", "candidate")
    move(ws, application.id, "submission_unknown", "candidate")
    add_message(ws, b"From: a@b.example\nSubject: Hello\nContent-Type: text/plain\n\nHello")
    assert [(t.page, t.text) for t in tasks(ws)] == [
        ("Applications", "1 application may or may not have arrived. Find out"),
        ("Messages", "1 message waits for your decision"),
    ]
    assert [t.page for t in tasks(new)] == ["My facts"]


def test_the_button_opens_the_page_of_the_step(new, settings, monkeypatch):
    monkeypatch.setenv("CAREERPILOT_ENV", "dev")
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(settings.data_dir.parent))
    monkeypatch.setenv("CAREERPILOT_DATABASE_URL", settings.database_url)
    app = AppTest.from_file(str(APP), default_timeout=30).run()
    assert app.header[0].value == "Start"
    assert (
        app.sidebar.radio[0].options[0] == "Start"
        and "Readiness" not in app.sidebar.radio[0].options
    )
    next(b for b in app.main.button if b.label == "Go there").click().run()
    assert not app.exception
    assert app.header[0].value == "My facts"
    app.sidebar.toggle[0].set_value(True).run()
    app.sidebar.radio[0].set_value("Readiness").run()
    assert app.header[0].value == "Readiness"
    app.sidebar.toggle[0].set_value(False).run()
    assert not app.exception
    assert app.header[0].value == "Start"
