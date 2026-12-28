"""A new resume must never quietly remove or replace what the candidate has confirmed or typed in."""

import pytest

from careerpilot.automation.documents import (
    choose_resume,
    chosen_resume,
    current_hash,
    get_document,
    uploaded_resumes,
)
from careerpilot.db import AuditEvent
from careerpilot.resume import make_slug, profile_from_yaml, profile_to_yaml
from careerpilot.resume_update import apply, compare
from careerpilot.schemas import (
    ApplicationAnswer,
    Certification,
    Contact,
    Education,
    Experience,
    Industry,
    ProfileFile,
    Skill,
)
from careerpilot.workspace import CandidateWorkspace, NotFound

MANAGER = Experience(
    title="Analytics Manager", company="Example Insurance Group", start="2020-03",
    highlights=["Lead a team."],
)  # fmt: skip
ANALYST = Experience(
    title="Senior Analyst", company="Sample Retail Company", start="2015-06", end="2020-02"
)
DEGREE = Education(level="bachelor", field="Statistics", institution="Example State University")


def resume(**changes) -> ProfileFile:
    values = {
        "slug": "morgan-demo", "name": "Morgan Demo",
        "contact": Contact(email="morgan@example.com", phone="1"),
        "experience": [MANAGER, ANALYST], "education": [DEGREE],
        "skills": [Skill(name="SQL"), Skill(name="Power BI")],
    }  # fmt: skip
    return ProfileFile(**values | changes)


@pytest.fixture
def morgan(session, settings):
    """A confirmed profile with details that no resume mentions."""
    data = resume(
        contact=Contact(email="morgan@example.com", phone="1", links=["https://example.com/m"]),
        experience=[MANAGER.model_copy(update={"people_managed": 4, "domains": ["analytics"]}), ANALYST],
        skills=[Skill(name="SQL", years=12), Skill(name="Power BI", aliases=["PBI"])],
        certifications=[Certification(name="CPA")], industries=[Industry(name="insurance")],
        answers=[ApplicationAnswer(question="Why?", answer="Because.")],
    )  # fmt: skip
    ws = CandidateWorkspace.import_profile(session, data, settings, confirm_facts=True)
    session.commit()
    return ws


def snapshot(ws):
    return sorted((f.kind, f.status, str(f.content)) for f in ws.facts())


def test_the_same_resume_changes_nothing(morgan):
    result = compare(morgan, resume())
    assert (result.changes, result.same) == ([], 6)


def test_order_and_spelling_do_not_matter(morgan):
    other = resume(
        experience=[ANALYST, MANAGER.model_copy(update={"company": "EXAMPLE Insurance Group."})],
        skills=[Skill(name="PowerBI"), Skill(name="sql")],
    )
    assert compare(morgan, other).changes == []


def test_comparing_and_choosing_nothing_changes_nothing(morgan):
    before = snapshot(morgan)
    result = compare(morgan, resume(experience=[], skills=[Skill(name="Welding")], education=[]))
    assert {c.action for c in result.changes} == {"new", "missing"}
    apply(morgan, [], "x.docx")
    assert snapshot(morgan) == before


def test_details_the_resume_does_not_mention_are_kept(morgan):
    promoted = MANAGER.model_copy(
        update={"title": "Senior Analytics Manager", "highlights": ["Lead two teams."]}
    )
    [change] = compare(morgan, resume(experience=[promoted, ANALYST])).changes
    assert change.action == "changed"
    assert {f[0] for f in change.fields} == {"title", "highlights"}
    apply(morgan, [change], "new.docx")
    job = next(f for f in morgan.facts("verified") if "Senior Analytics" in str(f.content))
    assert (job.content["people_managed"], job.content["domains"]) == (4, ["analytics"])
    assert job.source == "corrected from profile-file"


def test_a_finished_job_is_a_change_even_without_other_differences(morgan):
    ended = MANAGER.model_copy(update={"end": Experience(**ANALYST.model_dump()).end})
    ended = Experience(**ended.model_dump() | {"end": "2026-06"})
    new = Experience(title="Director", company="Example Insurance Group", start="2026-07")
    result = compare(morgan, resume(experience=[new, ended, ANALYST]))
    assert [(c.action, c.content.title) for c in result.changes] == [
        ("new", "Director"), ("changed", "Analytics Manager"),
    ]  # fmt: skip
    assert [f[0] for f in result.changes[1].fields] == ["end"]


def test_kinds_a_resume_is_not_read_for_are_never_missing(morgan):
    empty = resume(experience=[], skills=[], education=[])
    missing = [c for c in compare(morgan, empty).changes if c.action == "missing"]
    assert sorted(c.content.kind for c in missing) == [
        "education", "experience", "experience", "skill", "skill",
    ]  # fmt: skip


