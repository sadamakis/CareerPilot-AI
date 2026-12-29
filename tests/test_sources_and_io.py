import io
import json

import httpx
import openpyxl
import pytest
from docx import Document

from careerpilot.cli import main
from careerpilot.reporting import export_workbook
from careerpilot.resume import UnreadableResume, draft_profile, profile_from_yaml, read_resume
from careerpilot.schemas import AdzunaSearch
from careerpilot.services import add_links, discover
from careerpilot.sources.feeds import Adzuna, GreenhouseBoard, LeverSite
from careerpilot.sources.http import AccessNotAllowed, get_json, make_client
from careerpilot.sources.links import canonical_url, links_from_email, resolve_link

GREENHOUSE_JOB = {
    "id": 7,
    "title": "Director, Analytics",
    "location": {"name": "Remote - United States"},
    "absolute_url": "https://boards.greenhouse.io/acme/jobs/7",
    "content": "&lt;h3&gt;Requirements&lt;/h3&gt;&lt;ul&gt;&lt;li&gt;SQL&lt;/li&gt;&lt;/ul&gt;",
    "updated_at": "2026-01-14T10:55:28-05:00",
}


def fake_client(routes: dict, seen: list | None = None):
    """A client that answers only the given URLs (matched without the query string)."""

    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(str(request.url))
        answer = routes.get(str(request.url.copy_with(query=None)))
        if answer is None:
            return httpx.Response(404)
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, json=answer)

    return make_client(httpx.MockTransport(handle))


def test_greenhouse_and_lever_postings():
    client = fake_client(
        {
            "https://boards-api.greenhouse.io/v1/boards/acme": {"name": "Acme"},
            "https://boards-api.greenhouse.io/v1/boards/acme/jobs": {"jobs": [GREENHOUSE_JOB]},
            "https://api.lever.co/v0/postings/acme": [
                {
                    "id": "abc",
                    "text": "Head of Data",
                    "categories": {"location": "Tampa", "commitment": "Full-time"},
                    "description": "<div>Hello</div>",
                    "lists": [{"text": "Requirements", "content": "<li>Python</li>"}],
                    "workplaceType": "on-site",
                    "salaryRange": {
                        "min": 1,
                        "max": 2,
                        "currency": "USD",
                        "interval": "per-year-salary",
                    },
                }
            ],
        }
    )
    [job] = GreenhouseBoard(client, "acme").fetch()
    assert (job.company, job.description) == ("Acme", "## Requirements\n- SQL")
    [job] = LeverSite(client, "acme").fetch()
    assert job.description == "Hello\n## Requirements\n- Python"
    assert (job.arrangement, job.employment_type) == ("onsite", "permanent")
    assert job.salary.period == "year"


def test_adzuna_snippets_are_incomplete_and_guessed_pay_is_ignored():
    raw = {
        "id": 1,
        "title": "<strong>Director</strong>",
        "description": "Snippet",
        "salary_min": 100000,
        "salary_is_predicted": "1",
    }
    client = fake_client({"https://api.adzuna.com/v1/api/jobs/us/search/1": {"results": [raw]}})
    [job] = Adzuna(client, AdzunaSearch(what="director"), "id", "key").fetch()
    assert job.salary is None
    assert not job.description_complete


def test_one_failing_source_does_not_stop_others_or_leak_keys(ws):
    client = fake_client(
        {
            "https://boards-api.greenhouse.io/v1/boards/acme": {"name": "Acme"},
            "https://boards-api.greenhouse.io/v1/boards/acme/jobs": {"jobs": [GREENHOUSE_JOB]},
        }
    )
    broken = Adzuna(client, AdzunaSearch(what="x"), "id", "SECRET")
    failed, ok = discover(ws, [broken, GreenhouseBoard(client, "acme")])
    assert failed.error and "SECRET" not in failed.error
    assert (ok.new, ok.error) == (1, None)
    [again] = discover(ws, [GreenhouseBoard(client, "acme")])
    assert (again.kept, again.new) == (1, 0)
    assert ws.jobs()[0].evaluation


