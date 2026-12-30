import ast
import re
from datetime import date, timedelta
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import careerpilot
from careerpilot.daily import daily
from careerpilot.db import Application, ReadinessRecord, utcnow
from careerpilot.followup import add_message
from careerpilot.history import record_external, submissions
from careerpilot.kit import prepare_kit
from careerpilot.packages import PackageAnswer, content_of, describe_document
from careerpilot.policy import FormField, FormReport
from careerpilot.resume import draft_profile, read_resume
from careerpilot.safety import pause, pause_reason
from careerpilot.schemas import ApplicationAnswer, Experience
from careerpilot.services import evaluate_jobs
from careerpilot.workflow import approve, move, prepare_package, request_authorization, shortlist

APP = Path(careerpilot.__file__).parent / "dashboard" / "app.py"


def open_page(app, name):
    app.session_state["go_to"] = name
    return app.run()


@pytest.fixture
def app(ws, settings, make_job, monkeypatch):
    monkeypatch.setenv("CAREERPILOT_ENV", "dev")
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(settings.data_dir.parent))
    monkeypatch.setenv("CAREERPILOT_DATABASE_URL", settings.database_url)
    job, _ = ws.save_job(make_job())
    evaluate_jobs(ws)
    shortlist(ws, job.id)
    ws.session.commit()
    return AppTest.from_file(str(APP), default_timeout=30).run()


@pytest.mark.parametrize(
    "page",
    [
        "Start",
        "My resume",
        "My job search",
        "Jobs",
        "Add a job",
        "Applications",
        "Messages",
        "History",
        "Readiness",
        "My answers",
        "My facts",
        "Additional information",
        "Profile text",
        "My data",
        "Activity",
    ],
)
def test_every_page_renders(app, page):
    open_page(app, page)
    assert not app.exception
    assert app.header[0].value == page


def test_extracted_qualifications_are_visible_for_review(app, ws, fictional_extraction_docx):
    draft = draft_profile(read_resume("fictional.docx", fictional_extraction_docx))
    for content in draft.facts():
        if content.kind in {
            "education", "certification", "professional_development", "publication",
            "professional_link",
        }:
            ws.add_fact(content, "resume: fictional.docx")
    ws.session.commit()
    open_page(app, "My facts")
    assert not app.exception
    displayed = " ".join(str(item.value) for item in [*app.markdown, *app.caption])
    for value in (
        "Northglass University", "Southglass University", "Westglass College",
        "Fictional Navigator Certification", "Lantern Guild", "Lantern Craft",
        "Example Academy", "Mapping Tides", "Quiet Lanterns", "linkedin.com", "github.com",
    ):
        assert value in displayed


def test_manual_facts_include_membership_and_project_fields(app):
    open_page(app, "My facts")
    selector = next(e for e in app.selectbox if e.label == "What do you want to add?")

    selector.select("professional_membership").run()
    assert not app.exception
    assert any(e.label == "Association or membership" for e in app.text_input)
    assert any(e.label == "Start year" for e in app.text_input)

    selector = next(e for e in app.selectbox if e.label == "What do you want to add?")
    selector.select("project").run()
    assert not app.exception
    assert any(e.label == "Project name" for e in app.text_input)
    assert any(e.label == "What the project involved" for e in app.text_area)

    selector = next(e for e in app.selectbox if e.label == "What do you want to add?")
    selector.select("experience").run()
    assert any(e.label == "Responsibilities, one per line" for e in app.text_area)
    assert any(e.label == "Leadership experience, one per line" for e in app.text_area)
    assert any(e.label == "Technologies used, one per line" for e in app.text_area)
    assert any(e.label == "Methods and methodologies, one per line" for e in app.text_area)


def test_application_review_fact_ids_match_my_facts_page(app, ws):
    application = ws.session.scalar(ws.query(Application).limit(1))
    contact = next(f for f in ws.facts("verified") if f.kind == "contact")
    package = prepare_kit(ws, application.id)
    answer = next(a for a in content_of(package).answers if a.question == "Email")
    assert answer.fact_ids == [contact.id]
    ws.session.commit()

    open_page(app, "Applications")
    table = next(
        frame.value for frame in app.dataframe
        if "Supporting My Facts IDs" in frame.value.columns
    )
    assert str(contact.id) in table["Supporting My Facts IDs"].tolist()

    open_page(app, "My facts")
    assert any(c.value == f"My Facts ID: {contact.id}" for c in app.caption)


