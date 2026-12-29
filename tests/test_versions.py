"""Versions for one job: made from the original, checked on paper, used only after approval."""

import hashlib

import pytest
from executives import ANALYTICS, OPERATIONS, POSTINGS, resume_of
from pdfs import simple_render

from careerpilot import rendering
from careerpilot.db import AuditEvent, Document, JobDocument
from careerpilot.docx_text import measure, read_paragraphs
from careerpilot.job_documents import (
    add_own_pdf,
    approval_problems,
    approve_version,
    make_resume,
    recommend_for,
    recommendation_fingerprint,
    show_on_paper,
    suggest_for,
)
from careerpilot.schemas import (
    Certification,
    ContactDetails,
    Experience,
    JobPosting,
    ProfileFile,
    Skill,
    Statement,
    Tailoring,
)
from careerpilot.services import evaluate_jobs, save_settings
from careerpilot.supporting import confirm_accomplishment
from careerpilot.tailoring import own_change
from careerpilot.versions import (
    approved_version,
    choose_resume,
    usable_document,
    version_problem,
    versions,
    withdraw_version,
)
from careerpilot.workspace import CandidateWorkspace, NotFound


def person(session, settings, who, **limits):
    """A fictional executive with a resume and confirmed facts."""
    ws = CandidateWorkspace.import_profile(
        session, ProfileFile(slug=who.slug, name=who.name), settings
    )
    contents = [
        ContactDetails(name=who.name, email=f"{who.slug}@example.com"),
        *(Experience(title=t, company=c, start="2010-01", highlights=b)
          for t, c, _, _, b in who.roles),
        *(Skill(name=s, aliases=who.aliases.get(s, [])) for s in (*who.skills, *who.unlisted)),
        *(Statement(text=s, use="summary") for s in who.prepared),
        Certification(name=who.certification),
    ]  # fmt: skip
    for content in contents:
        ws.confirm_fact(content)
    rules = Tailoring(**{"level": 1, "maximum_change": 10, "maximum_pages": 2} | limits)
    save_settings(
        ws,
        ws.profile.model_copy(update={"tailoring": rules, "resume_strategy": "decide"}),
    )
    choose_resume(ws, ws.add_document("resume", f"{who.slug}.docx", resume_of(who)))
    session.commit()
    return ws


def job_for(ws, identity):
    data = next(p for p in POSTINGS if p["source_job_id"] == identity)
    values = {k: v for k, v in data.items() if k != "who"}
    job, _ = ws.save_job(JobPosting(source="test", url="https://example.com/1", **values))
    evaluate_jobs(ws, [job])
    ws.session.commit()
    return job


@pytest.fixture
def casey(session, settings, monkeypatch):
    monkeypatch.setattr(rendering, "render", simple_render)
    return person(session, settings, ANALYTICS)


@pytest.fixture
def job(casey):
    return job_for(casey, "casey-fictional-1")


def finished(ws, job):
    row = make_resume(ws, job, suggest_for(ws, job).changes)
    return show_on_paper(ws, row.id)


def content(ws, document):
    return ws.file_of(document).read_bytes()


def test_from_suggestion_to_approval(casey, job):
    original = usable_document(casey, "resume", job).document
    before = hashlib.sha256(content(casey, original)).hexdigest()
    row = finished(casey, job)
    assert usable_document(casey, "resume", job).document is original  # Not approved yet.
    assert approval_problems(casey, row) == []
    approve_version(casey, row.id)

    used = usable_document(casey, "resume", job)
    assert used.document.sha256 == row.sha256 != original.sha256
    assert used.document.filename == original.filename and used.fact_ids
    texts = [p.text for p in read_paragraphs(content(casey, used.document))]
    assert any("Power BI" in t for t in texts)
    assert hashlib.sha256(content(casey, original)).hexdigest() == before == original.sha256
    [event] = casey.session.scalars(
        casey.query(AuditEvent).where(AuditEvent.action == "document.approved")
    )
    assert (event.actor, event.detail["sha256"]) == ("candidate", row.sha256)


def test_a_version_counts_for_one_job_only(casey, job):
    approve_version(casey, finished(casey, job).id)
    other = job_for(casey, "casey-fictional-3")
    assert usable_document(casey, "resume", other).document.kind == "resume"


