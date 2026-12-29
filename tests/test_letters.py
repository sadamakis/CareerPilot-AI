"""Cover letters: only confirmed claims, never somebody else's content, always approved."""

import io

import pytest
from docx import Document as open_docx
from executives import ANALYTICS, OPERATIONS, POSTINGS
from pdfs import simple_render
from test_versions import job_for, person

from careerpilot import rendering
from careerpilot.job_documents import approval_problems, approve_version, show_on_paper
from careerpilot.letters import (
    Style,
    approved_text,
    check_letter,
    letter_document,
    letter_for,
    make_letter,
    results_for,
    standard_letter,
    style_of,
)
from careerpilot.resume import draft_profile
from careerpilot.schemas import (
    ContactDetails,
    Education,
    Experience,
    Industry,
    Residence,
    WorkAuthorization,
)
from careerpilot.supporting import confirm_accomplishment, confirm_statement
from careerpilot.versions import approved_version, usable_document

EARLIER = """Dear Ms. Oldname,

I was delighted to read about the Head of Widgets position at Former Target Inc. I led Widgets for
40 years.

Warm regards,
Jordan Sample
"""


@pytest.fixture
def jordan(session, settings, monkeypatch):
    monkeypatch.setattr(rendering, "render", simple_render)
    return person(session, settings, OPERATIONS)


@pytest.fixture
def job(jordan):
    return job_for(jordan, "jordan-sample-1")


def write(ws, job, style=None):
    return letter_for(job, ws.facts("verified"), style)


# --- Writing ---


def test_results_are_quoted_word_for_word(jordan, job):
    letter = write(jordan, job)
    highlights = [h for *_, bullets in OPERATIONS.roles for h in bullets]
    bullets = [line[2:] for line in letter.text.splitlines() if line.startswith("- ")]
    assert 1 <= len(bullets) <= 3
    for bullet in bullets:
        assert any(bullet.startswith(h.rstrip(".")) for h in highlights), bullet
    assert len(letter.reasons) == len(bullets) and "also mentions" in letter.reasons[0]
    assert "Chief Operating Officer position at Harbor Example Foods" in letter.text
    assert letter.text.startswith("Dear Hiring Team,") and letter.text.endswith("Jordan Sample")


def test_confirmed_evidence_from_other_documents_is_used(jordan, job):
    text = "Rebuilt the supply chain and procurement governance of 3 logistics networks."
    assert text[:-1] not in write(jordan, job).text
    confirm_accomplishment(jordan, text, "Northwind Example Logistics")
    assert f"- {text[:-1]} (Northwind Example Logistics)." in write(jordan, job).text


def test_a_reason_names_a_skill_only_once(session, settings):
    casey = person(session, settings, ANALYTICS)
    confirm_accomplishment(casey, "Wrote Python reports for 9 teams.", None)
    results = results_for(job_for(casey, "casey-fictional-3"), casey.facts("verified"))
    assert next(r.why for r in results if r.text.startswith("Wrote Python")) == "Python"


def test_the_candidate_chooses_the_results(jordan, job):
    facts = jordan.facts("verified")
    known = [r.text for r in results_for(job, facts)]
    assert len(known) == sum(len(bullets) for *_, bullets in OPERATIONS.roles)
    text = letter_for(job, facts, chosen=[known[-1], "I invented this."]).text
    assert [x[2:] for x in text.splitlines() if x.startswith("- ")] == [known[-1]]
    assert "- " not in letter_for(job, facts, chosen=[]).text


def test_nothing_unconfirmed_is_used(jordan, job):
    fact = confirm_accomplishment(
        jordan, "Rebuilt supply chain and procurement governance in 9 networks.", None
    )
    jordan.set_fact_status(fact.id, "unverified")
    assert "9 networks" not in write(jordan, job).text


def test_without_a_relevant_result_none_is_forced_in(jordan):
    letter = write(jordan, job_for(jordan, "jordan-sample-5"))
    assert letter.reasons == [] and "- " not in letter.text


