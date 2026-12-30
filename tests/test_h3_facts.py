from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from careerpilot.answers import JobContext, find_answer
from careerpilot.dashboard.facts import _content
from careerpilot.db import ReadinessRecord, utcnow
from careerpilot.history import submissions
from careerpilot.kit import prepare_kit, read_kit
from careerpilot.packages import content_of, latest_package
from careerpilot.policy import FormField, FormReport
from careerpilot.resume import profile_from_yaml, profile_to_yaml
from careerpilot.schemas import (
    Accomplishment,
    Certification,
    Education,
    Experience,
    ProfessionalDevelopment,
    ProfessionalMembership,
    ProfileFile,
    Project,
    Publication,
    Skill,
)
from careerpilot.versions import choose_resume
from careerpilot.workspace import CandidateWorkspace


def test_structured_histories_round_trip_through_profile_file(ws):
    ws.confirm_fact(
        Education(
            level="master", field="Public Policy", institution="Northglass University",
            start_year=2018, completion_year=2020,
        )
    )
    ws.confirm_fact(
        ProfessionalMembership(
            name="Fictional Data Society", role="Member", start_year=2021,
            status="active",
        )
    )
    ws.confirm_fact(
        Project(
            name="Harbor Lantern", role="Project lead", start_year=2022,
            description="Mapped fictional coastal infrastructure.",
            technologies=["Python", "GIS"], accomplishments=["Published a sample map"],
        )
    )

    profile = profile_from_yaml(profile_to_yaml(ws.profile_file()))
    education = next(
        item for item in profile.education if item.institution == "Northglass University"
    )
    membership, = profile.professional_memberships
    project, = profile.projects
    assert (education.institution, education.start_year, education.completion_year) == (
        "Northglass University", 2018, 2020,
    )
    assert (membership.name, membership.role, membership.status) == (
        "Fictional Data Society", "Member", "active",
    )
    assert project.name == "Harbor Lantern"
    assert project.technologies == ["Python", "GIS"]
    assert project.accomplishments == ["Published a sample map"]


def test_new_fact_types_remain_candidate_scoped(ws):
    membership = ws.confirm_fact(ProfessionalMembership(name="Fictional Data Society"))
    project = ws.confirm_fact(
        Project(name="Harbor Lantern", description="A fictional research project.")
    )
    other = CandidateWorkspace.import_profile(
        ws.session,
        ProfileFile(slug="other-fictional-candidate", name="Other Fictional Candidate"),
        ws.settings,
        confirm_facts=True,
    )

    assert membership in ws.facts("verified")
    assert project in ws.facts("verified")
    assert not any(f.kind in {"professional_membership", "project"} for f in other.facts())


@pytest.mark.parametrize(
    ("model", "values"),
    [
        (
            Education,
            {
                "level": "bachelor", "institution": "Westglass College",
                "start_year": 2022, "completion_year": 2020,
            },
        ),
        (
            ProfessionalMembership,
            {"name": "Fictional Data Society", "start_year": 2023, "end_year": 2021},
        ),
        (Project, {"name": "Harbor Lantern", "start_year": 2023, "end_year": 2022}),
    ],
)
def test_structured_record_dates_must_be_ordered(model, values):
    with pytest.raises(ValidationError):
        model.model_validate(values)


def test_manual_fact_entry_parses_years_and_rejects_invalid_project_details():
    education = _content(
        "education",
        {
            "level": "master", "institution": "Northglass University",
            "start_year": "2018", "completion_year": "2020",
        },
    )
    membership = _content(
        "professional_membership",
        {"name": "Fictional Data Society", "start_year": "2021", "end_year": ""},
    )
    project = _content(
        "project",
        {
            "name": "Harbor Index", "description": "Mapped fictional records.",
            "start_year": "2022", "end_year": "",
        },
    )
    course = _content(
        "professional_development",
        {"course_title": "Coastal Data Methods", "completion_year": ""},
    )
    publication = _content(
        "publication", {"title": "Quiet Lanterns", "year": ""},
    )
    assert education.start_year == 2018 and education.completion_year == 2020
    assert membership.start_year == 2021 and membership.end_year is None
    assert project.start_year == 2022 and project.description == "Mapped fictional records."
    assert course.completion_year is None and publication.year is None
    with pytest.raises(ValueError, match="Add a project description"):
        _content(
            "project",
            {"name": "Empty project", "description": "", "accomplishments": []},
        )
    with pytest.raises(ValueError, match="Start year must be a four-digit year"):
        _content(
            "education",
            {"level": "master", "institution": "Northglass University", "start_year": "soon"},
        )