def test_copy_ready_information_is_available_in_the_dashboard_for_candidate_review(app, ws):
    application = ws.session.scalar(ws.query(Application).limit(1))
    role = ws.confirm_fact(
        Experience(
            title="Research Lead", company="Fictional Glass Harbor", start="2021-01",
            responsibilities=["Reviewed fictional records."],
            technologies=["Python"],
        )
    )
    prepare_kit(ws, application.id)
    ws.session.commit()

    open_page(app, "Applications")
    assert not app.exception
    table = next(
        frame.value for frame in app.dataframe
        if {"Details", "Supporting My Facts IDs"} <= set(frame.value.columns)
    )
    row = table[
        table["Supporting My Facts IDs"].apply(lambda ids: str(role.id) in ids.split(", "))
    ]
    assert len(row) == 1
    assert "Reviewed fictional records." in row.iloc[0]["Details"]
    assert any(
        "I reviewed this information and approve this kit for my manual use" == item.label
        for item in app.checkbox
    )


def test_kit_hides_demographic_answers_until_candidate_chooses_to_show_them(app, ws):
    application = ws.session.scalar(ws.query(Application).limit(1))
    ws.confirm_fact(ApplicationAnswer(question="Gender", answer="Fictional protected response"))
    record = ws.session.scalar(
        ws.query(ReadinessRecord).where(ReadinessRecord.job_id == application.job_id)
    )
    if record is None:
        record = ReadinessRecord(candidate_id=ws.candidate.id, job_id=application.job_id)
        ws.session.add(record)
    record.published_form = FormReport(
        fields=[FormField(name="gender", label="Gender", kind="text")]
    ).model_dump(mode="json")
    record.form_read_at = utcnow()
    ws.session.flush()
    prepare_kit(ws, application.id)
    ws.session.commit()

    open_page(app, "Applications")
    assert not app.exception
    assert all(
        "Fictional protected response" not in frame.value.to_string() for frame in app.dataframe
    )
    assert all("Fictional protected response" not in str(text.value) for text in app.markdown)
    next(
        c for c in app.checkbox if c.label == "Show my saved demographic disclosures for review"
    ).check().run()
    assert any(
        "Fictional protected response" in frame.value.to_string() for frame in app.dataframe
    )


def test_checking_rules_queues_an_exception_with_reasons(app, authorize):
    authorize(allowed_platforms=[])
    open_page(app, "Applications")
    next(b for b in app.button if b.label == "May CareerPilot send this?").click().run()
    assert not app.exception
    text = " ".join(m.value for m in app.markdown)
    assert "**Needs you**" in text
    assert "allowed list" in text


def test_recording_and_voiding_an_outside_application(app, ws):
    open_page(app, "History")
    next(t for t in app.text_input if t.label == "Employer").set_value("Beta")
    next(t for t in app.text_input if t.label == "Title").set_value("Head of Data")
    next(b for b in app.button if b.label == "Record").click().run()
    assert not app.exception
    [entry] = submissions(ws)
    assert (entry.employer, entry.origin) == ("Beta", "external")
    next(t for t in app.text_input if t.label == "Why is it wrong?").set_value("Never sent")
    next(b for b in app.button if b.label == "I never sent this application").click().run()
    assert not app.exception
    assert submissions(ws) == []


def test_answers_that_depend_on_the_job_need_a_country(app, ws):
    open_page(app, "My answers")

    def save(countries):
        label = "Question, exactly as the form asks it"
        question = "Are you authorized to work where this role is located?"
        next(t for t in app.text_area if t.label == label).set_value(question)
        next(t for t in app.text_input if t.label == "Your answer").set_value("Yes")
        fields = [t for t in app.text_input if t.label.startswith("Only for jobs in these")]
        fields[-1].set_value(countries)
        [b for b in app.button if b.label == "Save. This answer is true"][-1].click().run()
        assert not app.exception

    before = len(ws.facts("verified"))
    save("")
    assert any("in which countries" in e.value for e in app.error)
    assert len(ws.facts("verified")) == before
    save("United States")
    assert len(ws.facts("verified")) == before + 1


