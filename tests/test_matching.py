import html
from datetime import date

import pytest
from pydantic import ValidationError

from careerpilot.matching.config import load_scoring
from careerpilot.matching.engine import (
    Evidence,
    KnownFact,
    assess_requirement,
    classify_role,
    evaluate,
    title_level,
)
from careerpilot.schemas import Experience, Importance, Match, Requirement, RoleType, Skill
from careerpilot.text import (
    contains_term,
    extract_arrangement,
    extract_requirements,
    extract_salary,
    html_to_text,
)

TODAY = date(2026, 1, 1)


def assess(text, facts):
    requirement = Requirement(text=text, importance=Importance.MANDATORY)
    return assess_requirement(requirement, Evidence(facts, TODAY), load_scoring())


def test_good_match_is_recommended_and_explained(example, facts, make_job):
    result = evaluate(make_job(), example.profile(), facts, today=TODAY)
    assert result.recommendation == "strong"
    assert result.role_type is RoleType.PEOPLE_LEADER
    assert not result.blockers
    assert result.dimension("compensation").score == 1
    assert result.strengths


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Strong SQL and Python", Match.MET),
        ("Strong SQL and Kubernetes", Match.MISSING),
        ("Python, Java, or C++", Match.MET),
        ("Python or Java, and Kubernetes", Match.UNCERTAIN),
        # "or more" is not a choice between skills.
        ("5 or more years of Python and Kubernetes", Match.MISSING),
        ("Experience with Power BI", Match.TRANSFERABLE),
        ("10+ years of experience in analytics", Match.MET),
        ("25+ years of experience in analytics", Match.MISSING),
        ("10+ years of experience in marine biology", Match.UNCERTAIN),
        ("Ten years managing people", Match.MET),
        ("15 years of leadership experience", Match.MISSING),
        ("Bachelor's or Master's degree", Match.MET),
        ("PhD in Statistics", Match.MISSING),
        ("PhD or equivalent experience", Match.UNCERTAIN),
        ("CPA required", Match.MISSING),
        ("Excellent communication", Match.UNCERTAIN),
    ],
)
def test_requirements(text, expected, facts):
    assert assess(text, facts).match is expected


def test_unconfirmed_facts_are_never_treated_as_met():
    result = assess("Strong Python", [KnownFact(1, False, Skill(name="Python"))])
    assert result.match is Match.UNCERTAIN


def test_overlapping_jobs_are_not_double_counted():
    role = {"title": "Analyst", "company": "A", "domains": ["analytics"]}
    facts = [
        KnownFact(1, True, Experience(**role, start="2016-01", end="2020-01")),
        KnownFact(2, True, Experience(**role, start="2017-01", end="2020-01")),
    ]
    assert assess("5+ years of analytics experience", facts).match is Match.MISSING


@pytest.mark.parametrize(
    ("title", "description", "expected"),
    [
        ("Director, Analytics", "You will manage a team of 8 analysts.", RoleType.PEOPLE_LEADER),
        ("Vice President, Analytics", "Write SQL and build reports.", RoleType.UNCLEAR),
        (
            "Director, Analytics",
            "This is an individual contributor role with no direct reports.",
            RoleType.INDIVIDUAL_CONTRIBUTOR,
        ),
        ("Data Analyst", "Write SQL and build reports.", RoleType.INDIVIDUAL_CONTRIBUTOR),
        ("Senior Product Manager", "Own the roadmap.", RoleType.INDIVIDUAL_CONTRIBUTOR),
    ],
)
def test_leadership_is_judged_by_duties_not_title(title, description, expected, make_job):
    posting = make_job(title=title, description=description)
    assert classify_role(posting, load_scoring())[0] is expected


@pytest.mark.parametrize(
    ("title", "level"),
    [
        ("Assistant Vice President, Risk", "manager"),
        ("SVP Data", "svp"),
        ("Head of Data", "director"),
        ("Associate Director", "senior_manager"),
        ("Product Manager", "mid"),
        ("Chief Data Officer", "c_level"),
        ("Chief of Staff", "mid"),
        ("Senior Data Analyst", "senior"),
    ],
)
def test_title_levels(title, level):
    assert title_level(title, load_scoring()) == level