def test_detailed_employment_facts_round_trip_through_profile_file(ws):
    ws.confirm_fact(
        Experience(
            title="Research Lead", company="Fictional Glass Harbor", start=date(2021, 1, 1),
            employment_status="Full-time",
            responsibilities=["Reviewed fictional coastal records."],
            leadership=["Mentored four fictional analysts."],
            technologies=["Python", "GIS"],
            methodologies=["Agile", "Peer review"],
            highlights=["Reduced fictional processing time by 18 percent."],
        )
    )

    profile = profile_from_yaml(profile_to_yaml(ws.profile_file()))
    [role] = [
        item for item in profile.experience if item.company == "Fictional Glass Harbor"
    ]

    assert role.responsibilities == ["Reviewed fictional coastal records."]
    assert role.leadership == ["Mentored four fictional analysts."]
    assert role.technologies == ["Python", "GIS"]
    assert role.methodologies == ["Agile", "Peer review"]
    assert role.highlights == ["Reduced fictional processing time by 18 percent."]
    assert role.employment_status == "Full-time"
    with pytest.raises(ValueError, match="Employment status cannot be blank"):
        Experience(
            title="Fictional role", company="Fictional company", start="2021",
            employment_status="  ",
        )


def test_confirmed_facts_map_to_the_correct_numbered_fields(ws):
    first_role = ws.confirm_fact(
        Experience(
            title="Analyst", company="Fictional Tidal Group", start=date(2020, 1, 1),
            highlights=["Reduced review time by 20 percent"],
            responsibilities=["Reviewed fictional records."],
            leadership=["Mentored fictional colleagues."],
            technologies=["Python"],
            methodologies=["Agile"],
            employment_status="Contract",
        )
    )
    second_role = ws.confirm_fact(
        Experience(
            title="Senior Analyst", company="Fictional Beacon Works", start=date(2022, 1, 1),
        )
    )
    accomplishment = ws.confirm_fact(
        Accomplishment(
            text="Raised fictional reporting accuracy by 12 percent.",
            company="Fictional Beacon Works",
        )
    )
    unassigned_accomplishment = ws.confirm_fact(
        Accomplishment(text="Unassigned fictional achievement.")
    )
    first_education = ws.confirm_fact(
        Education(
            level="bachelor", institution="Westglass College", completion_year=2015,
        )
    )
    second_education = ws.confirm_fact(
        Education(
            level="master", institution="Northglass University", completion_year=2018,
        )
    )
    certification = ws.confirm_fact(
        Certification(
            name="Fictional Safety Credential", organization="Fictional Standards Board",
            issue_date="2021-04",
        )
    )
    course = ws.confirm_fact(
        ProfessionalDevelopment(
            course_title="Coastal Data Methods", provider="Fictional Learning Lab",
            completion_year=2023,
        )
    )
    publication = ws.confirm_fact(
        Publication(
            title="Quiet Lanterns", authors=["R. Example", "T. Fiction"], year=2022,
            publication_name="Journal of Fictional Systems", volume="7", pages="10-18",
        )
    )
    membership = ws.confirm_fact(
        ProfessionalMembership(
            name="Fictional Data Society", role="Member", start_year=2021,
            status="active",
        )
    )
    skill = ws.confirm_fact(Skill(name="Fictional SQL", years=5))
    first_project = ws.confirm_fact(
        Project(name="Beacon Map", description="Created a map.", technologies=["Python"])
    )
    second_project = ws.confirm_fact(Project(name="Harbor Index"))
    unconfirmed = ws.add_fact(
        Project(name="Unconfirmed Project", description="Not candidate-confirmed."),
        "test",
    )
    assert unconfirmed.status == "unverified"
    assert unconfirmed not in ws.facts("verified")

    cases = [
        ("Employment History 1 Employer", "Fictional Beacon Works", second_role.id),
        ("Employment History 2 Job Title", "Analyst", first_role.id),
        ("Employment History 2 Responsibilities", "Reviewed fictional records.", first_role.id),
        ("Employment History 2 Leadership", "Mentored fictional colleagues.", first_role.id),
        ("Employment History 2 Technologies", "Python", first_role.id),
        ("Employment History 2 Methodologies", "Agile", first_role.id),
        ("Employment History 2 Employment Status", "Contract", first_role.id),
        ("Education 1 Institution", "Northglass University", second_education.id),
        ("Education 2 Degree", "Bachelor", first_education.id),
        ("Education 1 Graduation Year", "2018", second_education.id),
        ("Certification 1 Issuer", "Fictional Standards Board", certification.id),
        ("Course 1 Provider", "Fictional Learning Lab", course.id),
        ("Course 1 Completion Year", "2023", course.id),
        ("Publication 1", "Quiet Lanterns", publication.id),
        ("Publication 1 Journal", "Journal of Fictional Systems", publication.id),
        ("Publication 1 Authors", "R. Example; T. Fiction", publication.id),
        (
            "Publications",
            "R. Example, T. Fiction; Quiet Lanterns; 2022; "
            "Journal of Fictional Systems; vol. 7; pp. 10-18",
            publication.id,
        ),
        ("Professional Membership 1 Role", "Member", membership.id),
        ("Professional Membership 1", "Fictional Data Society", membership.id),
        ("Skills", "Fictional SQL", skill.id),
        ("Project 1", "Beacon Map", first_project.id),
        ("Project 1 Technologies", "Python", first_project.id),
        ("Project 2", "Harbor Index", second_project.id),
    ]
    confirmed = [
        first_role, second_role, first_education, second_education, certification, course,
        publication, membership, skill, first_project, second_project,
    ]
    for label, expected_value, expected_fact_id in cases:
        answer = find_answer(
            FormField(name=label, label=label, kind="text"), confirmed, JobContext()
        )
        assert answer is not None, label
        assert answer.values == (expected_value,)
        assert answer.fact_ids == (expected_fact_id,)

    for label in ("Employment History 1 Employment Status", "Current employment status"):
        assert find_answer(
            FormField(name=label, label=label, kind="text"), confirmed, JobContext()
        ) is None

    achievement_answer = find_answer(
        FormField(
            name="achievement", label="Employment History 1 Accomplishments", kind="text"
        ),
        [first_role, second_role, accomplishment, unassigned_accomplishment],
        JobContext(),
    )
    assert achievement_answer is not None
    assert achievement_answer.values == ("Raised fictional reporting accuracy by 12 percent.",)
    assert achievement_answer.fact_ids == (second_role.id, accomplishment.id)

    school_leadership = find_answer(
        FormField(
            name="school_leadership",
            label="How many years of school leadership experience?",
            kind="text",
        ),
        confirmed,
        JobContext(),
    )
    assert school_leadership is None

    unanswered = find_answer(
        FormField(
            name="unknown", label="What is your preferred underwater instrument?",
            kind="text", required=True,
        ),
        confirmed,
        JobContext(),
    )
    assert unanswered is None


