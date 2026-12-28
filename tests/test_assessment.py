"""Reading, classifying and reporting real-world application questions, with fictional data."""

import io
import json
from collections import Counter
from pathlib import Path

import httpx
import openpyxl
import pytest
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from careerpilot.assessment import (
    Answerability,
    AssessedForm,
    assess_board,
    assess_form,
    completion,
    report_tables,
    with_saved_answers,
)
from careerpilot.automation.demo import demo_profile
from careerpilot.automation.forms import read_form
from careerpilot.automation.runner import _launch
from careerpilot.db import Fact
from careerpilot.places import countries_in
from careerpilot.policy import FormField, FormReport
from careerpilot.reporting import write_workbook
from careerpilot.schemas import ApplicationAnswer, AuthorizationRules
from careerpilot.sources.feeds import greenhouse_form
from careerpilot.sources.http import make_client

RAW = json.loads((Path(__file__).parent / "fixtures" / "greenhouse_form.json").read_text("utf-8"))
A = Answerability
RULES = AuthorizationRules()


def as_facts(contents):
    return [
        Fact(id=i, kind=c.kind, content=c.model_dump(mode="json"))
        for i, c in enumerate(contents, start=1)
    ]


STRUCTURED = {
    "residence", "work_authorization", "employer_record", "availability", "salary_expectation",
}  # fmt: skip


@pytest.fixture
def facts():
    """A candidate who has not filled in the answer library, apart from two saved answers."""
    return as_facts(c for c in demo_profile().facts() if c.kind not in STRUCTURED)


def test_structured_facts_turn_open_questions_into_answers(facts):
    def answered(known):
        questions = assess_form(
            greenhouse_form(RAW), known, RULES, "Remote - US", "Fictional Employer"
        )
        return {q.label for q in questions if q.result is A.ANSWERABLE}

    gained = answered(as_facts(demo_profile().facts())) - answered(facts)
    assert gained == {
        "Are you authorized to work in the United States?",
        "Are you authorized to work in the country where this role is located?",
        "Have you previously been employed by Fictional Employer?",
    }


def ask(label, facts, kind="text", location="Remote - US", options=()):
    field = FormField(name="x", label=label, kind=kind, required=True, options=list(options))
    [question] = assess_form(FormReport(fields=[field]), facts, RULES, location)
    return question


# --- Extraction ---


def test_every_kind_of_greenhouse_question_is_read():
    form = greenhouse_form(RAW)
    fields = {f.label: f for f in form.fields}
    assert len(form.fields) == 19
    assert fields["Resume/CV"].kind == "file"
    assert fields["LinkedIn Profile"].required is False
    assert fields["Are you authorized to work in the United States?"].options == ["Yes", "No"]
    assert fields["Which languages do you speak fluently?"].kind == "multiselect"
    assert fields["Location"].kind == "lookup"
    assert "Longitude" not in fields
    assert fields["VeteranStatus"].options == ["I don't wish to answer"]
    assert fields["How do you identify?"].kind == "multiselect"
    assert fields["I consent to the processing of my personal data"].kind == "checkbox"
    assert form.unsupported_fields == []


def test_unknown_question_types_are_reported_not_dropped():
    odd = {"label": "Draw your signature", "required": True}
    raw = {"questions": [odd | {"fields": [{"name": "s", "type": "signature", "values": []}]}]}
    assert greenhouse_form(raw).unsupported_fields == ["Draw your signature"]


def test_the_browser_can_look_up_no_other_host():
    with sync_playwright() as playwright:
        browser = _launch(playwright)
        page = browser.new_page()
        with pytest.raises(PlaywrightError, match="ERR_NAME_NOT_RESOLVED"):
            page.goto("http://careerpilot.invalid/")
        # An address is not looked up, so the rule must cover that as well.
        with pytest.raises(PlaywrightError, match="ERR_NAME_NOT_RESOLVED"):
            page.goto("http://192.0.2.1/")
        browser.close()


def test_reader_recognizes_lookups_and_multiple_choice():
    page_html = """<form><label>City <input role="combobox" name="city"></label>
    <label>Tools <select multiple name="tools"><option>SQL</option></select></label>
    <button type="submit">Send</button></form>"""
    with sync_playwright() as playwright:
        browser = _launch(playwright)
        page = browser.new_page()
        page.set_content(page_html)
        form = read_form(page)
        browser.close()
    assert [(f.label, f.kind) for f in form.fields] == [
        ("City", "lookup"),
        ("Tools", "multiselect"),
    ]


