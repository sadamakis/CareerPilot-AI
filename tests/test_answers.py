"""Answering real-world wordings from structured facts, and staying silent when it is not certain."""

from datetime import datetime

import pytest

from careerpilot.answers import JobContext, find_answer, load_categories
from careerpilot.automation.demo import demo_profile
from careerpilot.db import Fact
from careerpilot.policy import FormField
from careerpilot.resume import profile_from_yaml, profile_to_yaml
from careerpilot.schemas import (
    ApplicationAnswer,
    EmployerRecord,
    Residence,
    WorkAuthorization,
)
from careerpilot.workspace import CandidateWorkspace

US_JOB = JobContext("Acme", "Remote - US")
YES_NO = ["Yes", "No"]


def as_facts(*contents):
    return [
        Fact(id=i, kind=c.kind, content=c.model_dump(mode="json"))
        for i, c in enumerate(contents, start=1)
    ]


@pytest.fixture
def facts():
    return as_facts(*demo_profile().facts())


def ask(facts, label, options=(), context=US_JOB, kind=None, required=True):
    kind = kind or ("select" if options else "text")
    item = FormField(name="x", label=label, kind=kind, options=list(options), required=required)
    found = find_answer(item, facts, context)
    return found and "; ".join(found.values)


# --- Work rights ---


@pytest.mark.parametrize(
    ("label", "location", "answer"),
    [
        ("Are you authorized to work in the United States?", "", "Yes"),
        (
            "Are you authorized to lawfully work in the country where this role is located?",
            "US",
            "Yes",
        ),
        ("Are you legally entitled to work in Canada?", "Remote - US", None),
        ("Are you authorized to work in the country where this role is located?", "Brazil", None),
        (
            "Are you authorized to work in the country where this role is located?",
            "US; Canada",
            None,
        ),
        ("Are you authorized to work in the location(s) you selected?", "US", None),
        ("Are you authorized to work in the United States without sponsorship?", "", "Yes"),
        ("Do you require immigration sponsorship to work for Acme in the United States?", "", "No"),
        (
            "Will you now or in the future require sponsorship for employment visa status?",
            "US",
            "No",
        ),
        ("Will you require sponsorship for employment visa status in Spain?", "US", None),
        ("Do you have 7+ years of US business immigration sponsorship experience?", "US", None),
    ],
)
def test_work_rights(facts, label, location, answer):
    facts = [f for f in facts if f.kind != "answer"]
    assert ask(facts, label, YES_NO, JobContext("Acme", location)) == answer


def test_needing_sponsorship_later_does_not_mean_now():
    facts = as_facts(WorkAuthorization(country="US", authorized=True, needs_sponsorship=True))
    assert ask(facts, "Do you require sponsorship to work in the US?", YES_NO) is None
    assert ask(facts, "Will you now or in the future require sponsorship?", YES_NO) == "Yes"
    assert ask(facts, "Are you authorized to work in the US without sponsorship?", YES_NO) == "No"


def test_options_that_say_more_than_yes_are_not_chosen(facts):
    label = "Are you legally authorized to work in the United States?"
    assert ask(facts[:9], label, ["Yes, no restriction.", "Yes, for now", "No"]) is None
    assert ask(facts[:9], label, ["Yes, but I need a permit", "No"]) is None
    assert ask(facts[:9], label, ["Yes, and I am a citizen", "No"]) is None
    assert ask(facts[:9], label, ["Yes, I am authorized", "No"]) == "Yes, I am authorized"


# --- Residence ---


@pytest.mark.parametrize(
    ("label", "options", "answer"),
    [
        ("What is your current country of residence?", ["Canada", "United States of America"], "United States of America"),
        ("Which state or province do you currently live in?", ["(US) Florida", "(US) Georgia"], "(US) Florida"),
        ("Which U.S. State or Canadian Province do you reside in?", ["Florida", "Ontario"], "Florida"),
        ("If located in the US, in what city and state do you reside?", (), "Tampa, FL"),
        ("If you live in Canada, in what city do you reside?", (), None),
        ("Home Address City", (), "Tampa"),
        ("Home Address Zip Code", (), "33601"),
        ("Home Address Line 1", (), "1 Example Street"),
        ("Home Address Line 2", (), None),
        ("Do you currently reside in the United States?", YES_NO, "Yes"),
        ("Are you currently located in either UK, Poland OR Israel?", YES_NO, "No"),
        ("Do you live within 35 miles of New York City, NY?", YES_NO, None),
        ("Are you currently based in a US time zone?", YES_NO, None),
        ("Which country in the United Kingdom do you reside in?", ["England", "Wales"], None),
        ("Please choose the country in which you will be located if hired.", ["United States"], None),
        ("Are you willing to relocate to the United States?", YES_NO, None),
    ],
)  # fmt: skip
def test_residence(facts, label, options, answer):
    assert ask(facts, label, options) == answer


# --- Previous employers ---