def test_company_accomplishment_is_not_assigned_between_same_employer_roles(ws):
    earlier = ws.confirm_fact(
        Experience(
            title="Analyst", company="Fictional Beacon Works", start=date(2020, 1, 1),
            highlights=["Reviewed fictional records."],
        )
    )
    later = ws.confirm_fact(
        Experience(
            title="Director", company="Fictional Beacon Works", start=date(2023, 1, 1),
            highlights=["Led a fictional team."],
        )
    )
    employer_accomplishment = ws.confirm_fact(
        Accomplishment(
            text="Improved fictional reporting accuracy by 12 percent.",
            company="Fictional Beacon Works",
        )
    )

    answer = find_answer(
        FormField(
            name="employment_1_accomplishments",
            label="Employment History 1 Accomplishments",
            kind="text",
        ),
        [earlier, later, employer_accomplishment],
        JobContext(),
    )

    assert answer is not None
    assert answer.values == ("Led a fictional team.",)
    assert answer.fact_ids == (later.id,)


@pytest.mark.parametrize(
    "label",
    [
        "Employer or school name",
        "What degree and institution did you attend?",
        "Describe your education and employment history",
        "List your certifications and courses",
        "List your previous 2 employers",
        "What were your last 3 employers?",
        "Employer 1 and Employer 2",
    ],
)
def test_ambiguous_mixed_category_and_multi_employer_fields_stay_unanswered(ws, label):
    ws.confirm_fact(
        Experience(
            title="Analyst", company="Fictional Tidal Group", start=date(2020, 1, 1),
        )
    )
    ws.confirm_fact(
        Experience(
            title="Director", company="Fictional Beacon Works", start=date(2023, 1, 1),
        )
    )
    ws.confirm_fact(
        Education(
            level="master", institution="Northglass University", completion_year=2021,
        )
    )
    ws.confirm_fact(Certification(name="Fictional Safety Credential"))
    ws.confirm_fact(
        ProfessionalDevelopment(course_title="Coastal Data Methods")
    )
    facts = ws.facts("verified")

    assert find_answer(
        FormField(name=label, label=label, kind="text"), facts, JobContext()
    ) is None