def test_only_the_style_of_an_earlier_letter_is_taken(jordan, job):
    style = style_of(EARLIER)
    assert style == Style("Dear Hiring Team,", "Warm regards,", 2)
    text = write(jordan, job, style).text
    assert "Warm regards,\nJordan Sample" in text
    for foreign in ("Oldname", "Widgets", "Former Target", "delighted", "40 years"):
        assert foreign not in text
    assert (
        style_of("Dear Recruiting Team:\n\nText.\n\nBest,\nA").greeting == "Dear Recruiting Team,"
    )


def test_marked_sentences_are_reused(jordan, job):
    confirm_statement(jordan, "I value plain words and decisions that hold.", "letter")
    confirm_statement(jordan, "I prefer summaries.", "summary")
    text = write(jordan, job).text
    assert "I value plain words" in text and "I prefer summaries" not in text


@pytest.mark.parametrize("identity", [p["source_job_id"] for p in POSTINGS if "jordan" in p["who"]])
def test_every_generated_letter_passes_the_check(jordan, identity):
    job, facts = job_for(jordan, identity), jordan.facts("verified")
    for draft in (letter_for(job, facts), standard_letter(job, facts)):
        checked = check_letter(draft.text, job, facts)
        assert (checked.problems, checked.warnings) == ([], []), draft.text


# --- Checking ---


@pytest.mark.parametrize(
    "claim, found",
    [
        ("I cut costs by 45%.", "45%"),
        ("I managed a budget of $310K.", "$310k"),  # Confirmed are 310 million.
        ("I doubled revenue.", "doubled"),
        ("I led more than two thousand people.", "2k"),
        ("I led a team of thirteen.", "13"),
        ("I managed a budget of $310 B.", "$310b"),
        ("I managed a budget of €310M.", "€310m"),
        ("I worked as Chief Executive Officer.", "Chief Executive Officer"),
        ("I am an expert in Snowflake.", "Snowflake"),
        ("I hold a CPA.", "CPA"),
        ("I raised margin by 90bps.", "90bps"),
        ("I saved $5mil.", "$5m"),
        ("I manage $2tn in assets.", "$2tn"),
        ("I saved EUR5M.", "€5m"),
        ("I saved one million dollars.", "1m"),
        ("I raised a billion in funding.", "1b"),
        ("I am proficient in excel.", "Excel"),
        ("I have used TABLEAU and snowflake daily.", "Tableau"),
        ("I have a doctorate in logistics.", "doctorate"),
        ("My work was award-winning.", "award"),
    ],
)
def test_unsupported_claims_are_refused(jordan, job, claim, found):
    text = write(jordan, job).text.replace("I would welcome", f"{claim} I would welcome")
    problems = check_letter(text, job, jordan.facts("verified")).problems
    assert any(p.casefold().startswith(found.casefold()) for p in problems), problems
    with pytest.raises(ValueError, match="cannot be used"):
        make_letter(jordan, job, text)
    assert usable_document(jordan, "cover_letter", job) is None


def test_words_of_the_job_title_are_no_evidence(jordan):
    job = job_for(jordan, "jordan-sample-1")
    job.title = "Tableau Developer"
    facts = jordan.facts("verified")
    text = letter_for(job, facts).text
    assert check_letter(text, job, facts).problems == []
    boast = text.replace("I would welcome", "I am an expert in Tableau. I would welcome")
    assert check_letter(boast, job, facts).problems == ["Tableau: not in your confirmed facts"]


def test_the_approval_ends_with_a_figure_quoted_in_other_words(jordan, job):
    """The employer is not named, so only the figure connects the letter with the fact."""
    text = write(jordan, job).text.split("Some of my results")[0]
    text = text.replace("I am currently", "In my present role I cut costs by 18%. I am currently")
    text = text.replace("Northwind Example Logistics", "my company")
    row = approve(jordan, job, text)
    role = next(f for f in jordan.facts() if f.content.get("company") == OPERATIONS.roles[0][1])
    corrected = role.content | {
        "highlights": [h.replace("18%", "8%") for h in role.content["highlights"]]
    }
    jordan.correct_fact(role.id, Experience.model_validate(corrected))
    assert approved_version(jordan, job, "cover_letter") is None and row.ended_at is None


