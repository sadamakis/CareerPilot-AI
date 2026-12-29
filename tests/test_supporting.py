"""Additional documents: evidence for the candidate, never a resume that is sent."""

import pytest

from careerpilot.automation.demo import demo_profile
from careerpilot.resume import UnreadableResume, profile_from_yaml, profile_to_yaml
from careerpilot.schemas import Tailoring
from careerpilot.services import evaluate_jobs, save_settings
from careerpilot.supporting import (
    add_supporting,
    confirm_accomplishment,
    confirm_statement,
    find_claims,
    remove_supporting,
    supporting_documents,
)
from careerpilot.versions import choose_resume, chosen_resume, uploaded_resumes
from careerpilot.workspace import CandidateWorkspace, NotFound

RESULTS = b"""Results at Example Insurance Group
- Cut the cost of claims by $4.2M within two years.
- Rebuilt the reporting team after a merger and kept every manager.
Short line
"""
LETTER = b"""Dear Ms. Example,

I lead with facts and with patience. I would be glad to join Old Employer Inc.

Kind regards,
Morgan Demo
"""


@pytest.fixture
def me(session, settings):
    ws = CandidateWorkspace.import_profile(session, demo_profile(), settings, confirm_facts=True)
    session.commit()
    return ws


def test_supporting_documents_never_become_the_resume(me):
    primary = me.add_document("resume", "cv.txt", b"My resume in two pages")
    for kind in ("supporting_resume", "supporting_results", "supporting_letter"):
        add_supporting(me, kind, f"{kind}.txt", f"{kind}: newer and longer".encode())
    assert chosen_resume(me) is primary
    assert uploaded_resumes(me) == [primary]
    assert len(supporting_documents(me)) == 3


def test_a_resume_is_not_turned_into_a_supporting_document(me):
    primary = me.add_document("resume", "cv.txt", b"My resume in two pages")
    with pytest.raises(ValueError, match="already one of your resumes"):
        add_supporting(me, "supporting_other", "copy.txt", b"My resume in two pages")
    assert chosen_resume(me) is primary


def test_a_file_made_by_careerpilot_cannot_become_the_original(me):
    made = me.add_document("generated_resume", "cv.docx", b"tailored")
    with pytest.raises(ValueError, match="Upload your own"):
        choose_resume(me, made)
    with pytest.raises(ValueError, match="made this file itself"):
        add_supporting(me, "supporting_other", "x.txt", b"tailored")


def test_claims_are_only_used_after_they_were_confirmed(me):
    before = me.facts()
    document = add_supporting(me, "supporting_results", "results.txt", RESULTS)
    claims = find_claims(me, document)
    assert [c.text for c in claims] == [
        "Cut the cost of claims by $4.2M within two years.",
        "Rebuilt the reporting team after a merger and kept every manager.",
    ]
    assert me.facts() == before
    fact = confirm_accomplishment(me, claims[0].text, claims[0].company, document)
    assert (fact.status, fact.source) == ("verified", "document: results.txt")
    assert claims[0].text not in [c.text for c in find_claims(me, document)]


def test_confirmed_statements_do_not_change_scores(me, make_job):
    job, _ = me.save_job(make_job())
    evaluate_jobs(me)
    before = (job.evaluation.score, job.evaluation.confidence, job.evaluation.result)
    confirm_accomplishment(me, "Led Snowflake and Power BI projects for 40 managers.", None)
    confirm_statement(me, "I build teams that last.", "summary")
    evaluate_jobs(me)
    assert (job.evaluation.score, job.evaluation.confidence, job.evaluation.result) == before


def test_sentences_of_an_earlier_letter_are_offered_one_by_one(me):
    document = add_supporting(me, "supporting_letter", "letter.txt", LETTER)
    assert [c.text for c in find_claims(me, document)] == [
        "I lead with facts and with patience.",
        "I would be glad to join Old Employer Inc.",
    ]
    with pytest.raises(ValueError, match="complete sentence"):
        confirm_statement(me, "no end", "letter")


def test_removing_a_document_keeps_what_was_confirmed(me):
    document = add_supporting(me, "supporting_results", "results.txt", RESULTS)
    path = me.file_of(document)
    fact = confirm_accomplishment(me, "Cut the cost of claims.", None, document)
    remove_supporting(me, document.id)
    assert supporting_documents(me) == [] and not path.exists()
    assert fact in me.facts("verified")
    primary = me.add_document("resume", "cv.txt", b"My resume")
    with pytest.raises(ValueError, match="Only additional"):
        remove_supporting(me, primary.id)


def test_another_candidate_has_no_access(me, ws):
    document = add_supporting(me, "supporting_results", "results.txt", RESULTS)
    assert supporting_documents(ws) == []
    with pytest.raises(NotFound):
        remove_supporting(ws, document.id)


def test_unreadable_documents_are_refused(me):
    with pytest.raises(UnreadableResume):
        add_supporting(me, "supporting_other", "picture.png", b"...")
    assert supporting_documents(me) == []


def test_the_profile_text_keeps_statements_and_limits(me, session, settings):
    confirm_accomplishment(me, "Cut the cost of claims by $4.2M.", "Example Insurance Group")
    confirm_statement(me, "I build teams that last.", "summary")
    limits = Tailoring(level=2, maximum_change=6, maximum_pages=2)
    save_settings(me, me.profile.model_copy(update={"tailoring": limits}))
    before = {f.fingerprint for f in me.facts()}
    text = profile_to_yaml(me.profile_file())
    again = CandidateWorkspace.import_profile(
        session, profile_from_yaml(text), settings, complete=True
    )
    assert {f.fingerprint for f in again.facts()} == before
    assert again.profile.tailoring == limits


def test_the_general_defaults_belong_to_nobody():
    assert Tailoring() == Tailoring(level=1, maximum_change=10, maximum_pages=None)
    with pytest.raises(ValueError):
        Tailoring(level=3)
