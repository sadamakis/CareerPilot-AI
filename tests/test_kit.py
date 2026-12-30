"""Application kits: complete, honest about what is missing, and careful with sensitive answers."""

import json
import shutil
import zipfile
from pathlib import Path

import pytest
from pdfs import approve_general_resume, approve_letter

from careerpilot.answers import Answer, is_demographic, is_sensitive
from careerpilot.approvals import MISSING, approval_problem
from careerpilot.automation.demo import demo_profile, give_resume
from careerpilot.automation.forms import plan_answers
from careerpilot.cli import main
from careerpilot.db import AuditEvent, ReadinessRecord, utcnow
from careerpilot.history import record_external, submissions
from careerpilot.kit import (
    QUESTION_SOURCES,
    ExportNotConfirmed,
    approved_kit_information,
    export_kit,
    prepare_kit,
    read_kit,
)
from careerpilot.packages import (
    PackageAnswer,
    PackageDeclaration,
    content_of,
    latest_package,
    package_problems,
)
from careerpilot.policy import FormField, FormReport
from careerpilot.readiness import refresh
from careerpilot.resume import profile_from_yaml, profile_to_yaml
from careerpilot.schemas import (
    Accomplishment,
    ApplicationAnswer,
    Certification,
    Education,
    Experience,
    ProfessionalDevelopment,
    ProfessionalMembership,
    ProfileFile,
    Project,
    Publication,
    SalaryExpectation,
    Skill,
    WorkAuthorization,
)
from careerpilot.services import evaluate_jobs
from careerpilot.settings import Settings
from careerpilot.sources.feeds import greenhouse_form
from careerpilot.versions import choose_resume
from careerpilot.workflow import CANDIDATE, move, prepare_package, request_authorization, shortlist
from careerpilot.workspace import CandidateWorkspace, NotFound

RAW = json.loads((Path(__file__).parent / "fixtures" / "greenhouse_form.json").read_text("utf-8"))
GENDER = {"name": "g", "label": "Gender", "kind": "text", "required": True}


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
    assert "uninspected and unknown" in QUESTION_SOURCES[kit.source]
    answers = {q.question: q.answer for q in kit.questions}
    assert answers["Email"] == "morgan.demo@example.com"
    assert answers["Notice period"] == "Two weeks"
    _, page = export(me, application)
    assert "does not establish that the employer's application is complete" in page


def test_application_review_keeps_provenance_out_of_export(me, application):
    kit = kit_of(me, application)
    contact = next(f for f in me.facts("verified") if f.kind == "contact")
    email = next(q for q in kit.questions if q.question == "Email")
    assert email.fact_ids == (contact.id,)

    _, page = export(me, application)
    assert "Supporting My Facts IDs" not in page
    assert "fact_ids" not in page
    assert f"Supporting My Facts IDs: {contact.id}" not in page