def test_nothing_is_approved_without_a_pdf(casey, job):
    row = make_resume(casey, job, suggest_for(casey, job).changes)
    with pytest.raises(ValueError, match="on paper"):
        approve_version(casey, row.id)
    assert approved_version(casey, job, "resume") is None


def test_too_many_pages_cannot_be_approved(casey, job, monkeypatch):
    row = make_resume(casey, job, suggest_for(casey, job).changes)
    monkeypatch.setattr(rendering, "render", lambda c, f: simple_render(c, lines_per_page=20))
    show_on_paper(casey, row.id)
    assert row.result["pages"] > 2
    with pytest.raises(ValueError, match="your limit is 2"):
        approve_version(casey, row.id)


def test_word_that_fails_leaves_the_original_in_use(casey, job, monkeypatch):
    def fails(*_):
        raise rendering.RenderingUnavailable("Word is not installed")

    row = make_resume(casey, job, suggest_for(casey, job).changes)
    monkeypatch.setattr(rendering, "render", fails)
    with pytest.raises(rendering.RenderingUnavailable):
        show_on_paper(casey, row.id)
    assert row.result is None
    assert usable_document(casey, "resume", job).document.kind == "resume"


def test_the_candidates_own_pdfs_are_compared_too(casey, job):
    row = make_resume(casey, job, suggest_for(casey, job).changes)
    original = resume_of(ANALYTICS)
    with pytest.raises(ValueError, match="both PDFs"):
        add_own_pdf(casey, row.id, simple_render(original))
    # The PDF of the original by mistake: the new words are not in it.
    add_own_pdf(casey, row.id, simple_render(original), simple_render(original))
    assert any("does not show" in p for p in approval_problems(casey, row))
    new = content(
        casey, casey.get(type(usable_document(casey, "resume", job).document), row.document_id)
    )
    add_own_pdf(casey, row.id, simple_render(new), simple_render(original))
    approve_version(casey, row.id)
    assert approved_version(casey, job, "resume") is row


# --- What ends an approval ---


def _new_resume(ws, job):
    choose_resume(ws, ws.add_document("resume", "newer.docx", resume_of(OPERATIONS)))


def _posting(ws, job):
    job.description += "\n- Experience with Looker"


def _fact(ws, job):
    fact = next(f for f in ws.facts() if f.content.get("name") == "PowerBI")
    ws.set_fact_status(fact.id, "rejected")


def _limits(**changes):
    def apply(ws, job):
        rules = ws.profile.tailoring.model_copy(update=changes)
        save_settings(ws, ws.profile.model_copy(update={"tailoring": rules}))

    return apply


@pytest.mark.parametrize(
    "change, reason",
    [
        (_new_resume, "Your resume has changed"),
        (_posting, "The posting has changed"),
        (_fact, "not confirmed any more"),
        (_limits(maximum_change=1), "more than your limits"),
        (_limits(level=0), "more than your limits"),
        (_limits(maximum_pages=1), None),
    ],
    ids=["resume", "posting", "fact", "words", "level", "pages"],
)
def test_the_approval_ends_when_something_changes(casey, job, change, reason, monkeypatch):
    monkeypatch.setattr(rendering, "render", lambda c, f: simple_render(c, lines_per_page=45))
    row = finished(casey, job)
    approve_version(casey, row.id)
    change(casey, job)
    casey.session.flush()
    assert row.result["pages"] == 2
    problem = version_problem(casey, row)
    assert (reason or "more pages") in problem
    assert approved_version(casey, job, "resume") is None
    assert usable_document(casey, "resume", job).document.kind == "resume"


def test_without_a_limit_the_original_is_the_limit(casey, job, monkeypatch):
    """Also if the candidate removes the limit after the approval."""
    row = make_resume(casey, job, suggest_for(casey, job).changes)
    _limits(maximum_pages=3)(casey, job)
    original = resume_of(ANALYTICS)

    def longer(content, folder):
        return simple_render(content, lines_per_page=48 if content == original else 25)

    monkeypatch.setattr(rendering, "render", longer)
    show_on_paper(casey, row.id)
    assert (row.result["original_pages"], row.result["pages"]) == (2, 3)
    approve_version(casey, row.id)
    assert approved_version(casey, job, "resume") is row
    _limits(maximum_pages=None)(casey, job)
    assert "more pages" in version_problem(casey, row)


