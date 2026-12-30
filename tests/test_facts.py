"""Reviewing and correcting facts: provenance, outdated applications, and misread resumes."""

import json

import pytest
from pydantic import TypeAdapter
from streamlit.testing.v1 import AppTest
from test_dashboard import APP, open_page

from careerpilot.approvals import approval_problem
from careerpilot.dashboard.facts import KINDS
from careerpilot.db import AuditEvent, Fact
from careerpilot.packages import PackageAnswer, latest_package, package_problems
from careerpilot.policy import FormReport
from careerpilot.resume import doubts, draft_profile
from careerpilot.schemas import (
    ApplicationAnswer,
    ContactDetails,
    Experience,
    FactContent,
    Skill,
)
from careerpilot.services import evaluate_jobs
from careerpilot.workflow import approve, prepare_package, request_authorization, shortlist
from careerpilot.workspace import NotFound

ONE_OF_EACH = [
    {"kind": "contact", "name": "Alex Example", "email": "alex@example.com"},
    {"kind": "experience", "title": "Manager", "company": "Example Co", "start": "2020-03"},
    {"kind": "skill", "name": "Welding", "years": 3},
    {"kind": "education", "level": "master", "institution": "Example University"},
    {"kind": "certification", "name": "CPA"},
    {"kind": "professional_development", "course_title": "Example Course"},
    {"kind": "publication", "title": "Example Publication"},
    {"kind": "professional_link", "label": "GitHub", "url": "https://github.com/example"},
    {
        "kind": "professional_membership",
        "name": "Example Professional Society",
    },
    {
        "kind": "project",
        "name": "Example Project",
        "description": "A fictional project.",
    },
    {"kind": "needs_classification", "text": "Example ambiguous entry"},
    {"kind": "industry", "name": "retail"},
    {"kind": "residence", "city": "Tampa", "country": "United States"},
    {
        "kind": "work_authorization",
        "country": "Canada",
        "authorized": True,
        "needs_sponsorship": False,
    },
    {"kind": "employer_record", "employers": ["Example Co"]},
    {"kind": "availability", "notice_period": "2 weeks"},
    {"kind": "salary_expectation", "amount": 100000},
    {"kind": "answer", "question": "Why us?", "answer": "Because."},
    {"kind": "accomplishment", "text": "Cut costs by $4M.", "company": "Example Co"},
    {"kind": "statement", "text": "I build lasting teams.", "use": "summary"},
]


def one(ws, kind):
    return next(f for f in ws.facts("verified") if f.kind == kind)


def test_a_correction_replaces_the_fact_and_keeps_its_origin(ws):
    old = one(ws, "skill")
    new = ws.correct_fact(old.id, Skill(name=old.content["name"], years=3))
    assert (old.status, new.status, new.content["years"]) == ("rejected", "verified", 3)
    assert new.source == f"corrected from {old.source}"
    event = ws.session.scalars(
        ws.query(AuditEvent).where(AuditEvent.action == "fact.corrected")
    ).one()
    assert event.detail == {"replaces": old.id, "changed": ["years"]}
    assert ws.correct_fact(new.id, Skill(name=old.content["name"], years=3)).id == new.id


def test_a_correction_cannot_change_the_kind_or_another_persons_fact(
    ws, session, settings, example
):
    fact = one(ws, "skill")
    with pytest.raises(ValueError, match="is about skill"):
        ws.correct_fact(fact.id, Experience(title="A", company="B", start="2020-01"))
    data = example.model_copy(update={"slug": "riley-stone", "name": "Riley Stone"})
    other = type(ws).import_profile(session, data, settings)
    with pytest.raises(NotFound):
        other.correct_fact(fact.id, Skill(name="Stolen"))


def test_corrected_contact_details_reach_the_profile(ws):
    ws.correct_fact(one(ws, "contact").id, ContactDetails(name="Alexis Example", phone="1"))
    assert (ws.candidate.name, ws.profile.name, ws.profile.contact.phone) == (
        "Alexis Example", "Alexis Example", "1",
    )  # fmt: skip
    assert ws.profile_file().contact.phone == "1"


def test_a_correction_ends_applications_that_used_the_fact(ws, authorize, application):
    authorize(mode="supervised")
    fact = one(ws, "contact")
    answer = PackageAnswer(question="Email", answer="alex@example.com", fact_ids=[fact.id])
    prepare_package(
        ws, application.id, documents=[], answers=[answer], form=FormReport(), inspected=True
    )
    request_authorization(ws, application.id)
    approve(ws, application.id, 1)
    job, package = ws.jobs()[0], latest_package(ws, application.id)
    ws.correct_fact(one(ws, "skill").id, Skill(name="Something else"))
    # Comprehensive application information is included in the frozen package.
    assert "Your confirmed candidate information has changed" in package_problems(
        ws, package, job
    )
    ws.correct_fact(fact.id, ContactDetails(name="Alex Example", email="new@example.com"))
    assert any("not supported by confirmed facts" in problem for problem in package_problems(
        ws, package, job
    ))
    assert approval_problem(ws, application, job, package) is None  # The package check stops it.
    assert "exception" == request_state(ws, application)


def request_state(ws, application):
    from conftest import start_validated

    from careerpilot.attempts import SubmissionBlocked

    with pytest.raises(SubmissionBlocked):
        start_validated(ws, application.id)
    return application.state