@pytest.mark.parametrize(
    "company, claim, found",
    [
        ("Salesforce", "I have deep expertise in Salesforce.", "Salesforce"),
        ("3M", "I saved $3M in one year.", "$3m"),
        ("Meta", "I introduced metadata management.", "metadata management"),
    ],
)
def test_the_name_of_the_employer_hides_no_claim(jordan, job, company, claim, found):
    job.company = company
    facts = jordan.facts("verified")
    text = letter_for(job, facts).text
    assert check_letter(text, job, facts).problems == []
    problems = check_letter(text.replace("I would", f"{claim} I would"), job, facts).problems
    assert any(p.casefold().startswith(found.casefold()) for p in problems), problems


@pytest.mark.parametrize(
    "sentence",
    [
        "I hold a master's degree and an MBA.",
        "I report to the CFO and present to the CEO.",
        "These two strengths fit your team.",
        "I helped B2B partners double their volume.",
        "I excel at calm decisions and go the extra mile.",
        "I use lean methods and six sigma.",
    ],
)
def test_honest_sentences_are_not_refused(jordan, job, sentence):
    jordan.confirm_fact(
        Education(level="master", field="Business Administration", institution="Example State")
    )
    confirm_accomplishment(jordan, "Doubled the volume of one site.", None)
    text = write(jordan, job).text.replace("I would", f"{sentence} I would")
    assert check_letter(text, job, jordan.facts("verified")).problems == []


def test_a_letterhead_and_contact_details_are_no_claims(jordan, job):
    contact = next(f for f in jordan.facts() if f.kind == "contact")
    jordan.correct_fact(
        contact.id, ContactDetails(name="Jordan Sample", email="jordan@example.com",
                                   phone="+1 555 010 0199"))  # fmt: skip
    text = "December 28, 2026\nHarbor Example Foods, 120 Main Street, Boston, MA 02110\n\n"
    text += write(jordan, job).text + "\n+1 555 010 0199\njordan@example.com"
    checked = check_letter(text, job, jordan.facts("verified"))
    assert checked.problems == []
    assert (
        "above the greeting: December 28, 2026 / Harbor Example Foods, 120" in checked.warnings[0]
    )
    assert len(checked.warnings) == 1
    other = text.replace("0199", "0198")
    assert "0198" in " ".join(check_letter(other, job, jordan.facts("verified")).problems)


def test_an_mba_survives_the_import_of_a_resume(jordan, job):
    text = "Education\nMBA in Finance, Example State University\n"
    [degree] = draft_profile(text).education
    assert (degree.level, degree.field) == ("master", "MBA, Finance")
    text = write(jordan, job).text.replace("I would", "I hold an MBA. I would")
    jordan.confirm_fact(degree)
    assert check_letter(text, job, jordan.facts("verified")).problems == []


def test_a_master_in_another_subject_is_no_mba(jordan, job):
    jordan.confirm_fact(Education(level="master", field="Statistics", institution="Example State"))
    facts = [f for f in jordan.facts("verified")]
    text = write(jordan, job).text.replace("I would", "I hold an MBA. I would")
    problems = check_letter(text, job, facts).problems
    assert problems[0] == "MBA: not in your confirmed facts" and "as its subject" in problems[1]


@pytest.mark.parametrize(
    "content, sentence",
    [
        (Residence(city="Boston", country="United States"), "I live in Boston."),
        (WorkAuthorization(country="United States", authorized=True, needs_sponsorship=False),
         "I need no sponsorship."),
        (Industry(name="regulated utilities"), "I know regulated utilities well."),
    ],
    ids=["place", "work rights", "industry"],
)  # fmt: skip
def test_every_fact_a_letter_uses_is_recorded(jordan, job, content, sentence):
    fact = jordan.confirm_fact(content)
    row = approve(jordan, job, write(jordan, job).text.replace("I would", f"{sentence} I would"))
    assert str(fact.id) in row.details["facts"]
    jordan.set_fact_status(fact.id, "rejected")
    assert approved_version(jordan, job, "cover_letter") is None