def test_short_consents_include_what_they_are_about(facts):
    page_html = """<form><fieldset><legend>We share your data with partners.*</legend>
    <label><input type="checkbox" name="c" required> I acknowledge</label></fieldset>
    <button type="submit">Submit</button></form>"""
    with sync_playwright() as playwright:
        browser = _launch(playwright)
        page = browser.new_page()
        page.set_content(page_html)
        form = read_form(page)
        browser.close()
    text = "We share your data with partners.: I acknowledge"
    assert [f.label for f in form.fields] == [text]
    # Having once approved the bare words does not approve this.
    [question] = assess_form(
        form, facts, AuthorizationRules(approved_declarations=["I acknowledge"])
    )
    assert question.result is A.AUTHORIZE


def test_reader_handles_fields_without_names():
    page_html = """<form><label for="fn">First Name*</label><input id="fn" aria-required="true">
    <input aria-hidden="true" tabindex="-1" required style="opacity:0">
    <div role="group" aria-labelledby="g"><div id="g">Resume/CV*</div>
    <label for="r">Attach</label><input id="r" type="file" style="display:none"></div>
    <button type="submit">Submit</button></form>"""
    with sync_playwright() as playwright:
        browser = _launch(playwright)
        page = browser.new_page()
        page.set_content(page_html)
        first, again = read_form(page), read_form(page)
        browser.close()
    assert [(f.name, f.label, f.kind) for f in first.fields] == [
        ("fn", "First Name", "text"),
        ("r", "Resume/CV", "file"),
    ]
    assert first.unsupported_fields == [] and first.last_page
    assert again == first


# --- Classification ---


def test_fixture_is_classified_as_expected(facts):
    questions = assess_form(greenhouse_form(RAW), facts, RULES, "Remote - US")
    results = {q.label: q.result for q in questions}
    assert results == {
        "First Name": A.ANSWERABLE,
        "Last Name": A.ANSWERABLE,
        "Email": A.ANSWERABLE,
        "Resume/CV": A.ANSWERABLE,
        "Cover Letter": A.ANSWERABLE,
        "LinkedIn Profile": A.ANSWERABLE,
        "Are you authorized to work in the United States?": A.INTERPRET,
        "Do you require sponsorship to work in Canada?": A.CANDIDATE,
        "Are you authorized to work in the country where this role is located?": A.INTERPRET,
        "Have you previously been employed by Fictional Employer?": A.CANDIDATE,
        "I acknowledge that my data is processed as described in the Privacy Notice.": A.AUTHORIZE,
        "Who is your current or previous employer?": A.ANSWERABLE,
        "Which languages do you speak fluently?": A.CANDIDATE,
        "Do not use ChatGPT or AI-generated content in your answers. Do you agree?": A.AUTHORIZE,
        "Website": A.CANDIDATE,
        "Location": A.ANSWERABLE,
        "VeteranStatus": A.CANDIDATE,
        "How do you identify?": A.CANDIDATE,
        "I consent to the processing of my personal data": A.AUTHORIZE,
    }


def test_unreadable_questions_count_as_unsupported(facts):
    form = FormReport(unsupported_fields=["Draw your signature"])
    [question] = assess_form(form, facts, RULES)
    assert (question.required, question.result) == (True, A.UNSUPPORTED)


@pytest.mark.parametrize(
    ("label", "category", "result"),
    [
        (
            "Will you require visa sponsorship to work for us in Spain?",
            "Visa sponsorship",
            A.CANDIDATE,
        ),
        (
            "Do you hold any FINRA licenses if employed by us?",
            "Licenses and clearances",
            A.CANDIDATE,
        ),
        (
            "Do you need adjustments for an inclusive experience?",
            "Accessibility needs",
            A.CANDIDATE,
        ),
        ("Are you willing to relocate to Chicago?", "Location commitment", A.CANDIDATE),
        ("What is your current country of residence?", "City or state of residence", A.INTERPRET),
        ("How many years of school leadership experience?", "Experience and skills", A.INTERPRET),
        ("Gender", "Demographic survey", A.CANDIDATE),
        ("Something nobody expected", "Other", A.CANDIDATE),
    ],
)
def test_topics(label, category, result, facts):
    question = ask(label, facts)
    assert (question.category, question.result) == (category, result)