def test_highest_degree_uses_degree_level_not_completion_date(ws):
    newer_master = ws.confirm_fact(
        Education(
            level="master", institution="Northglass University", completion_year=2024,
        )
    )
    older_doctorate = ws.confirm_fact(
        Education(
            level="doctorate", institution="Westglass Institute", completion_year=2017,
        )
    )

    answer = find_answer(
        FormField(name="highest_degree", label="What is your highest degree?", kind="text"),
        [newer_master, older_doctorate],
        JobContext(),
    )
    assert answer is not None
    assert answer.values == ("Doctorate",)
    assert answer.fact_ids == (older_doctorate.id,)

    institution = find_answer(
        FormField(
            name="highest_degree_school",
            label="Which institution awarded your highest degree?",
            kind="text",
        ),
        [newer_master, older_doctorate],
        JobContext(),
    )
    assert institution is not None
    assert institution.values == ("Westglass Institute",)
    assert institution.fact_ids == (older_doctorate.id,)


def test_application_kit_uses_confirmed_facts_and_preserves_original_resume(
    ws, application,
):
    employer = ws.confirm_fact(
        Experience(
            title="Data Analyst", company="Fictional Beacon Works", start=date(2022, 1, 1),
            highlights=["Improved fictional reporting accuracy"],
        )
    )
    education = ws.confirm_fact(
        Education(
            level="master", institution="Northglass University", completion_year=2020,
        )
    )
    project = ws.confirm_fact(
        Project(
            name="Harbor Index", description="Organized fictional public records.",
        )
    )
    unconfirmed = ws.add_fact(
        Project(name="Draft Project", description="Not yet confirmed."), "test"
    )
    original_bytes = b"fictional original resume; do not modify"
    original = ws.add_document("resume", "Original-Fictional.docx", original_bytes)
    choose_resume(ws, original)

    record = ws.session.scalar(
        ws.query(ReadinessRecord).where(ReadinessRecord.job_id == application.job_id)
    )
    if record is None:
        record = ReadinessRecord(
            candidate_id=ws.candidate.id, job_id=application.job_id
        )
        ws.session.add(record)
    record.published_form = FormReport(
        fields=[
            FormField(
                name="employer", label="Employment History 1 Employer",
                kind="text", required=True,
            ),
            FormField(
                name="education", label="Education 1 Institution",
                kind="text", required=True,
            ),
            FormField(name="project", label="Project 1", kind="text", required=True),
            FormField(name="unconfirmed", label="Project 2", kind="text", required=True),
            FormField(
                name="unknown", label="Preferred underwater instrument",
                kind="text", required=True,
            ),
            FormField(name="resume", label="Resume", kind="file", required=True),
        ]
    ).model_dump(mode="json")
    record.form_read_at = utcnow()
    ws.session.flush()

    application_state = application.state
    submitted_at = application.submitted_at
    application_history = submissions(ws)
    prepare_kit(ws, application.id)

    package = latest_package(ws, application.id)
    content = content_of(package)
    kit = read_kit(ws, application.id)
    answers = {answer.field: answer for answer in content.answers}
    assert answers["employer"].answer == "Fictional Beacon Works"
    assert answers["employer"].fact_ids == [employer.id]
    assert answers["education"].answer == "Northglass University"
    assert answers["education"].fact_ids == [education.id]
    assert answers["project"].answer == "Harbor Index"
    assert answers["project"].fact_ids == [project.id]
    assert "unconfirmed" not in answers
    assert unconfirmed.id not in {
        fact_id for answer in content.answers for fact_id in answer.fact_ids
    }
    assert any("Preferred underwater instrument" in question for question in kit.missing)
    included_resume = next(document for document in content.documents if document.kind == "resume")
    assert included_resume.document_id == original.id
    assert original.sha256 == included_resume.sha256
    assert Path(original.stored_path).read_bytes() == original_bytes
    assert application.state == application_state
    assert submitted_at is None and application.submitted_at is None
    assert submissions(ws) == application_history
