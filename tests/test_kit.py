"""Application kits: complete, honest about what is missing, and careful with sensitive answers."""

import json
import shutil
import zipfile
from pathlib import Path

import pytest
from pdfs import approve_general_resume, approve_letter

from careerpilot.answers import is_sensitive
from careerpilot.automation.demo import demo_profile, give_resume
from careerpilot.cli import main
from careerpilot.db import AuditEvent, ReadinessRecord, utcnow
from careerpilot.history import record_external, submissions
from careerpilot.kit import ExportNotConfirmed, export_kit, prepare_kit, read_kit
from careerpilot.packages import content_of, latest_package, package_problems
from careerpilot.policy import FormField, FormReport
from careerpilot.readiness import refresh
from careerpilot.schemas import ApplicationAnswer, Skill
from careerpilot.services import evaluate_jobs
from careerpilot.settings import Settings
from careerpilot.sources.feeds import greenhouse_form
from careerpilot.versions import choose_resume
from careerpilot.workflow import CANDIDATE, move, prepare_package, request_authorization, shortlist
from careerpilot.workspace import CandidateWorkspace

RAW = json.loads((Path(__file__).parent / "fixtures" / "greenhouse_form.json").read_text("utf-8"))
GENDER = {"name": "g", "label": "Gender", "kind": "text"}


@pytest.fixture
def me(session, settings):
    ws = CandidateWorkspace.import_profile(session, demo_profile(), settings, confirm_facts=True)
    give_resume(ws)
    ws.confirm_fact(ApplicationAnswer(question="Gender", answer="Prefer not to say"))
    profile = ws.profile.model_dump(mode="json")
    profile["resume_strategy"] = "decide"
    ws.candidate.profile = profile
    session.commit()
    return ws


@pytest.fixture
def application(me, make_job):
    job, _ = me.save_job(make_job(company="Fictional Employer"))
    evaluate_jobs(me, [job])
    return shortlist(me, job.id)


def publish(ws, application, form):
    """Pretend that the employer publishes these questions."""
    record = ws.session.scalar(
        ws.query(ReadinessRecord).where(ReadinessRecord.job_id == application.job_id)
    )
    if record is None:
        record = ReadinessRecord(candidate_id=ws.candidate.id, job_id=application.job_id)
        ws.session.add(record)
    record.published_form = form.model_dump(mode="json")
    record.form_read_at = utcnow()
    ws.session.flush()


def form(*fields, **values):
    return FormReport(fields=[FormField(**f) for f in fields], **values)


def kit_of(ws, application):
    prepare_kit(ws, application.id)
    return read_kit(ws, application.id)


def opened(path):
    with zipfile.ZipFile(path) as archive:
        return archive.namelist(), archive.read("Application.html").decode()


def export(ws, application, **options):
    version = latest_package(ws, application.id).version
    return opened(export_kit(ws, application.id, confirm=version, **options))


# --- Contents ---


def test_every_published_question_is_answered_or_listed_as_missing(me, application):
    publish(me, application, greenhouse_form(RAW))
    kit = kit_of(me, application)
    answers = {q.question: q.answer for q in kit.questions}
    assert answers["First Name"] == "Morgan"
    assert answers["Are you authorized to work in the United States?"] == "Yes"
    assert kit.missing == [
        "Do you require sponsorship to work in Canada?",
        "Which languages do you speak fluently?",
    ]
    assert all(answers[q] is None for q in kit.missing)
    # Things to agree to are listed, never answered.
    assert set(kit.declarations) == {
        "I consent to the processing of my personal data",
        "I acknowledge that my data is processed as described in the Privacy Notice.",
        "Do not use ChatGPT or AI-generated content in your answers. Do you agree?",
    }
    assert not set(kit.declarations) & set(answers)
    # No letter was approved, so none is included, and the candidate is told.
    assert {d.kind for d in kit.documents} == {"resume"}
    assert kit.waiting == [
        "No cover letter is included, because you have not approved one for this job"
    ]
    assert kit.source == "published"
    # In the order of the form.
    labels = [f.label for f in content_of(kit.package).form.fields if f.label in answers]
    assert list(answers) == labels


def test_only_confirmed_facts_are_used(me, application):
    publish(
        me, application, form({"name": "p", "label": "Phone", "kind": "text", "required": True})
    )
    contact = next(f for f in me.facts() if f.kind == "contact")
    assert kit_of(me, application).missing == []
    me.set_fact_status(contact.id, "unverified")
    with pytest.raises(ValueError, match="Confirm your contact details"):
        prepare_kit(me, application.id)