@pytest.mark.parametrize(
    ("changes", "blocker"),
    [
        ({"location": "Seattle, WA (Hybrid)"}, "Location"),
        ({"description": "Salary: $90,000 - $110,000 per year"}, "Compensation"),
        ({"title": "Sales Analytics Director"}, "Title contains"),
        ({"employment_type": "internship"}, "Employment type"),
    ],
)
def test_incompatible_jobs_are_rejected(changes, blocker, example, facts, make_job):
    result = evaluate(make_job(**changes), example.profile(), facts, today=TODAY)
    assert result.recommendation == "reject"
    assert result.score <= 35
    assert any(b.startswith(blocker) for b in result.blockers)
    assert result.professional_score is not None
    assert result.eligibility_restrictions
    effective = [d.effective_percent for d in result.dimensions if d.effective_percent is not None]
    assert abs(sum(effective) - 100) < 0.02


def test_missing_information_lowers_confidence_not_eligibility(example, facts, make_job):
    full = evaluate(make_job(), example.profile(), facts, today=TODAY)
    snippet = evaluate(
        make_job(description="Lead analytics.", description_complete=False),
        example.profile(),
        facts,
        today=TODAY,
    )
    assert not snippet.blockers
    assert snippet.confidence < full.confidence / 1.5


def test_missing_mandatory_requirement_caps_the_score(example, facts, make_job):
    job = make_job(description=make_job().description.replace("Strong SQL", "Must have a CPA; SQL"))
    result = evaluate(job, example.profile(), facts, today=TODAY)
    assert result.score <= 72
    assert any("CPA" in g for g in result.gaps)


def test_supplied_score_breakdown_normalizes_to_86_75():
    components = [
        ("title", 12, 1),
        ("leadership", 15, 1),
        ("seniority", 10, 1),
        ("experience", 10, 1),
        ("skills", 15, 0.95),
        ("requirements", 16, 66 / 100),
        ("compensation", 8, 1),
        ("location", 6, 0),
    ]
    configured = sum(weight for _, weight, _ in components)
    uncapped = sum(weight * score for _, weight, score in components)
    professional = 100 * uncapped / configured
    effective = [100 * weight / configured for _, weight, _ in components]
    assert configured == 92
    assert abs(professional - 86.75) < 0.01
    assert abs(sum(effective) - 100) < 0.01


def test_scoring_overrides_are_merged_and_validated():
    assert load_scoring({"weights": {"skills": 40}}).weights["skills"] == 40
    assert load_scoring({"weights": {"skills": 40}}).weights["title"] == 12
    with pytest.raises(ValidationError):
        load_scoring({"weights": {"skilz": 40}})


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("$150,000 - $190,000", (150_000, 190_000, "USD", "year")),
        ("$150K–$190K base", (150_000, 190_000, "USD", "year")),
        ("$85/hour", (85, None, "USD", "hour")),
        ("£70,000 to £90,000 per annum", (70_000, 90_000, "GBP", "year")),
        ("CA$120,000 - CA$150,000 annually", (120_000, 150_000, "CAD", "year")),
        ("We manage $2 billion - $3 billion in assets", None),
        ("A $5,000 signing bonus", None),
        ("We raised $50M", None),
    ],
)
def test_salary_extraction(text, expected):
    found = extract_salary(text)
    actual = found and (found.minimum, found.maximum, found.currency, found.period)
    assert actual == expected


def test_arrangement_extraction():
    assert extract_arrangement("Remote - US", "") == "remote"
    assert extract_arrangement("Tampa", "This is a hybrid role") == "hybrid"
    assert extract_arrangement("Tampa", "This role is not remote") == "onsite"
    assert extract_arrangement("Tampa", "We support remote sites worldwide") is None