def test_the_pdf_of_a_version_cannot_become_the_resume_for_every_job(casey, job):
    row = finished(casey, job)
    pdf = casey.get(Document, row.rendering_id)
    again = casey.add_document("resume", "my-resume.pdf", content(casey, pdf))
    with pytest.raises(ValueError, match="PDF of a version for one job"):
        choose_resume(casey, again)
    other = job_for(casey, "casey-fictional-3")
    assert usable_document(casey, "resume", other).document.filename == "casey-fictional.docx"


def test_an_own_change_ends_with_the_fact_it_relies_on(session, settings, monkeypatch):
    monkeypatch.setattr(rendering, "render", simple_render)
    ws = person(session, settings, ANALYTICS, level=2)
    job, original = job_for(ws, "casey-fictional-1"), resume_of(ANALYTICS)
    fact = confirm_accomplishment(ws, "Advised 77 business teams.", None)
    summary = next(p for p in read_paragraphs(original) if p.text == ANALYTICS.summary)
    text = summary.text.replace("partner for business teams", "partner for 77 business teams")
    change = own_change(original, summary.key, text, ws.facts("verified"))
    assert change.fact_ids == [fact.id]
    row = make_resume(ws, job, [change])
    show_on_paper(ws, row.id)
    approve_version(ws, row.id)
    ws.set_fact_status(fact.id, "rejected")
    assert approved_version(ws, job, "resume") is None


def test_going_back_to_the_original(casey, job):
    row = finished(casey, job)
    approve_version(casey, row.id)
    withdraw_version(casey, row.id)
    assert usable_document(casey, "resume", job).document.kind == "resume"
    with pytest.raises(ValueError, match="already been approved"):
        approve_version(casey, row.id)


# --- Versions ---


def test_versions_are_frozen_and_measured_against_the_original(casey, job):
    changes = suggest_for(casey, job).changes
    first = make_resume(casey, job, changes)
    show_on_paper(casey, first.id)
    approve_version(casey, first.id)
    second = make_resume(casey, job, changes[:1])
    assert [v.version for v in versions(casey, job, "resume")] == [2, 1]
    original = resume_of(ANALYTICS)
    document = casey.get(type(usable_document(casey, "resume", job).document), second.document_id)
    assert second.details["changed"] == measure(original, content(casey, document)).changed
    assert second.details["changed"] < first.details["changed"]
    show_on_paper(casey, second.id)
    approve_version(casey, second.id)
    assert first.ended_at is not None  # Only one version is in use.
    casey.session.commit()

    for name, value in (("sha256", "x"), ("details", {}), ("result", {}), ("approved_at", None)):
        setattr(second, name, value)
        with pytest.raises(RuntimeError, match="cannot be changed"):
            casey.session.flush()
        casey.session.rollback()


def test_the_same_choice_makes_the_same_version(casey, job):
    changes = suggest_for(casey, job).changes
    assert make_resume(casey, job, changes) is make_resume(casey, job, changes)
    with pytest.raises(ValueError, match="No change was accepted"):
        make_resume(casey, job, [])


def test_a_protected_change_is_approved_separately(session, settings, monkeypatch):
    monkeypatch.setattr(rendering, "render", simple_render)
    ws = person(session, settings, ANALYTICS, level=2)
    job = job_for(ws, "casey-fictional-1")
    bullet = next(p for p in read_paragraphs(resume_of(ANALYTICS)) if "140 manual" in p.text)
    change = own_change(
        resume_of(ANALYTICS), bullet.key, bullet.text.replace("every week", "each week"),
        ws.facts("verified"),
    )  # fmt: skip
    row = make_resume(ws, job, [change])
    show_on_paper(ws, row.id)
    with pytest.raises(ValueError, match="protected statement was changed"):
        approve_version(ws, row.id)
    approve_version(ws, row.id, protected_too=True)
    assert approved_version(ws, job, "resume") is row