def test_unknown_questions_are_not_hidden(me, application):
    kit = kit_of(me, application)
    assert kit.source == "none"
    answers = {q.question: q.answer for q in kit.questions}
    assert answers["Email"] == "morgan.demo@example.com"
    assert answers["Notice period"] == "Two weeks"


def test_an_approved_letter_renews_the_kit(me, application):
    assert kit_of(me, application).outdated == []
    approve_letter(me, application.job)
    assert read_kit(me, application.id).outdated == ["You have approved another document"]
    kit = kit_of(me, application)
    assert {d.kind for d in kit.documents} == {"resume", "cover_letter"} and kit.waiting == []
    application.job.description += " New duties."
    outdated = read_kit(me, application.id).outdated
    assert "Your cover letter for this application needs your approval" in outdated
    assert {d.kind for d in kit_of(me, application).documents} == {"resume"}


def test_a_resume_written_by_careerpilot_needs_approval_too(me, application):
    choose_resume(me, None)
    me.confirm_fact(Skill(name="Mentoring"))
    kit = kit_of(me, application)
    assert kit.documents == [] and "No resume is included" in kit.waiting[0]
    row = approve_general_resume(me)
    kit = kit_of(me, application)
    assert [d.sha256 for d in kit.documents] == [row.sha256] and kit.documents[0].fact_ids


def test_a_field_for_other_files_does_not_block_the_application(me, application):
    """An optional letter as PDF only: CareerPilot's letter is a Word file, so it stays out."""
    approve_letter(me, application.job)
    letter = {"name": "c", "label": "Cover letter", "kind": "file", "accept": ".pdf"}
    package = prepare_package(
        me, application.id, documents=[], answers=[], form=form(letter), inspected=True
    )
    assert package_problems(me, package, application.job) == []
    package = prepare_package(
        me, application.id, documents=[], answers=[], form=form(letter | {"accept": ".docx"}),
        inspected=True,
    )  # fmt: skip
    assert package_problems(me, package, application.job) == [
        "The cover letter you approved is not included yet"
    ]


def test_a_required_document_is_missing_until_it_is_approved(me, application):
    letter = {"name": "c", "label": "Cover letter", "kind": "file", "required": True}
    publish(me, application, form(letter))
    assert kit_of(me, application).missing == ["Cover letter (needs your approval)"]
    assert not refresh(me)[application.job_id].assisted_ready
    approve_letter(me, application.job)
    assert kit_of(me, application).missing == []
    assert refresh(me)[application.job_id].assisted_ready


# --- What a kit does not do ---


def test_a_kit_never_counts_as_submitted_or_authorized(me, make_job):
    job, _ = me.save_job(make_job())  # On a platform that permits automation.
    evaluate_jobs(me, [job])
    application = shortlist(me, job.id)
    publish(
        me, application, form({"name": "e", "label": "Email", "kind": "text", "required": True})
    )
    kit = kit_of(me, application)
    assert (kit.missing, kit.outdated) == ([], [])
    export(me, application)
    assert (application.state, submissions(me)) == ("shortlisted", [])
    decision = request_authorization(me, application.id)
    assert [p.category for p in decision.problems] == ["form"]


def test_a_current_inspected_package_is_used_as_it_is(me, application):
    package = prepare_package(
        me, application.id, documents=[], answers=[], form=form(), inspected=True
    )
    assert prepare_kit(me, application.id) is package
    assert read_kit(me, application.id).source == "inspected"


def test_possible_duplicates_are_shown(me, application):
    record_external(me, url="https://boards.greenhouse.io/acme/jobs/1")
    assert any("Already applied" in d for d in kit_of(me, application).duplicates)
    assert "Already applied" in export(me, application)[1]


# --- Keeping it current ---


@pytest.mark.parametrize("change", ["fact", "form", "resume", "new_answer", "link"])
def test_a_change_makes_the_kit_out_of_date(me, application, change):
    pet = {"name": "p", "label": "Name of your first pet?", "kind": "text", "required": True}
    phone = {"name": "t", "label": "Phone", "kind": "text", "required": True}
    publish(me, application, form(phone, pet))
    first = kit_of(me, application)
    assert first.outdated == []
    if change == "fact":
        contact = next(f for f in me.facts() if f.kind == "contact")
        me.confirm_fact(type(demo_profile().facts()[0])(**contact.content | {"phone": "555"}))
    elif change == "form":
        publish(me, application, form(phone))
    elif change == "resume":
        me.add_document("resume", "new.docx", b"new")
    elif change == "new_answer":
        me.confirm_fact(ApplicationAnswer(question=pet["label"], answer="Rex"))
    else:
        application.job.apply_url = "https://example.com/other"
    assert read_kit(me, application.id).outdated
    with pytest.raises(ValueError, match="Prepare the kit again"):
        export_kit(me, application.id, confirm=first.package.version)
    again = kit_of(me, application)
    assert again.outdated == []
    assert again.package.version == first.package.version + 1


