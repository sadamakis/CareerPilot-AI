"""Recruiter messages and follow-ups. All senders, employers and messages are fictional."""

from datetime import date, timedelta
from email.message import EmailMessage

import pytest
from sqlalchemy import update

from careerpilot.cli import main
from careerpilot.db import Application, Base, CandidateOwned, RecruiterMessage, utcnow
from careerpilot.followup import (
    accept,
    add_message,
    assign,
    dismiss,
    draft_follow_up,
    due_follow_ups,
    messages,
    read_message,
    set_follow_up,
    suggested_changes,
)
from careerpilot.history import submissions
from careerpilot.services import evaluate_jobs
from careerpilot.workflow import CANDIDATE, move, shortlist
from careerpilot.workspace import CandidateWorkspace, NotFound


def email(text, subject="Your application", sender="Jo Recruiter <jo@acme.example>", html=False):
    message = EmailMessage()
    message["From"], message["Subject"] = sender, subject
    message["To"], message["Date"] = "alex@example.com", "Sat, 05 Dec 2026 10:00:00 -0500"
    message.set_content(text, subtype="html" if html else "plain")
    return message.as_bytes()


@pytest.fixture
def sent(ws, application):
    return move(ws, application.id, "submitted", CANDIDATE)


REJECTION = (
    "Thank you for applying to Acme Lending. Unfortunately, we have decided to proceed with other "
    "candidates."
)
INVITATION = "Hello Alex, Acme Lending would like to schedule a call with you next week."


# --- Understanding a message ---


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("Thank you for applying. We have received your application.", "received"),
        (REJECTION, "rejection"),
        ("We regret to inform you that the position has been filled.", "rejection"),
        ("After careful review we will not be moving forward with your application.", "rejection"),
        (INVITATION, "interview"),
        ("Could you share your availability for an interview?", "interview"),
        ("We are delighted to offer you the position.", "offer"),
        # Both a refusal and an invitation: a person must read it.
        (
            "Unfortunately we are not free on Monday. Can we schedule an interview for Tuesday?",
            "unclear",
        ),
        ("Our newsletter: ten tips for your career.", "unclear"),
        # Only quoted from an earlier message.
        (
            "Thanks!\n\nOn Fri, Dec 4, 2026 Alex wrote:\nYou said the position has been filled.",
            "unclear",
        ),
    ],
)
def test_what_a_message_means(text, kind):
    assert read_message(email(text)).kind == kind


def test_reading_shows_the_sentence_it_relies_on():
    reading = read_message(email(f"<p>Hello</p><p>{INVITATION}</p>", html=True))
    assert reading.evidence == INVITATION
    assert reading.sender == "Jo Recruiter <jo@acme.example>"
    assert reading.sent_at.date() == date(2026, 12, 5)


def test_unusable_files_are_refused():
    for raw in (b"", b"not an email", b"x" * 6_000_000):
        with pytest.raises(ValueError):
            read_message(raw)


# --- Which application ---


def test_the_right_application_or_none(ws, sent, make_job):
    message, created = add_message(ws, email(INVITATION))
    assert created and message.application_id == sent.id
    assert add_message(ws, email(INVITATION)) == (message, False)
    other, _ = add_message(ws, email("Please schedule a call.", sender="x@elsewhere.example"))
    assert other.application_id is None

    job, _ = ws.save_job(
        make_job(
            source_job_id="2", url="https://boards.greenhouse.io/acme/jobs/2", title="Head of Risk"
        )
    )
    evaluate_jobs(ws, [job])
    second = move(ws, shortlist(ws, job.id).id, "submitted", CANDIDATE)
    # Two applications there now, so the employer alone is not enough.
    unclear, _ = add_message(ws, email(INVITATION, subject="Next steps"))
    assert unclear.application_id is None
    clear, _ = add_message(ws, email(INVITATION, subject="Head of Risk"))
    assert clear.application_id == second.id


# --- Nothing changes until the candidate accepts ---


def test_a_message_changes_nothing_by_itself(ws, sent):
    message, _ = add_message(ws, email(REJECTION))
    assert suggested_changes(ws, message) == ["rejected"]
    assert sent.state == "submitted"
    assert accept(ws, message.id) == ["rejected"]
    assert sent.state == "rejected"
    # The position stays in the history, so it is not applied to again.
    assert submissions(ws)[0].status == "confirmed"


def test_a_dismissed_message_changes_nothing(ws, sent):
    message, _ = add_message(ws, email(REJECTION))
    dismiss(ws, message.id)
    assert (sent.state, messages(ws, "pending")) == ("submitted", [])
    for action in (accept, dismiss):
        with pytest.raises(ValueError, match="already been dealt with"):
            action(ws, message.id)