def test_rate_limits_are_respected():
    answers = iter([httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(200, json=1)])
    waits = []
    client = make_client(httpx.MockTransport(lambda _: next(answers)))
    assert get_json(client, "https://api.example.com/x", sleep=waits.append) == 1
    assert waits == [7]


# --- Access rules ---


@pytest.mark.parametrize(
    "url",
    [
        "https://www.linkedin.com/jobs/view/1",
        "https://uk.indeed.com/viewjob?jk=1",
        "http://localhost:8501/",
        "http://192.168.1.1/",
        "http://169.254.169.254/latest",
    ],
)
def test_forbidden_hosts_are_never_contacted(url):
    seen = []
    with pytest.raises(AccessNotAllowed):
        fake_client({}, seen).get(url)
    assert seen == []


def test_linkedin_link_becomes_a_lead_without_a_request(ws):
    seen = []
    url = "https://www.linkedin.com/comm/jobs/view/director-at-acme-12345?trk=x&otpToken=secret"
    [(job, reason)] = add_links(ws, {url: "Director of Data"}, fake_client({}, seen))
    assert seen == []
    assert job.url == "https://www.linkedin.com/jobs/view/12345/"
    assert (job.title, job.description_complete) == ("Director of Data", False)
    assert "prohibits" in reason


def test_redirect_to_linkedin_is_not_followed():
    seen = []
    redirect = httpx.Response(302, headers={"Location": "https://www.linkedin.com/jobs/view/1"})
    job, reason = resolve_link(
        "https://jobs.example.com/1", fake_client({"https://jobs.example.com/1": redirect}, seen)
    )
    assert not job.description_complete and "linkedin" in reason
    assert not any("linkedin" in u for u in seen)


def test_robots_txt_is_respected():
    robots = httpx.Response(200, text="User-agent: *\nDisallow: /")
    seen = []
    client = fake_client({"https://jobs.example.com/robots.txt": robots}, seen)
    _, reason = resolve_link("https://jobs.example.com/1", client)
    assert "robots.txt" in reason
    assert seen == ["https://jobs.example.com/robots.txt"]


def test_employer_page_with_structured_data():
    data = {
        "@graph": [
            {
                "@type": "JobPosting",
                "title": "Head of Analytics",
                "description": "<p>Lead the team</p>",
                "hiringOrganization": {"name": "Acme"},
                "jobLocation": {"address": {"addressLocality": "Tampa", "addressRegion": "FL"}},
                "baseSalary": {
                    "currency": "USD",
                    "value": {"minValue": 1, "maxValue": 2, "unitText": "YEAR"},
                },
                "employmentType": ["FULL_TIME"],
            }
        ]
    }
    html = f'<script type="application/ld+json">{json.dumps(data)}</script>'
    page = httpx.Response(200, text=html)
    job, reason = resolve_link(
        "https://careers.example.com/1?utm_source=x&id=5",
        fake_client({"https://careers.example.com/1": page}),
    )
    assert reason is None
    assert (job.company, job.location, job.employment_type) == ("Acme", "Tampa, FL", "permanent")
    assert job.url == "https://careers.example.com/1?id=5"


def test_tracking_is_removed_but_job_parameters_stay():
    assert canonical_url("https://x.com/j?gh_jid=5&ref=a&reference=9") == (
        "https://x.com/j?gh_jid=5&reference=9"
    )