def test_a_kit_can_be_renewed_while_the_candidate_is_dealing_with_it(me, application):
    first = kit_of(me, application)
    move(me, application.id, "handed_over", CANDIDATE)
    me.add_document("resume", "new.docx", b"new")
    assert kit_of(me, application).package.version == first.package.version + 1
    assert application.state == "handed_over"


# --- Sensitive answers and exporting ---


@pytest.fixture
def sensitive(me, application):
    work = {
        "name": "w",
        "label": "Are you authorized to work in the United States?",
        "kind": "text",
        "required": True,
    }
    publish(me, application, form(GENDER, work))
    prepare_kit(me, application.id)
    return application


@pytest.mark.parametrize(
    ("options", "gender", "work"),
    [
        ({}, False, True),
        ({"include_optional": True}, True, True),
        ({"leave_out_required": True}, False, False),
    ],
)
def test_optional_sensitive_answers_are_left_out_unless_included(
    me, sensitive, options, gender, work
):
    _, page = export(me, sensitive, **options)
    assert "Gender" in page  # The question stays, so the candidate knows about it.
    assert ("Prefer not to say" in page) == gender
    assert (">Yes</td>" in page) == work
    event = me.session.scalars(
        me.query(AuditEvent).where(AuditEvent.action == "kit.exported")
    ).one()
    assert ("Gender" in event.detail["sensitive_included"]) == gender
    assert "Prefer not to say" not in str(event.detail)  # Questions, never answers.


def test_nothing_is_written_before_the_warning_is_confirmed(me, sensitive):
    version = latest_package(me, sensitive.id).version
    for wrong in (None, version + 1):
        with pytest.raises(ExportNotConfirmed) as refused:
            export_kit(me, sensitive.id, confirm=wrong)
    text = " ".join(refused.value.warnings)
    assert "not encrypted" in text and "left out: Gender" in text
    assert not (me.documents_dir / "kits").exists()


def test_without_known_questions_sensitive_answers_count_as_optional(me, application):
    prepare_kit(me, application.id)
    _, page = export(me, application)
    assert "195,000" not in page
    assert "Two weeks" in page


def test_the_export_contains_only_what_the_candidate_needs(me, sensitive):
    sensitive.job.title = "Head of <script>alert(1)</script>"
    names, page = export(me, sensitive)
    package = latest_package(me, sensitive.id)
    assert names == [
        "Application.html",
        *(d.filename for d in read_kit(me, sensitive.id).documents),
    ]
    assert "<script" not in page
    for internal in (package.content_hash, "fact_ids", str(me.settings.data_dir)):
        assert internal not in page


def test_kits_cannot_be_saved_in_a_repository(me, sensitive, tmp_path):
    inside = tmp_path / "repository"
    (inside / ".git").mkdir(parents=True)
    version = latest_package(me, sensitive.id).version
    here = inside / "data"
    shutil.copytree(me.settings.documents_dir, here / "documents")
    me.settings = Settings("dev", here, me.settings.database_url)
    with pytest.raises(ValueError, match="cannot be saved inside"):
        export_kit(me, sensitive.id, confirm=version)
    assert not list(here.rglob("*.zip"))


# --- Found in the acceptance review ---


@pytest.mark.parametrize(
    "question",
    [
        "Date of birth", "What is your birthday?", "Social Security Number", "SSN (last 4 digits)",
        "Passport number", "Driver's license number", "Marital status", "Religion", "Sex",
        "Do you have any medical conditions?", "Mental health", "Union membership", "Tax ID",
        "Bank account number", "Emergency contact", "VeteranStatus", "Desired salary",
    ],
)  # fmt: skip
def test_sensitive_wordings_are_recognized(question):
    assert is_sensitive(question)


@pytest.mark.parametrize(
    "question",
    [
        "First name", "Email", "How did you hear about this job?", "Essex office",
        "Do you have experience in the health insurance industry?",
        "Do you have experience with genetic algorithms?",
        "Have you worked with medical claims data?", "Describe your experience with tax reporting",
    ],
)  # fmt: skip
def test_ordinary_questions_are_not_sensitive(question):
    assert not is_sensitive(question)