def test_copy_ready_information_is_complete_confirmed_and_candidate_scoped(
    me, application, session
):
    earlier = me.confirm_fact(
        Experience(
            title="Analyst", company="Fictional Lighthouse", start="2020-01",
            responsibilities=["Reviewed fictional records."],
            technologies=["Python"],
        )
    )
    me.confirm_fact(
        Experience(
            title="Director", company="Fictional Lighthouse", start="2023-01",
            leadership=["Mentored four fictional analysts."],
            technologies=["SQL"],
            methodologies=["Peer review"],
        )
    )
    company_accomplishment = me.confirm_fact(
        Accomplishment(
            text="Improved fictional reporting accuracy by 12 percent.",
            company="Fictional Lighthouse",
        )
    )
    me.confirm_fact(
        Education(
            level="master", field="Fictional Data Science", institution="Northglass University",
            completion_year=2022,
        )
    )
    me.confirm_fact(Certification(name="Fictional Data Credential"))
    me.confirm_fact(ProfessionalDevelopment(course_title="Fictional Mapping Methods"))
    me.confirm_fact(Publication(title="Fictional Lantern Review"))
    me.confirm_fact(Publication(title="Fictional Harbor Methods"))
    me.confirm_fact(Project(name="Fictional Tide Map", technologies=["GIS"]))
    me.confirm_fact(ProfessionalMembership(name="Fictional Cartography Society"))
    me.confirm_fact(
        WorkAuthorization(
            country="United States", authorized=True, needs_sponsorship=False
        )
    )
    me.confirm_fact(SalaryExpectation(amount=120000, currency="USD", period="year"))
    me.confirm_fact(
        ApplicationAnswer(
            question="Why do you want to work for Fictional Employer?",
            answer="I value its fictional research program.",
            employers=["Fictional Employer"],
            countries=["United States"],
        )
    )
    unconfirmed = me.add_fact(
        Project(name="Unconfirmed Fictional Project", description="Not verified."),
        "test",
    )
    other = CandidateWorkspace.import_profile(
        session,
        ProfileFile(slug="other-fictional-kit-candidate", name="Other Fictional Candidate"),
        me.settings,
        confirm_facts=True,
    )
    other_fact = other.confirm_fact(Skill(name="Other candidate's fictional skill"))

    kit = kit_of(me, application)
    info = kit.information
    labels = [item.label for item in info]
    all_ids = {fact_id for item in info for fact_id in item.fact_ids}

    assert any(item.label == "Director — Fictional Lighthouse" for item in info)
    role = next(item for item in info if item.label == "Director — Fictional Lighthouse")
    assert "Leadership experience: Mentored four fictional analysts." in role.value
    assert "Technologies: SQL" in role.value
    assert "Methodologies: Peer review" in role.value
    assert "Northglass University" in "\n".join(item.value for item in info)
    assert "Fictional Data Credential" in labels
    assert "Fictional Mapping Methods" in labels
    assert labels.count("Fictional Lantern Review") == 1
    assert labels.count("Fictional Harbor Methods") == 1
    ambiguous = next(item for item in info if item.fact_ids == [company_accomplishment.id])
    assert ambiguous.needs_review and "role not identified" in ambiguous.label
    assert earlier.id not in ambiguous.fact_ids
    assert unconfirmed.id not in all_ids and other_fact.id not in all_ids
    assert any(
        item.applicability == ["Employer: Fictional Employer", "Country: United States"]
        for item in info
    )
    assert {fact.id for fact in me.facts("verified")} >= all_ids


def test_kit_includes_four_employment_records_and_three_degrees(me, application):
    roles = [
        me.confirm_fact(
            Experience(
                title=f"Fictional Role {n}", company=f"Fictional Employer {n}", start=f"20{n:02}-01",
                responsibilities=[f"Fictional responsibility {n}"],
            )
        )
        for n in range(10, 14)
    ]
    degrees = [
        me.confirm_fact(
            Education(level=level, institution=f"Fictional University {n}", completion_year=2000 + n)
        )
        for n, level in enumerate(("bachelor", "master", "doctorate"), start=1)
    ]

    information = kit_of(me, application).information
    for role in roles:
        item = next(item for item in information if item.fact_ids == [role.id])
        assert role.content["company"] in item.label
        assert role.content["title"] in item.label
        assert role.content["responsibilities"][0] in item.value
    for degree in degrees:
        item = next(item for item in information if item.fact_ids == [degree.id])
        assert degree.content["institution"] in item.value
        assert str(degree.content["completion_year"]) in item.value


def test_fact_changes_make_the_application_kit_stale_without_changing_history(me, application):
    role = me.confirm_fact(
        Experience(
            title="Research Lead", company="Fictional Shoreline Group", start="2021-01",
            responsibilities=["Reviewed fictional records."],
        )
    )
    kit = kit_of(me, application)
    state = application.state
    assessment = dict(application.job.evaluation.result)
    history = submissions(me)

    me.correct_fact(
        role.id,
        Experience(
            title="Research Lead", company="Fictional Shoreline Group", start="2021-01",
            responsibilities=["Reviewed corrected fictional records."],
        ),
    )

    problems = package_problems(me, kit.package, application.job)
    assert "Your confirmed candidate information has changed" in problems
    assert "Your confirmed candidate information has changed" in read_kit(
        me, application.id
    ).outdated
    assert (application.state, application.job.evaluation.result, submissions(me)) == (
        state,
        assessment,
        history,
    )

    renewed = kit_of(me, application)
    assert renewed.package.version == kit.package.version + 1
    assert any(
        "Reviewed corrected fictional records." in item.value
        for item in renewed.information
    )