def test_alert_email_links():
    raw = (
        b"Subject: Jobs\r\nMIME-Version: 1.0\r\nContent-Type: text/html; charset=utf-8\r\n\r\n"
        b'<a href="https://www.linkedin.com/comm/jobs/view/55?trk=a"><img></a>'
        b'<a href="https://www.linkedin.com/comm/jobs/view/55?trk=b">Director of  Data</a>'
        b'<a href="https://www.linkedin.com/comm/jobs/view/55?trk=c">View job</a>'
        b'<a href="https://www.linkedin.com/psettings/unsubscribe">Unsubscribe</a>'
    )
    assert links_from_email(raw) == {"https://www.linkedin.com/jobs/view/55/": "Director of Data"}


# --- Resume, profile and export ---


def test_fictional_degrees_courses_publications_and_links_are_distinct():
    text = """Fiction Example
Education
PhD in Data Science in Astrophysics, Example Central University
MSc in Applied Statistics, Example Piraeus University
BSc Mathematics, Example Patras University
Certifications
Foundation in Example Project Management, certified by Example Certification Board
Professional Development
The Fictional Language Model Course (Transformers, Fine-Tuning), Example AI Provider, 2025
Select Publications
Fiction Example and Jamie Example (2024). A Fictional Article. Journal of Fictional Science 12(3), 10-25.
Professional Links
https://www.linkedin.com/in/fiction-example
https://github.com/fiction-example
Skills
Statistics, Probability, Model Evaluation, A/B Testing
"""
    draft = draft_profile(text)
    assert [degree.level for degree in draft.education] == [
        "doctorate",
        "master",
        "bachelor",
    ]
    assert len(draft.certifications) == 1
    assert len(draft.professional_development) == 1
    assert len(draft.publications) == 1
    assert {link.label for link in draft.professional_links} >= {"LinkedIn", "GitHub"}
    assert {skill.name for skill in draft.skills} >= {
        "Statistics",
        "Probability",
        "Model Evaluation",
        "A/B Testing",
    }


def test_mixed_docx_sections_are_separate_and_keep_their_details(fictional_extraction_docx):
    draft = draft_profile(read_resume("fictional.docx", fictional_extraction_docx))
    assert [(e.level, e.institution) for e in draft.education] == [
        ("doctorate", "Northglass University"),
        ("master", "Southglass University"),
        ("bachelor", "Westglass College"),
    ]
    [certificate] = draft.certifications
    assert (certificate.name, certificate.organization, certificate.issue_date) == (
        "Fictional Navigator Certification", "Lantern Guild", "2021"
    )
    [course] = draft.professional_development
    assert (course.course_title, course.provider, course.completion_date) == (
        "Lantern Craft", "Example Academy", "2024-06-15"
    )
    assert [
        (p.title, p.authors, p.year, p.publication_name, p.volume, p.issue, p.pages)
        for p in draft.publications
    ] == [
        ("Mapping Tides", ["Vale, A.", "Frost, B."], 2022,
         "Journal of Fictional Seas", "12", "3", "101-110"),
        ("Quiet Lanterns", ["Frost, B."], 2023, "Fictional Review", "8", "2", "24-31"),
    ]
    assert len(draft.professional_links) == 2
    assert draft.experience == [] and draft.skills == []


def test_ambiguous_adjacent_school_is_not_assigned_to_multiple_degrees():
    draft = draft_profile(
        "Robin Example\nEducation\nPhD in Oceanography\nMSc in Cartography\n"
        "Northglass University\n"
    )
    assert all("REVIEW" in e.institution for e in draft.education)


@pytest.mark.parametrize(
    "lines",
    [
        "Northglass University\nPhD in Oceanography\nSouthglass University\nMSc in Cartography",
        "PhD in Oceanography\nNorthglass University\nMSc in Cartography\nSouthglass University",
    ],
)
def test_degree_institution_pairing_in_both_orders(lines):
    draft = draft_profile(f"Robin Example\nEducation\n{lines}")
    assert [(e.level, e.institution) for e in draft.education] == [
        ("doctorate", "Northglass University"), ("master", "Southglass University")
    ]