def test_an_answer_settles_an_uncertain_submission(ws, application):
    move(ws, application.id, "handed_over", CANDIDATE)
    move(ws, application.id, "submission_unknown", CANDIDATE)
    message, _ = add_message(ws, email("Acme Lending has received your application."))
    assert accept(ws, message.id) == ["submitted"]
    assert (application.state, submissions(ws)[0].status) == ("submitted", "confirmed")


def test_an_invitation_after_a_handoff_takes_two_steps(ws, application):
    move(ws, application.id, "handed_over", CANDIDATE)
    message, _ = add_message(ws, email(INVITATION))
    assert accept(ws, message.id) == ["submitted", "interviewing"]
    assert (application.state, len(submissions(ws))) == ("interviewing", 1)


def test_an_unassigned_message_needs_the_candidate(ws, sent):
    message, _ = add_message(
        ws, email("We are delighted to offer you the job.", sender="a@b.example")
    )
    with pytest.raises(ValueError, match="which application"):
        accept(ws, message.id)
    assign(ws, message.id, sent.id)
    assert accept(ws, message.id) == ["offer"]


def test_impossible_changes_are_not_suggested(ws, sent):
    move(ws, sent.id, "rejected", CANDIDATE)
    message, _ = add_message(ws, email(INVITATION))
    assign(ws, message.id, sent.id)
    assert suggested_changes(ws, message) == []


# --- Following up ---


def test_follow_ups_are_due_after_a_while(ws, sent):
    today = date.today()
    assert due_follow_ups(ws) == []
    [(application, reason)] = due_follow_ups(ws, today + timedelta(days=10))
    assert application is sent and "10 days ago" in reason
    set_follow_up(ws, sent.id, today + timedelta(days=20))
    assert due_follow_ups(ws, today + timedelta(days=15)) == []
    assert "You planned" in due_follow_ups(ws, today + timedelta(days=20))[0][1]
    set_follow_up(ws, sent.id, None)
    add_message(ws, email("Acme Lending has received your application."))
    assert due_follow_ups(ws, today + timedelta(days=10)) == []


def test_the_follow_up_is_only_a_draft(ws, sent):
    draft = draft_follow_up(ws, sent.id)
    assert (draft.to, draft.attachments) == ("", [])
    assert "Director, Data Analytics" in draft.body and "Alex Example" in draft.body
    add_message(ws, email(INVITATION))
    assert draft_follow_up(ws, sent.id).to == "jo@acme.example"
    assert sent.state == "submitted"


def test_no_draft_for_something_never_submitted(ws, application):
    with pytest.raises(ValueError, match="not been submitted"):
        draft_follow_up(ws, application.id)


# --- Privacy ---


def test_messages_belong_to_one_candidate(ws, sent, session, example, settings):
    message, _ = add_message(ws, email(INVITATION))
    data = example.model_copy(update={"slug": "sam-example", "name": "Sam"})
    other = CandidateWorkspace.import_profile(session, data, settings)
    assert messages(other) == []
    for action in (accept, dismiss):
        with pytest.raises(NotFound):
            action(other, message.id)
    theirs, _ = add_message(other, email(INVITATION))  # The same email, kept separately.
    assert theirs.id != message.id and theirs.application_id is None
    with pytest.raises(NotFound):
        assign(other, theirs.id, sent.id)
    ws.delete_candidate(confirm="alex-example")
    assert [m.id for m in session.query(RecruiterMessage)] == [theirs.id]


def test_deleting_a_candidate_leaves_no_table_behind(ws, sent, session):
    add_message(ws, email(INVITATION))
    session.commit()
    ws.delete_candidate(confirm="alex-example")
    owned = [m.class_ for m in Base.registry.mappers if issubclass(m.class_, CandidateOwned)]
    assert len(owned) >= 13
    assert {
        model.__name__: session.query(model).count()
        for model in owned
        if session.query(model).count()
    } == {}


# --- Command line ---


def test_messages_from_the_command_line(ws, sent, settings, monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("CAREERPILOT_ENV", "dev")
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(settings.data_dir.parent))
    monkeypatch.setenv("CAREERPILOT_DATABASE_URL", settings.database_url)
    ws.session.execute(update(Application).values(submitted_at=utcnow() - timedelta(days=12)))
    ws.session.commit()
    assert main(["followups", "alex-example"]) == 0
    assert "12 days ago" in capsys.readouterr().out
    file = tmp_path / "mail.eml"
    file.write_bytes(email(INVITATION))
    assert main(["messages", "alex-example", str(file)]) == 0
    text = capsys.readouterr().out
    assert "Suggested status: interviewing" in text and "[1]" in text
    assert main(["messages", "alex-example", "--accept", "1"]) == 0
    ws.session.expire_all()
    assert sent.state == "interviewing"