def test_interpretation_needs_facts_to_interpret():
    contact_only = [f for f in as_facts(demo_profile().facts()) if f.kind == "contact"]
    assert ask("Describe your SQL experience", contact_only).result is A.CANDIDATE


def test_approved_declarations_count_as_answered(facts):
    text = "I certify that my answers are true"
    field = FormField(name="x", label=text, kind="checkbox", required=True)
    rules = AuthorizationRules(approved_declarations=[text])
    [question] = assess_form(FormReport(fields=[field]), facts, rules)
    assert question.result is A.ANSWERABLE


# --- Saved answers that depend on the job ---

ROLE = "Are you authorized to work in the country where this role is located?"


@pytest.mark.parametrize(
    ("countries", "location", "used"),
    [
        ([], "Remote - US", False),  # The wording alone does not say where this is true.
        (["US"], "Remote - US", True),
        (["United States"], "Austin, TX", True),
        (["US"], "Sao Paulo, Brazil", False),
        (["US"], "Remote - US; Toronto, Canada", False),
        (["US"], "Somewhere unknown", False),
    ],
)
def test_answers_about_the_job_location_are_used_only_where_true(countries, location, used):
    facts = as_facts([ApplicationAnswer(question=ROLE, answer="Yes", countries=countries)])
    question = ask(ROLE, facts, kind="select", location=location, options=["Yes", "No"])
    assert (question.result is A.ANSWERABLE) is used


def test_countries_are_recognized():
    assert countries_in("Remote US; San Francisco, CA") == {"United States"}
    assert countries_in("London, UK or Dublin, Ireland") == {"United Kingdom", "Ireland"}
    assert countries_in("Join us in Bengaluru") == set()


# --- Reporting ---


def test_completion_counts_whole_applications(facts):
    easy = FormReport(fields=[FormField(name="e", label="Email", kind="text", required=True)])
    hard = greenhouse_form(RAW)
    forms = [
        AssessedForm("A", "1", "Easy", "US", assess_form(easy, facts, RULES, "US")),
        AssessedForm("B", "2", "Hard", "US", assess_form(hard, facts, RULES, "US")),
    ]
    shares = [share for _, share in completion(forms)]
    assert shares == [0.5, 0.5, 0.5, 0.5, 1.0]
    assert with_saved_answers(forms, 0, declarations=True) == (1, 0.5)
    assert with_saved_answers(forms, 50, declarations=False) == (1, 0.5)
    assert with_saved_answers(forms, 50, declarations=True) == (2, 1.0)


def test_board_assessment_and_workbook(facts):
    seen = []

    def handle(request):
        seen.append((request.method, request.url.path, request.url.query))
        if request.url.path.endswith("/jobs"):
            return httpx.Response(200, json={"jobs": [{"id": n} for n in range(10)]})
        return httpx.Response(200, json=RAW | {"id": int(request.url.path.rsplit("/", 1)[1])})

    client = make_client(httpx.MockTransport(handle))
    forms = assess_board(client, "fictional", facts, RULES, limit=4, sleep=lambda _: None)
    assert [f.job_id for f in forms] == ["0", "2", "5", "7"]  # Spread over the whole board.
    assert {method for method, *_ in seen} == {"GET"}
    assert forms[0].employer == "Fictional Employer"

    tables = report_tables(forms)
    summary = dict(zip(tables["Summary"]["Measure"], tables["Summary"]["Count"], strict=True))
    assert summary["Applications analyzed"] == 4
    assert summary["Required questions"] + summary["Optional questions"] == 4 * 19
    counted = Counter(q.result for f in forms for q in f.questions if q.required)
    assert all(summary[f"Required: {a}"] == counted[a] for a in A)
    assert summary["Applications completable today"] == 0
    blocked = tables["Categories"].set_index("Category")["Share blocked"]
    assert (blocked["Visa sponsorship"], blocked["Contact details"]) == (1.0, 0.0)

    book = openpyxl.load_workbook(io.BytesIO(write_workbook(tables)))
    assert book.sheetnames == list(tables)


def test_empty_board(facts):
    client = make_client(httpx.MockTransport(lambda _: httpx.Response(200, json={"jobs": []})))
    assert assess_board(client, "none", facts, RULES, limit=5) == []