def test_interrupted_education_does_not_borrow_a_school_from_the_next_section():
    draft = draft_profile(
        "Robin Example\nEducation\nPhD in Oceanography\nCertifications\n"
        "Navigator, certified by Lantern Guild, 2021\nEducation\n"
        "Southglass University\nMSc in Cartography"
    )
    assert "REVIEW" in draft.education[0].institution
    assert draft.education[1].institution == "Southglass University"
    assert (draft.certifications[0].organization, draft.certifications[0].issue_date) == (
        "Lantern Guild", "2021"
    )


def test_publication_fallback_preserves_the_original_without_guessing_pages():
    text = "Robin Example\nPublications\nFrost, B. (2022). An unconventional citation."
    [publication] = draft_profile(text).publications
    assert publication.citation == publication.title == "Frost, B. (2022). An unconventional citation."
    assert publication.year == 2022 and publication.pages is None


def test_publication_doi_is_not_a_professional_link():
    draft = draft_profile(
        "Robin Example\nPublications\n"
        "Frost, B. (2022). Paper. Fictional Journal, 2(1), 10-12. https://doi.org/10.1234/abc\n"
        "Professional Links\nhttps://www.linkedin.com/in/robin-example\n"
        "https://github.com/robin-example"
    )
    assert len(draft.professional_links) == 2
    assert draft.publications[0].doi == "10.1234/abc"


def test_publications_in_one_paragraph_are_not_combined():
    draft = draft_profile(
        "Robin Example\nPublications\n"
        "Vale, A. (2022). Mapping Tides. Fictional Seas, 12(3), 101-110.; "
        "Frost, B. (2023). Quiet Lanterns. Fictional Review, 8(2), 24-31."
    )
    assert [publication.title for publication in draft.publications] == [
        "Mapping Tides", "Quiet Lanterns"
    ]


def test_ambiguous_multiple_citations_are_kept_for_classification():
    text = "Vale wrote a paper in 2022 and Frost wrote another in 2023"
    draft = draft_profile(f"Robin Example\nPublications\n{text}")
    assert draft.publications == []
    assert [entry.text for entry in draft.needs_classification] == [text]


def test_credentials_preserve_full_dates_and_unclassified_mixed_entries():
    draft = draft_profile(
        "Robin Example\nEducation and Professional Development\n"
        "Unclear fellowship at an observatory\n"
        "Lantern Course | Example Academy | June 15, 2024\n"
        "Professional Certifications\nNavigator, issued by Lantern Guild, 15 May 2021"
    )
    [course] = draft.professional_development
    [certificate] = draft.certifications
    assert (course.provider, course.completion_date, course.completion_year) == (
        "Example Academy", "June 15, 2024", 2024
    )
    assert (certificate.organization, certificate.issue_date) == ("Lantern Guild", "15 May 2021")
    assert [entry.text for entry in draft.needs_classification] == [
        "Unclear fellowship at an observatory"
    ]


def test_resume_draft_from_docx():
    document = Document()
    for line in (
        "JORDAN SAMPLE",
        "jordan@example.com | (555) 010-0142",
        "Professional Experience",
        "Sample Corp",
        "Director of Analytics, Jan 2018 - Present",
    ):
        document.add_paragraph(line)
    document.add_paragraph("Led 9 analysts", style="List Bullet")
    for line in (
        "Data Analyst | Other Co | 06/2012 – 12/2017",
        "Education",
        "Master of Science in Statistics, Example University",
        "Skills",
        "Languages: Python, Postgres",
    ):
        document.add_paragraph(line)
    buffer = io.BytesIO()
    document.save(buffer)

    profile = draft_profile(read_resume("resume.docx", buffer.getvalue()))
    assert (profile.name, profile.slug) == ("Jordan Sample", "jordan-sample")
    assert profile.contact.email == "jordan@example.com"
    first, second = profile.experience
    assert (first.title, first.company, first.end) == ("Director of Analytics", "Sample Corp", None)
    assert first.highlights == ["Led 9 analysts"]
    assert (second.title, second.company) == ("Data Analyst", "Other Co")
    assert (second.start.isoformat(), second.end.isoformat()) == ("2012-06-01", "2017-12-01")
    assert profile.education[0].level == "master"
    assert [s.name for s in profile.skills] == ["Python", "PostgreSQL"]