def test_demographic_information_is_not_profile_exported_or_included_without_opt_in(
    me, application, session
):
    gender = next(f for f in me.facts("verified") if f.kind == "answer" and f.content["question"] == "Gender")
    assert is_demographic(gender.content["question"])

    kit_of(me, application)
    _, default_page = export(me, application)
    _, other_sensitive_page = export(me, application, include_optional=True)
    _, included_page = export(me, application, include_demographic=True)
    assert "Prefer not to say" not in default_page
    assert "Prefer not to say" not in other_sensitive_page
    assert "Prefer not to say" in included_page
    assert "Supporting My Facts IDs" not in included_page
    assert "fact_ids" not in included_page

    profile_text = profile_to_yaml(me.profile_file())
    assert "Prefer not to say" not in profile_text
    CandidateWorkspace.import_profile(
        session,
        profile_from_yaml(profile_text),
        me.settings,
        complete=True,
    )
    assert any(f.id == gender.id and f.status == "verified" for f in me.facts())
    assert read_kit(me, application.id).outdated == []


def test_demographic_topic_protects_answer_even_when_question_is_generic(me, application, session):
    fact = me.confirm_fact(
        ApplicationAnswer(
            question="Disclosure choice", topic="Demographic survey",
            answer="Fictional protected response",
        )
    )
    publish(me, application, form({"name": "d", "label": "Disclosure choice", "kind": "text"}))
    kit = kit_of(me, application)
    item = next(item for item in kit.information if fact.id in item.fact_ids)
    answer = next(q for q in kit.questions if q.question == "Disclosure choice")

    assert item.demographic and item.sensitive and answer.demographic and answer.sensitive
    profile_text = profile_to_yaml(me.profile_file())
    assert "Fictional protected response" not in profile_text
    CandidateWorkspace.import_profile(session, profile_from_yaml(profile_text), me.settings, complete=True)
    assert any(saved.id == fact.id and saved.status == "verified" for saved in me.facts())
    assert "Fictional protected response" not in export(me, application, include_optional=True)[1]
    assert "Fictional protected response" in export(me, application, include_demographic=True)[1]


def test_automatic_planning_excludes_saved_and_interpreted_demographics(me):
    protected = me.confirm_fact(
        ApplicationAnswer(
            question="Disclosure choice", topic="Demographic survey", answer="Fictional response"
        )
    )
    me.confirm_fact(
        ApplicationAnswer(
            question="I consent to disclosure", topic="Demographic survey", answer="Yes"
        )
    )
    fields = form(
        GENDER,
        {"name": "d", "label": "Disclosure choice", "kind": "text", "required": True},
        {"name": "i", "label": "Other question", "kind": "text", "required": True},
        {"name": "e", "label": "Email", "kind": "text", "required": True},
        {"name": "c", "label": "I consent to disclose my race", "kind": "checkbox",
         "required": True},
        {"name": "d2", "label": "I consent to disclosure", "kind": "checkbox", "required": True},
    )
    interpreted = []

    def interpret(item):
        interpreted.append(item.label)
        return Answer(("Fictional response",), (protected.id,), source="ai")

    plan = plan_answers(fields, me.facts("verified"), interpret=interpret)
    assert [answer.question for answer in plan.answers] == ["Email"]
    assert set(plan.form.unanswered_questions) == {
        "Gender", "Disclosure choice", "Other question", "I consent to disclose my race",
        "I consent to disclosure",
    }
    assert plan.declarations == []
    assert interpreted == ["Other question"]
    manual = plan_answers(fields, me.facts("verified"), manual_kit=True)
    assert {answer.question for answer in manual.answers} >= {"Gender", "Disclosure choice"}