def test_an_unusual_sensitive_answer_is_named_and_left_out(me, application):
    me.confirm_fact(ApplicationAnswer(question="Date of birth", answer="1 January 1980"))
    publish(me, application, form({"name": "b", "label": "Date of birth", "kind": "text"}))
    prepare_kit(me, application.id)
    with pytest.raises(ExportNotConfirmed) as refused:
        export_kit(me, application.id)
    assert "left out: Date of birth" in " ".join(refused.value.warnings)
    assert "1980" not in export(me, application)[1]


def test_documents_with_the_same_name_do_not_overwrite_each_other(me, application):
    me.add_document("resume", "Morgan-Demo-Cover-Letter.docx", b"the resume")
    approve_letter(me, application.job)
    prepare_kit(me, application.id)
    names, page = export(me, application)
    assert len(names) == len({n.lower() for n in names}) == 3
    assert all(n in page for n in names[1:])


@pytest.mark.parametrize(
    ("place", "expected"),
    [("Remote - United States", "No"), ("Toronto, Canada", None), ("US or Canada", None)],
)
def test_work_rights_are_not_claimed_for_another_country(me, application, place, expected):
    """The candidate may work in the United States only, and saved a general "No"."""
    application.job.location = place
    question = "Will you now or in the future require visa sponsorship?"
    publish(
        me, application, form({"name": "s", "label": question, "kind": "text", "required": True})
    )
    kit = kit_of(me, application)
    assert kit.questions[0].answer == expected
    assert kit.missing == ([] if expected else [question])


def test_an_answer_saved_for_that_country_is_used(me, application):
    application.job.location = "Toronto, Canada"
    question = "Will you now or in the future require visa sponsorship?"
    me.confirm_fact(ApplicationAnswer(question=question, answer="Yes", countries=["Canada"]))
    publish(
        me, application, form({"name": "s", "label": question, "kind": "text", "required": True})
    )
    assert kit_of(me, application).questions[0].answer == "Yes"


def test_a_file_type_the_form_refuses_is_reported(me, application):
    resume = {"name": "r", "label": "Resume", "kind": "file", "required": True, "accept": ".pdf"}
    prepare_package(
        me, application.id, documents=[], answers=[], inspected=True,
        form=form(resume, unanswered_questions=["Resume (accepts .pdf)"]),
    )  # fmt: skip
    assert kit_of(me, application).missing == ["Resume (accepts .pdf)"]
    me.add_document("resume", "cv.pdf", b"pdf")
    kit = kit_of(me, application)
    assert (kit.missing, [d.filename for d in kit.documents]) == ([], ["cv.pdf"])


# --- Command line ---


def test_kit_and_handoff_from_the_command_line(me, application, settings, monkeypatch, capsys):
    monkeypatch.setenv("CAREERPILOT_ENV", "dev")
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(settings.data_dir.parent))
    monkeypatch.setenv("CAREERPILOT_DATABASE_URL", settings.database_url)
    publish(me, application, form(GENDER))
    me.session.commit()
    job = str(application.job_id)

    def cli(*args):
        code = main([args[0], "demo-candidate", *args[1:]])
        me.session.expire_all()
        return code, capsys.readouterr().out

    code, text = cli("kit", job)
    assert code == 0 and "Nothing has been submitted" in text
    code, text = cli("kit", job, "--export")
    assert code == 1 and "left out: Gender" in text and "--confirm 1" in text
    assert not list(settings.data_dir.rglob("*.zip"))
    code, text = cli("kit", job, "--export", "--confirm", "1")
    assert code == 0 and len(list(settings.data_dir.rglob("*.zip"))) == 1
    assert application.state == "shortlisted"

    assert "not dealing with any" in cli("handoff")[1]
    assert cli("handoff", job)[0] == 0
    assert application.state == "handed_over"
    assert f"#{job}" in cli("handoff")[1]
    assert cli("handoff", job, "submitted", "--date", "2026-01-02", "--note", "Ref 1")[0] == 0
    assert application.state == "submitted"
    assert submissions(me)[0].submitted_on.isoformat() == "2026-01-02"
    assert cli("handoff", job, "take")[0] == 2


def test_deleting_the_candidate_deletes_their_kits(me, sensitive):
    version = latest_package(me, sensitive.id).version
    path = export_kit(me, sensitive.id, confirm=version)
    assert path.is_file() and me.settings.data_dir in path.parents
    me.delete_candidate(confirm="demo-candidate")
    assert not path.exists()