def test_deleting_a_candidate_warns_and_needs_the_slug(app, ws):
    record_external(ws, employer="Beta", title="Head of Data")
    ws.session.commit()
    open_page(app, "My data")
    assert any("1 entries of application history" in e.value for e in app.error)

    def delete(typed):
        next(t for t in app.text_input if t.label.startswith("Type")).set_value(typed)
        next(b for b in app.button if b.label == "Delete permanently").click().run()
        assert not app.exception

    delete("yes")
    assert app.sidebar.selectbox[0].value == "alex-example"
    delete("alex-example")
    assert app.header[0].value == "New candidate"


def test_applying_by_hand_from_kit_to_confirmation(app, ws):
    application = ws.jobs()[0].application
    application.job.description += "\nTo apply, email your resume to jobs@acme.example."
    ws.session.commit()

    def press(label):
        next(b for b in app.button if b.label == label).click().run()
        assert not app.exception
        ws.session.expire_all()

    def change_status(target, sent_on=None):
        next(s for s in app.selectbox if s.label == "Change status to").set_value(target)
        if sent_on:
            next(d for d in app.date_input if d.label.startswith("Date you sent")).set_value(
                sent_on
            )
        press("Update status")

    open_page(app, "Applications")
    press("Prepare a kit")
    assert application.state == "shortlisted"
    assert any("not encrypted" in w.value for w in app.warning)
    save = next(b for b in app.button if b.label == "Save to my data folder")
    assert save.disabled
    next(
        c for c in app.checkbox
        if c.label == "I reviewed this information and approve this kit for my manual use"
    ).check().run()
    press("Save to my data folder")
    assert len(list(ws.settings.data_dir.rglob("kits/*.zip"))) == 1

    press("Yes, it does")
    assert any("To: jobs@acme.example" in c.value for c in app.code)
    assert (application.state, submissions(ws)) == ("shortlisted", [])

    change_status("handed_over")
    assert (application.state, submissions(ws)) == ("handed_over", [])
    press("Update status")  # Nothing chosen, so nothing recorded.
    assert any("Choose what happened" in e.value for e in app.error)
    assert (application.state, submissions(ws)) == ("handed_over", [])
    yesterday = date.today() - timedelta(days=1)
    change_status("submitted", yesterday)
    assert application.state == "submitted"
    assert submissions(ws)[0].submitted_on == yesterday


def test_approving_one_application(app, ws, authorize):
    application = ws.jobs()[0].application
    authorize(mode="supervised")
    prepare_package(ws, application.id, documents=[], answers=[], form=FormReport(), inspected=True)
    request_authorization(ws, application.id)
    ws.session.commit()
    open_page(app, "Applications")

    def button():
        return next(b for b in app.button if b.label == "Approve this application")

    assert button().disabled
    next(c for c in app.checkbox if c.label == "I have read this application").check().run()
    button().click().run()
    assert not app.exception
    ws.session.expire_all()
    assert (application.state, submissions(ws)) == ("authorized", [])
    next(b for b in app.button if b.label == "Withdraw my approval").click().run()
    assert not app.exception
    ws.session.expire_all()
    assert application.state == "shortlisted"


def test_an_ended_approval_is_not_shown_as_valid(app, ws, authorize):
    application = ws.jobs()[0].application
    authorize(mode="supervised")
    document = describe_document(ws.add_document("resume", "resume.docx", b"resume"))
    prepare_package(
        ws, application.id, documents=[document], answers=[], form=FormReport(), inspected=True
    )
    request_authorization(ws, application.id)
    ws.session.commit()
    open_page(app, "Applications")
    assert "Read resume.docx" in [b.label for b in app.get("download_button")]

    approve(ws, application.id, 1)
    ws.session.commit()
    app.run()
    assert any("Valid until" in s.value for s in app.success)
    authorize(mode="supervised", maximum_per_day=3)
    ws.session.commit()
    app.run()
    assert not any("Valid until" in s.value for s in app.success)
    assert any("Something changed since you approved" in w.value for w in app.warning)


def test_nothing_is_printed_by_accident():
    """Streamlit prints the value of any bare expression, once pages of its own documentation.

    `AppTest` does not show this, so look at the source.
    """
    tree = ast.parse(APP.read_text(encoding="utf-8"))
    bare = [n for n in ast.walk(tree) if isinstance(n, ast.Expr)]
    allowed = (ast.Call, ast.Constant, ast.Yield)
    assert [n.lineno for n in bare if not isinstance(n.value, allowed)] == []