def test_preexisting_demographic_package_is_blocked_for_automation(me, application):
    gender = next(
        f for f in me.facts("verified") if f.kind == "answer" and f.content["question"] == "Gender"
    )
    package = prepare_package(
        me, application.id, documents=[],
        answers=[PackageAnswer(field="g", question="Gender", answer="Prefer not to say",
                               fact_ids=[gender.id])],
        form=form(GENDER), inspected=True,
    )
    assert "Demographic answers are not authorized for automatic completion" in package_problems(
        me, package, application.job
    )
    assert "Demographic answers are not authorized for automatic completion" not in package_problems(
        me, package, application.job, by_person=True
    )
    declaration = "I consent to disclose my race"
    package = prepare_package(
        me, application.id, documents=[], answers=[],
        declarations=[PackageDeclaration(field="c", text=declaration)],
        form=form(declarations=[declaration]), inspected=True,
    )
    assert "Demographic answers are not authorized for automatic completion" in package_problems(
        me, package, application.job
    )


def test_manual_kit_approval_is_scoped_filtered_and_stale_safe(me, application, session):
    role = me.confirm_fact(
        Experience(
            title="Fictional Lead", company="Fictional Harbor", start="2021-01",
            employment_status="Contract",
        )
    )
    publish(me, application, form(GENDER))
    kit = kit_of(me, application)
    assert approved_kit_information(me, application.id) is None

    export(me, application)
    approved = approved_kit_information(me, application.id)
    assert approved is not None
    assert approved.package_hash == kit.package.content_hash
    role_info = next(item for item in approved.information if item.fact_ids == [role.id])
    assert role_info.value.count("Employment status: Contract") == 1
    assert "Employment status" not in role_info.not_recorded
    assert not any(item.demographic for item in approved.information)
    assert not any(item.demographic for item in approved.answers)
    assert "Gender" in approved.missing
    assert approval_problem(me, application, application.job, kit.package) == MISSING

    other = CandidateWorkspace.import_profile(
        session, ProfileFile(slug="another-fictional", name="Another Fictional"), me.settings
    )
    with pytest.raises(NotFound):
        approved_kit_information(other, application.id)
    export(me, application, include_demographic=True)
    approved = approved_kit_information(me, application.id)
    assert approved is not None
    assert any(item.demographic for item in approved.information)
    assert any(item.demographic for item in approved.answers)
    export(me, application)
    approved = approved_kit_information(me, application.id)
    assert approved is not None and not any(item.demographic for item in approved.information)
    publish(
        me, application,
        form(GENDER, {"name": "new", "label": "New required question", "kind": "text",
                      "required": True}),
    )
    assert approved_kit_information(me, application.id) is None
    kit_of(me, application)
    export(me, application)
    me.correct_fact(
        role.id,
        Experience(title="Fictional Lead", company="Fictional Harbor", start="2021-01",
                   employment_status="Full-time"),
    )
    assert approved_kit_information(me, application.id) is None


def test_company_accomplishment_without_a_matching_role_keeps_its_employer(me, application):
    fact = me.confirm_fact(
        Accomplishment(text="Improved fictional reporting.", company="Fictional Unlisted Employer")
    )
    item = next(item for item in kit_of(me, application).information if fact.id in item.fact_ids)
    assert "Fictional Unlisted Employer" in item.label
    assert item.needs_review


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
        ({"include_optional": True}, False, True),
        ({"include_demographic": True}, True, True),
        ({"leave_out_required": True}, False, False),
    ],
)
def test_demographic_answers_require_separate_explicit_inclusion(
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
    assert "Prefer not to say" not in text
    code, text = cli("kit", job, "--include-demographic")
    assert code == 0 and "Prefer not to say" in text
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