def test_the_candidates_wording_replaces_suggestions_for_the_same_statement(
    session, settings, monkeypatch
):
    monkeypatch.setattr(rendering, "render", simple_render)
    ws = person(session, settings, ANALYTICS, level=2)
    job, original = job_for(ws, "casey-fictional-1"), resume_of(ANALYTICS)
    suggested = suggest_for(ws, job).changes
    line = next(p for p in read_paragraphs(original) if p.text.startswith("SQL"))
    own = own_change(original, line.key, f"{line.text} | Mentoring", ws.facts("verified"))
    row = make_resume(ws, job, [*suggested, own])
    kept = row.details["changes"]
    assert [c["kind"] for c in kept if c["paragraph"] == line.key] == ["own"]
    assert {c["kind"] for c in kept} == {"own", "sentence"}


def test_unsupported_or_excessive_versions_are_never_made(casey, job):
    changes = suggest_for(casey, job).changes
    _limits(maximum_change=1)(casey, job)
    with pytest.raises(ValueError, match="your limit is 1%.*Your original is used"):
        make_resume(casey, job, changes)
    assert versions(casey, job, "resume") == []


def test_pdf_resumes_are_not_adapted(casey, job):
    choose_resume(casey, casey.add_document("resume", "cv.pdf", b"%PDF-1.7"))
    result = suggest_for(casey, job)
    assert result.changes == [] and "Only Word files" in result.reason


# --- Isolation ---


def test_another_candidate_cannot_see_or_approve_it(casey, job, session, settings):
    row = finished(casey, job)
    jordan = person(session, settings, OPERATIONS)
    for action in (approve_version, show_on_paper, withdraw_version):
        with pytest.raises(NotFound):
            action(jordan, row.id)
    assert list(session.scalars(jordan.query(JobDocument))) == []


def test_deleting_a_candidate_deletes_the_versions(casey, job, session):
    finished(casey, job)
    casey.delete_candidate(confirm=casey.candidate.slug)
    assert session.query(JobDocument).count() == 0


# --- G8.8: application resume strategy ---


def test_existing_profile_without_strategy_defaults_to_original(session, settings):
    ws = CandidateWorkspace.import_profile(
        session, ProfileFile(slug="safe-default", name="Safe Default"), settings
    )
    assert ws.profile.resume_strategy == "original"


def test_original_strategy_never_uses_a_tailored_resume(casey, job):
    original = usable_document(casey, "resume", job).document
    row = finished(casey, job)
    approve_version(casey, row.id)

    save_settings(
        casey,
        casey.profile.model_copy(update={"resume_strategy": "original"}),
    )
    used = usable_document(casey, "resume", job)
    assert used.document is original
    assert used.document.sha256 != row.sha256


def test_decide_strategy_uses_the_approved_tailored_resume(casey, job):
    row = finished(casey, job)
    approve_version(casey, row.id)
    save_settings(
        casey,
        casey.profile.model_copy(update={"resume_strategy": "decide"}),
    )
    used = usable_document(casey, "resume", job)
    assert used.document.sha256 == row.sha256


def test_strategy_change_only_affects_future_selection(casey, job):
    original = usable_document(casey, "resume", job).document
    row = finished(casey, job)
    approve_version(casey, row.id)
    save_settings(
        casey,
        casey.profile.model_copy(update={"resume_strategy": "original"}),
    )
    assert usable_document(casey, "resume", job).document is original
    assert approved_version(casey, job, "resume").id == row.id


def test_recommendation_is_automatic_and_explains_the_change(casey, job):
    recommendation = recommend_for(casey, job)
    assert recommendation.outcome in ("original", "tailoring", "unsafe")
    assert recommendation.reason
    if recommendation.outcome == "tailoring":
        assert recommendation.changed_percent <= casey.profile.tailoring.maximum_change
        assert recommendation.proposal.changes
        assert recommendation.fingerprint == recommendation_fingerprint(casey, job)


def test_recommendation_fingerprint_changes_with_job_or_settings(casey, job):
    before = recommendation_fingerprint(casey, job)
    save_settings(
        casey,
        casey.profile.model_copy(
            update={"tailoring": Tailoring(level=2, maximum_change=10, maximum_pages=2)}
        ),
    )
    assert recommendation_fingerprint(casey, job) != before