def test_things_only_the_candidate_can_judge(jordan, job):
    text = write(jordan, job).text.replace("Dear Hiring Team,", "Dear Ms. Oldname,")
    text = text.replace("Harbor Example Foods", "Former Target Inc")
    warnings = " ".join(check_letter(text, job, jordan.facts("verified")).warnings)
    assert "does not mention Harbor Example Foods" in warnings
    assert "Is this the right person? Dear Ms. Oldname," in warnings
    assert "Former Target Inc" in warnings


# --- Approval ---


def approve(ws, job, text):
    row = make_letter(ws, job, text)
    show_on_paper(ws, row.id)
    approve_version(ws, row.id)
    return row


@pytest.mark.parametrize("kind", [standard_letter, letter_for])
def test_every_letter_needs_its_own_approval(jordan, job, kind):
    row = make_letter(jordan, job, kind(job, jordan.facts("verified")).text)
    assert usable_document(jordan, "cover_letter", job) is None
    with pytest.raises(ValueError, match="on paper"):
        approve_version(jordan, row.id)
    show_on_paper(jordan, row.id)
    assert approval_problems(jordan, row) == []
    approve_version(jordan, row.id)
    assert usable_document(jordan, "cover_letter", job).document.sha256 == row.sha256
    # Approving a letter approves no resume, and nothing for another job.
    assert approved_version(jordan, job, "resume") is None
    assert usable_document(jordan, "cover_letter", job_for(jordan, "jordan-sample-2")) is None


def test_a_changed_letter_needs_a_new_approval(jordan, job):
    first = approve(jordan, job, write(jordan, job).text)
    edited = make_letter(jordan, job, first.details["text"].replace("I would welcome", "I welcome"))
    assert edited.sha256 != first.sha256
    assert approved_text(jordan, job) == first.details["text"]  # Until the new one is approved.
    show_on_paper(jordan, edited.id)
    approve_version(jordan, edited.id)
    assert "I welcome" in approved_text(jordan, job)
    assert first.ended_at is not None


def test_the_approval_ends_with_a_fact_it_uses(jordan, job):
    row = approve(jordan, job, write(jordan, job).text)
    unrelated = next(f for f in jordan.facts() if f.content.get("name") == "Lean")
    jordan.set_fact_status(unrelated.id, "rejected")
    assert approved_version(jordan, job, "cover_letter") is row
    role = next(f for f in jordan.facts() if f.content.get("company") == OPERATIONS.roles[0][1])
    jordan.set_fact_status(role.id, "rejected")
    assert approved_version(jordan, job, "cover_letter") is None


def test_the_file_contains_the_approved_text():
    text = "Dear Hiring Team,\n\nResults:\n\n- One.\n- Two.\n\nBest,\nA Person"
    paragraphs = open_docx(io.BytesIO(letter_document(text))).paragraphs
    assert [p.text for p in paragraphs] == [
        "Dear Hiring Team,", "Results:", "One.", "Two.", "Best,\nA Person",
    ]  # fmt: skip
    assert paragraphs[2].style.name == "List Bullet"
    assert letter_document(text) == letter_document(text)


def test_skills_are_named_as_in_the_posting(session, settings):
    casey = person(session, settings, ANALYTICS)
    job = job_for(casey, "casey-fictional-1")
    for draft in (letter_for, standard_letter):
        text = draft(job, casey.facts("verified")).text
        assert "machine learning, Power BI" in text and "PowerBI" not in text


def test_letters_of_two_candidates_are_separate(jordan, job, session, settings):
    casey = person(session, settings, ANALYTICS)
    row = approve(jordan, job, write(jordan, job).text)
    other = job_for(casey, "casey-fictional-1")
    assert usable_document(casey, "cover_letter", other) is None
    assert "Jordan" not in write(casey, other).text
    assert row.candidate_id == jordan.candidate.id