def test_requirement_sections_from_html():
    source = (
        "<p>We are great.</p><p><strong>Requirements:</strong></p>"
        "<ul><li><p>Python</p></li><li>SQL is a plus</li></ul>"
        "<h3>Benefits</h3><ul><li>Dental</li></ul>"
    )
    text = html_to_text(html.escape(source), escaped=True)
    found = [(r.text, r.importance.value) for r in extract_requirements(text)]
    assert found == [("Python", "mandatory"), ("SQL is a plus", "preferred")]


# --- Cases found by running against real postings ---


def test_managing_individual_contributors_is_still_leadership(make_job):
    text = "Manage a team of analysts. You develop individual contributor talent."
    role, _ = classify_role(
        make_job(title="Data Science Manager", description=text), load_scoring()
    )
    assert role is RoleType.PEOPLE_LEADER


@pytest.mark.parametrize(
    "text",
    [
        "Partner with our recruiting team to attract and hire top talent",
        "Lead the technical outcomes for a team",
        "Managing ETLs and working with engineering teams",
        "Mentor junior engineers",
    ],
)
def test_working_alongside_a_team_is_not_leading_it(text, make_job):
    posting = make_job(title="Staff Software Engineer", description=text)
    assert classify_role(posting, load_scoring())[0] is not RoleType.PEOPLE_LEADER


def test_text_after_the_requirement_list_is_not_a_requirement():
    text = (
        "## What we look for\n- SQL\nPay Grade - N\n"
        "Visa sponsorship is not available for this position.\n"
        "Remote-first with flexibility built in\nNew hires attend onboarding."
    )
    found = [r.text for r in extract_requirements(text)]
    assert found == ["SQL", "Visa sponsorship is not available for this position."]


def test_each_stated_number_of_years_is_judged_separately(facts):
    # 17 years in analytics, of which about 12.5 leading people.
    assert (
        assess("15+ years of analytics, including 3+ years managing teams", facts).match
        is Match.MET
    )
    assert (
        assess("8+ years of analytics, including 14+ years managing teams", facts).match
        is Match.MISSING
    )


def test_regional_pay_ranges_are_combined():
    text = (
        "USA base pay range (CA, NY) per year: $185,000 - $245,000\n"
        "USA base pay range (all other states) per year: $164,000 - $224,000\n"
        "New hire equity: $32,000-$48,000"
    )
    pay = extract_salary(text)
    assert (pay.minimum, pay.maximum) == (164_000, 245_000)


def test_bare_dollar_sign_outside_the_us_is_not_assumed_to_be_usd():
    text = "Base pay range per year: $153,000 - $213,000"
    assert extract_salary(text, "Remote Canada").currency is None
    assert extract_salary(text, "Remote US").currency == "USD"


@pytest.mark.parametrize(
    ("location", "arrangement", "score"),
    [
        ("Remote US; San Francisco", "remote", 1),
        ("Remote Canada", "remote", 0),
        ("Remote", "remote", None),
        ("Bengaluru", None, 0),
        ("United States", None, None),
        ("US / Canada", None, None),
        ("US-SEA", None, 0),
        ("Tampa, FL", "hybrid", 1),
        ("Tampa, FL", "onsite", 0),
        ("N/A", None, None),
    ],
)
def test_location(location, arrangement, score, example, facts, make_job):
    job = make_job(location=location, arrangement=arrangement, description="Lead analytics.")
    result = evaluate(job, example.profile(), facts, today=TODAY)
    assert result.dimension("location").score == score


def test_industry_requirements_use_confirmed_industries(facts):
    assert assess("Experience in the fintech industry", facts).match is Match.MET
    assert assess("Experience in the aerospace industry", facts).match is Match.UNCERTAIN


def test_short_skill_names_do_not_match_inside_other_words():
    assert contains_term("R", "Python, R, SQL")
    assert not contains_term("R", "R&D budget")
    assert not contains_term("C", "C++ and C#")
    assert not contains_term("Go", "go to market")