def test_a_wrong_level_is_reported_when_saving(app):
    app.sidebar.selectbox[0].select("New candidate").run()
    text = "slug: jordan-new\nname: Jordan New\npreferences: {minimum_level: LEVEL}\n"
    save = lambda: next(b for b in app.button if b.label == "Save profile").click().run()  # noqa: E731
    app.text_area[0].set_value(text.replace("LEVEL", "boss")).run()
    save()
    assert any("Use one of: intern, junior" in e.value for e in app.error)
    app.text_area[0].set_value(text.replace("LEVEL", "Senior Manager")).run()
    save()
    assert not app.exception and not app.error
    assert app.header[0].value == "Start"


def test_pausing_one_candidate(app, ws):
    def press(label):
        next(b for b in app.sidebar.button if b.label == label).click().run()
        assert not app.exception
        ws.session.expire_all()

    press("Pause this candidate")
    assert pause_reason(ws) == "You paused it"
    assert any("Paused" in w.value for w in app.sidebar.warning)
    press("Resume for this candidate")
    assert pause_reason(ws) is None


def test_daily_runs_are_summarized(app, ws):
    pause(ws, "Trying it")
    ws.session.commit()
    daily(ws)
    open_page(app, "Activity")
    shown = [m.value for m in app.markdown]
    assert "- New jobs\\: 0 from 0 source(s)" in shown
    assert any("NOTHING IS SENT" in line for line in shown)
    ws.audit("agent", "daily.started")  # As after a crash.
    ws.session.commit()
    app.run()
    assert any("has not finished" in w.value for w in app.warning)


def test_a_message_changes_the_status_only_when_accepted(app, ws):
    application = ws.jobs()[0].application
    move(ws, application.id, "handed_over", "candidate")
    move(ws, application.id, "submitted", "candidate")
    employer = ws.jobs()[0].company
    add_message(ws, (
        f"From: Pat <pat@acme.example>\nSubject: {employer}, see http://evil.example or www.evil.example"
        "\nContent-Type: text/plain\n\nWe would like to invite you to an interview."
    ).encode())  # fmt: skip
    ws.session.commit()
    open_page(app, "Messages")
    [subject] = [m.value for m in app.markdown if "evil" in m.value]
    # Streamlit would turn these into links, even with escaped characters.
    assert not re.search(r"://|www\.", subject.replace("\\", ""))
    assert application.state == "submitted"
    next(b for b in app.button if b.label == "Accept").click().run()
    assert not app.exception
    ws.session.expire_all()
    assert application.state == "interviewing"


def test_what_was_sent_is_shown(app, ws):
    application = ws.jobs()[0].application
    document = ws.add_document("resume", "resume.docx", b"x")
    fact = next(f for f in ws.facts() if f.kind == "contact")
    prepare_package(
        ws,
        application.id,
        documents=[describe_document(document)],
        answers=[PackageAnswer(question="Email", answer="alex@example.com", fact_ids=[fact.id])],
        form=FormReport(),
    )
    ws.session.commit()
    open_page(app, "Applications")
    assert not app.exception
    text = " ".join(m.value for m in app.markdown)
    assert "resume.docx" in text and "alex@example.com" in text
    assert any(e.label == "What CareerPilot prepared, version 1" for e in app.expander)


def test_invalid_profile_is_reported_and_not_saved(app, ws):
    open_page(app, "Profile text")
    app.text_area[0].set_value("slug: alex-example\nname: X\nnonsense: 1").run()
    next(b for b in app.button if b.label == "Save profile").click().run()
    assert not app.exception
    assert any("nonsense" in e.value for e in app.error)
    ws.session.refresh(ws.candidate)
    assert ws.candidate.name == "Alex Example"


def test_new_candidate_can_be_created_and_opened(app):
    app.sidebar.selectbox[0].set_value("+new").run()
    app.text_area[0].set_value("slug: jo-new\nname: Jo New\nskills: [SQL]").run()
    next(b for b in app.button if b.label == "Save profile").click().run()
    assert not app.exception
    assert app.sidebar.selectbox[0].value == "jo-new"