def test_only_chosen_changes_are_carried_out(morgan):
    draft = resume(experience=[MANAGER], skills=[Skill(name="SQL"), Skill(name="Welding")])
    changes = {(c.action, c.content.kind): c for c in compare(morgan, draft).changes}
    assert set(changes) == {("new", "skill"), ("missing", "experience"), ("missing", "skill")}
    apply(morgan, [changes["new", "skill"], changes["missing", "experience"]], "new.docx")
    confirmed = str([f.content for f in morgan.facts("verified")])
    assert "Welding" in confirmed and "Power BI" in confirmed and "Senior Analyst" not in confirmed
    added = next(f for f in morgan.facts("verified") if f.content.get("name") == "Welding")
    assert added.source == "resume: new.docx"
    event = morgan.session.scalars(
        morgan.query(AuditEvent).where(AuditEvent.action == "resume.compared")
    ).one()
    assert event.detail == {"chosen": {"new": 1, "changed": 0, "missing": 1}}


def test_a_corrected_mistake_does_not_come_back(morgan):
    old = next(f for f in morgan.facts() if f.content.get("title") == "Senior Analyst")
    morgan.correct_fact(old.id, ANALYST.model_copy(update={"title": "Lead Analyst"}))
    refused = next(f for f in morgan.facts() if f.content.get("name") == "Power BI")
    morgan.set_fact_status(refused.id, "rejected")
    # The resume still says what was corrected and what was refused.
    draft = resume(skills=[Skill(name="SQL"), Skill(name="Power BI", aliases=["PBI"])])
    result = compare(morgan, draft)
    assert (result.changes, result.refused) == ([], 2)


def test_misread_entries_wait_for_a_check(morgan):
    odd = Experience(title="Clerk", company="REVIEW: employer not found", start="2010-01")
    [change] = compare(morgan, resume(experience=[MANAGER, ANALYST, odd])).changes
    assert apply(morgan, [change], "x.pdf") == 1
    [fact] = morgan.facts("unverified")
    assert fact.content["title"] == "Clerk"


def test_a_choice_belongs_to_exactly_what_was_shown(morgan):
    def key():
        return compare(morgan, resume(experience=[MANAGER])).changes[0].key

    first = key()
    old = next(f for f in morgan.facts() if f.content.get("title") == "Senior Analyst")
    morgan.correct_fact(old.id, ANALYST.model_copy(update={"title": "Lead Analyst"}))
    assert key() != first


# --- The file itself ---


def test_replacing_the_file_does_not_touch_facts(morgan, make_job):
    before = snapshot(morgan)
    old = morgan.add_document("resume", "old.docx", b"old")
    new = morgan.add_document("resume", "new.docx", b"new")
    job, _ = morgan.save_job(make_job())
    assert chosen_resume(morgan) is new  # Without a choice, the newest one.
    choose_resume(morgan, old)
    assert get_document(morgan, "resume", job, morgan.facts("verified"), None).sha256 == old.sha256
    # The same file again is still the same document, and can be chosen again.
    choose_resume(morgan, morgan.add_document("resume", "new.docx", b"new"))
    assert (chosen_resume(morgan), len(uploaded_resumes(morgan))) == (new, 2)
    assert snapshot(morgan) == before
    choose_resume(morgan, None)
    assert chosen_resume(morgan) is None
    assert current_hash(morgan, "resume", job, morgan.facts("verified")) != new.sha256


def test_another_persons_file_cannot_be_chosen(morgan, ws):
    with pytest.raises(NotFound):
        choose_resume(morgan, ws.add_document("resume", "alex.docx", b"alex"))


# --- The profile text ---


def test_the_complete_text_can_remove_what_was_entered_elsewhere(morgan, session, settings):
    morgan.confirm_fact(Skill(name="Forklift"), "facts-page")
    text = profile_to_yaml(morgan.profile_file())
    assert "Forklift" in text
    shorter = profile_from_yaml(text.replace("Forklift", "Crane"))
    names = lambda: {f.content.get("name") for f in morgan.facts() if f.kind == "skill"}  # noqa: E731
    CandidateWorkspace.import_profile(session, shorter, settings)
    assert "Forklift" in names()  # A file from elsewhere does not know about it.
    CandidateWorkspace.import_profile(session, shorter, settings, complete=True)
    assert names() == {"SQL", "Power BI", "Crane"}


@pytest.mark.parametrize(
    "name, taken, slug",
    [
        ("Morgan Demo", (), "morgan-demo"),
        ("Morgan Demo", ("morgan-demo", "morgan-demo-2"), "morgan-demo-3"),
        ("José Núñez", (), "jose-nunez"),
        ("李雷", (), "candidate"),
        ("A" * 80, (), "a" * 44),
    ],
)
def test_short_names(name, taken, slug):
    assert make_slug(name, taken) == slug
    assert ProfileFile(slug=slug, name=name)