def test_unreadable_resumes_are_reported():
    with pytest.raises(UnreadableResume):
        read_resume("resume.pdf", b"not a pdf")
    with pytest.raises(UnreadableResume):
        read_resume("resume.exe", b"x")


def test_unquoted_yaml_off_and_yes():
    text = "slug: a-b\nname: A\nauthorization: {mode: off}\nanswers: [{question: Q, answer: Yes}]"
    profile = profile_from_yaml(text)
    assert (profile.authorization.mode, profile.answers[0].answer) == ("off", "Yes")


def test_export_does_not_run_employer_supplied_formulas(ws, make_job):
    ws.save_job(make_job(title='=HYPERLINK("http://evil.example","Click")'))
    book = openpyxl.load_workbook(io.BytesIO(export_workbook(ws)))
    header = [c.value for c in book["Jobs"][1]]
    cell = book["Jobs"].cell(2, header.index("Title") + 1)
    assert cell.data_type == "s"
    assert cell.value.startswith("=HYPERLINK")


def test_command_line_round_trip(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(tmp_path))
    resume = tmp_path / "resume.txt"
    resume.write_text("Jordan Sample\njordan@example.com\nSkills\nPython, SQL\n")
    draft = tmp_path / "jordan.profile.yaml"
    assert main(["draft", str(resume), "-o", str(draft)]) == 0
    assert main(["import", str(draft), "--resume", str(resume)]) == 0
    assert "3 facts await confirmation" in capsys.readouterr().out
    assert main(["add", "jordan-sample", "https://www.linkedin.com/jobs/view/9"]) == 0
    assert main(["applied", "jordan-sample", "--employer", "Acme", "--title", "Director"]) == 0
    history = tmp_path / "past.csv"
    history.write_text("Company,Title,Date applied\nAcme,Director,\nBeta,Head of Data,2025-02-01\n")
    capsys.readouterr()
    assert main(["applied", "jordan-sample", str(history)]) == 0
    assert "1 recorded, 1 already known" in capsys.readouterr().out
    assert main(["applied", "jordan-sample", "--employer", "Acme"]) == 2
    assert main(["export", "jordan-sample"]) == 0
    assert list((tmp_path / "prod" / "exports").glob("*.xlsx"))
    assert main(["jobs", "nobody"]) == 2

    # Deleting explains the consequences and needs the slug repeated.
    capsys.readouterr()
    assert main(["delete", "jordan-sample"]) == 1
    warning = capsys.readouterr().out
    assert "2 entries of application history" in warning and "careerpilot export" in warning
    assert main(["delete", "jordan-sample", "--confirm", "yes"]) == 2
    assert main(["jobs", "jordan-sample"]) == 0
    assert main(["delete", "jordan-sample", "--confirm", "jordan-sample"]) == 0
    assert main(["jobs", "jordan-sample"]) == 2


@pytest.mark.parametrize(
    "line, subject",
    [
        ("Bachelor of Science in Statistics, Example State University", "Statistics"),
        ("Master of Arts in History, Example University", "History"),
        ("Bachelor of Science, Example University", None),
    ],
)
def test_the_subject_of_a_degree_is_not_the_kind_of_degree(line, subject):
    [degree] = draft_profile(f"Alex Example\nEducation\n{line}").education
    assert degree.field == subject


def test_a_badly_written_profile_says_where_to_look():
    with pytest.raises(ValueError, match=r"near line \d.*a space after each colon"):
        profile_from_yaml("slug: a-b\nname: Alex\npreferences:{target_titles: [x\n")