def test_a_placeholder_can_never_be_confirmed(ws):
    fact = ws.add_fact(
        Experience(title="Clerk", company="REVIEW: employer not found", start="2020"), "x"
    )
    with pytest.raises(ValueError, match="marked REVIEW"):
        ws.set_fact_status(fact.id, "verified")
    assert ws.correct_fact(fact.id, Experience(title="Clerk", company="Shop", start="2020"))
    # An ordinary word that contains it is fine.
    assert ws.confirm_fact(Skill(name="Peer reviews"))


@pytest.mark.parametrize("bullet", ["- ", "• ", "\uf0b7 ", ""])
def test_a_resume_without_bullets_is_read_the_same(bullet):
    text = f"""Morgan Demo
Experience
Analytics Manager | Example Insurance Group | March 2020 - Present
{bullet}Lead a team of 4 analysts who report on claims and customer service.
{bullet}Built Tableau dashboards used by 60 managers every week.
Senior Data Analyst | Sample Retail Company | June 2015 - February 2020
{bullet}Wrote SQL and Python reports on sales and stock.
"""
    jobs = draft_profile(text).experience
    assert [(j.title, j.company, len(j.highlights)) for j in jobs] == [
        ("Analytics Manager", "Example Insurance Group", 2),
        ("Senior Data Analyst", "Sample Retail Company", 1),
    ]
    assert not any(doubts(j) for j in jobs)


def test_the_name_of_an_employer_is_not_a_skill():
    text = """Morgan Demo
Experience
Clerk | Example Logistics | March 2020 - Present
- Used SQL every day.
"""
    assert [s.name for s in draft_profile(text).skills] == ["SQL"]
    assert "logistics" in [s.name for s in draft_profile(text + "Skills\nlogistics").skills]


def test_misread_lines_are_pointed_out():
    odd = Experience(title="Led a team that reported on claims.", company="Example", start="2020")
    assert "looks like a sentence" in doubts(odd)[0]
    assert "not found" in doubts(Experience(title="Clerk", company="REVIEW: x", start="2020"))[0]
    assert doubts(Skill(name="working well with many different people"))
    assert doubts(Skill(name="project management")) == []


# --- Dashboard ---


@pytest.fixture
def page(ws, settings, make_job, monkeypatch):
    monkeypatch.setenv("CAREERPILOT_ENV", "dev")
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(settings.data_dir.parent))
    monkeypatch.setenv("CAREERPILOT_DATABASE_URL", settings.database_url)
    ws.save_job(make_job())
    evaluate_jobs(ws)
    shortlist(ws, ws.jobs()[0].id)
    for fact in ws.facts():
        ws.session.delete(fact)
    ws.session.commit()

    def show(content):
        fact = ws.add_fact(TypeAdapter(FactContent).validate_python(content), "profile-file")
        ws.session.commit()
        app = AppTest.from_file(str(APP), default_timeout=30).run()
        return open_page(app, "My facts"), fact

    return show


def press(app, label):
    next(b for b in app.main.button if b.label == label).click().run()
    assert not app.exception
    return app


@pytest.mark.parametrize("content", ONE_OF_EACH, ids=lambda c: c["kind"])
def test_every_kind_can_be_corrected_without_text_editing(page, ws, content):
    app, fact = page(content)
    before = dict(fact.content)
    press(press(app, "Correct"), "Save. This is true")
    ws.session.expire_all()
    # Saving the form as it is confirms exactly the same fact.
    assert (ws.get(Fact, fact.id).status, ws.get(Fact, fact.id).content) == ("verified", before)
    assert not app.error


def test_all_kinds_are_covered():
    assert {c["kind"] for c in ONE_OF_EACH} == set(KINDS)


def test_correcting_a_job(page, ws):
    app, fact = page({**ONE_OF_EACH[1], "company": "REVIEW: employer not found"})
    assert any("not found in your resume" in w.value for w in app.main.warning)
    press(app, "Confirm")
    assert any("REVIEW" in e.value for e in app.error)
    press(app, "Correct")
    next(t for t in app.main.text_input if t.label == "Employer").set_value("Example Shop")
    next(n for n in app.main.number_input if n.label.startswith("How many")).set_value(4)
    press(app, "Save. This is true")
    ws.session.expire_all()
    [now] = ws.facts("verified")
    assert (now.content["company"], now.content["people_managed"]) == ("Example Shop", 4)
    assert ws.get(Fact, fact.id).status == "rejected"


def test_adding_a_skill_and_confirming_everything(page, ws):
    app, _ = page(ONE_OF_EACH[2])
    app.main.selectbox[0].set_value("skill").run()
    next(t for t in app.main.text_input if t.label == "Skill").set_value("Forklift")
    press(app, "Add. This is true")
    ws.session.expire_all()
    assert "Forklift" in json.dumps([f.content for f in ws.facts("verified")])
    ws.add_fact(ApplicationAnswer(question="Q", answer="A"), "profile-file")
    ws.session.commit()
    app.run()
    button = next(b for b in app.main.button if b.label.startswith("Confirm all"))
    assert button.disabled
    app.main.checkbox[0].check().run()
    press(app, button.label)
    ws.session.expire_all()
    assert ws.facts("unverified") == []