@pytest.mark.parametrize(
    ("label", "employer", "answer"),
    [
        ("Have you previously been employed by Acme in any capacity?", "Acme Inc.", "No"),
        ("Have you previously worked at or consulted for Sample Bank?", "Sample Bank", "Yes"),
        # Worked there before, but this asks about now.
        ("Are you currently a Sample Bank employee?", "Sample Bank", None),
        ("Have you worked at Acme or any company subsequently acquired by Acme?", "Acme", None),
        ("Have you ever been employed by Acme or an Acme affiliate?", "Acme", None),
        ("Have you ever been employed by Acme or Sample Bank?", "Acme", None),
        ("Have you ever worked at a consulting firm?", "Acme", None),
        ("Is a relative of yours employed by Acme?", "Acme", None),
    ],
)
def test_previous_employers(facts, label, employer, answer):
    assert ask(facts, label, YES_NO, JobContext(employer, "US")) == answer


def test_an_incomplete_list_never_proves_no():
    facts = as_facts(EmployerRecord(employers=["Sample Bank"], complete=False))
    assert ask(facts, "Have you ever been employed by Acme?", YES_NO) is None


# --- Other topics ---


def test_everyday_questions(facts):
    assert ask(facts, "Who is your current or previous employer?") == "Example Lending"
    assert ask(facts, "What is your current or previous job title?") == "Head of Analytics"
    assert ask(facts, "Is hands-on work a regular part of your current role?") is None
    assert ask(facts, "What is your notice period?") == "Two weeks"
    assert ask(facts, "What are your salary expectations?") == "195,000 USD per year"
    assert ask(facts, "Are you comfortable with the salary range posted?", YES_NO) is None
    assert ask(facts, "Today's Date of Application (MM/DD/YY Format)") == datetime.now().strftime(
        "%m/%d/%y"
    )
    assert ask(facts, "Website") is None


def test_private_salary_minimum_is_never_disclosed():
    profile = demo_profile()
    profile.salary_expectation = None
    assert profile.preferences.compensation.minimum
    assert ask(as_facts(*profile.facts()), "What are your salary expectations?") is None


def test_topic_answers_cover_usual_wordings_and_offered_options():
    facts = as_facts(
        ApplicationAnswer(
            topic="How you heard about the job",
            answer="Company website",
            alternatives=["Career Page", "Other"],
        ),
        ApplicationAnswer(topic="Age", answer="Yes"),
    )
    assert ask(facts, "How did you hear about this job?") == "Company website"
    assert (
        ask(facts, "How did you first learn about Acme?", ["LinkedIn", "Career page"])
        == "Career page"
    )
    assert ask(facts, "How did you hear about us?", ["LinkedIn", "Referral"]) is None
    assert ask(facts, "Are you at least 18 years of age?", YES_NO) == "Yes"
    assert ask(facts, "Are you under 18?", YES_NO) is None


def test_survey_answers_can_only_decline():
    options = ["Woman", "Man", "I don't wish to answer"]
    decline = ApplicationAnswer(
        topic="Demographic survey",
        answer="Decline to answer",
        alternatives=["I don't wish to answer"],
    )
    assert ask(as_facts(decline), "Gender", options) == "I don't wish to answer"
    stated = ApplicationAnswer(topic="Demographic survey", answer="Woman")
    assert ask(as_facts(stated), "Gender", options) is None


def test_multiple_choice_needs_every_choice_to_be_offered():
    question = "Which languages do you speak fluently?"
    facts = as_facts(ApplicationAnswer(question=question, answer="English; Spanish"))
    assert (
        ask(facts, question, ["English", "French", "Spanish"], kind="multiselect")
        == "English; Spanish"
    )
    assert ask(facts, question, ["English", "French"], kind="multiselect") is None


def test_answers_can_be_limited_to_employers():
    question = "Why do you want to work here?"
    facts = as_facts(ApplicationAnswer(question=question, answer="Because", employers=["Acme Inc"]))
    assert ask(facts, question, context=JobContext("ACME", "")) == "Because"
    assert ask(facts, question, context=JobContext("Other", "")) is None


def test_every_rule_in_the_configuration_exists(facts):
    for category in load_categories():
        assert not category.rule or category.asks
        assert not category.reusable or category.asks
        if category.rule and category.rule != "todays_date":
            from careerpilot.answers import _BY_NAME

            assert category.rule in _BY_NAME


# --- Storage ---


def test_structured_facts_survive_a_round_trip(session, settings):
    ws = CandidateWorkspace.import_profile(session, demo_profile(), settings, confirm_facts=True)
    text = profile_to_yaml(ws.profile_file())
    assert "kind:" not in text
    assert profile_from_yaml(text) == demo_profile()


def test_moving_house_replaces_the_old_address(session, settings):
    ws = CandidateWorkspace.import_profile(session, demo_profile(), settings, confirm_facts=True)
    ws.confirm_fact(Residence(city="Austin", state="TX", country="United States"))
    [home] = [f for f in ws.facts() if f.kind == "residence"]
    assert (home.content["city"], home.status) == ("Austin", "verified")


def test_an_answer_needs_a_question_or_topic():
    with pytest.raises(ValueError, match="question or a topic"):
        ApplicationAnswer(answer="Yes")
