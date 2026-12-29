"""Complete applications in a real browser, against the local test website only.

The site records what it receives, so these tests check what was really sent.
"""

import io
import threading

import pytest
from docx import Document as open_docx
from pdfs import (
    approve,
    approve_general_resume,
    approve_letter,
    approve_tailored_resume,
    resume_with_skills,
)
from sqlalchemy import text

from careerpilot import attempts as attempts_module
from careerpilot.attempts import attempts
from careerpilot.automation.demo import demo_profile, give_resume
from careerpilot.automation.forms import plan_answers
from careerpilot.automation.runner import TEST_SITE, execute, prepare, run
from careerpilot.automation.testsite import JOB, LocalSite, import_test_job
from careerpilot.db import Document, Fact, open_database
from careerpilot.history import record_external, submissions
from careerpilot.letters import make_letter
from careerpilot.packages import content_of, latest_package
from careerpilot.policy import FormField, FormReport
from careerpilot.safety import resume
from careerpilot.schemas import ApplicationAnswer
from careerpilot.versions import choose_resume, chosen_resume, withdraw_version
from careerpilot.workflow import (
    CANDIDATE,
    move,
    prepare_package,
    request_authorization,
    shortlist,
)
from careerpilot.workspace import CandidateWorkspace

FAST = 3_000  # Milliseconds; shorter than the site's "slow" fault.


@pytest.fixture
def site():
    with LocalSite() as site:
        yield site


@pytest.fixture
def me(session, settings):
    ws = CandidateWorkspace.import_profile(session, demo_profile(), settings, confirm_facts=True)
    give_resume(ws)
    profile = ws.profile.model_dump(mode="json")
    profile["resume_strategy"] = "decide"
    ws.candidate.profile = profile
    session.commit()
    return ws


@pytest.fixture
def approved(me, site):
    """An application that has been prepared and authorized but not started."""
    application = shortlist(me, import_test_job(me, site).id)
    prepare(me, application.id, TEST_SITE)
    decision = request_authorization(me, application.id)
    assert decision.outcome == "authorized", decision.reasons
    me.session.commit()
    return application


def at(step, action):
    """Do something at a given moment of an attempt."""
    return lambda name, page: action(page) if name == step else None


def close_browser(page):
    page.context.browser.close()


def elsewhere(ws):
    session = open_database(ws.settings.database_url)()
    return CandidateWorkspace.open(session, ws.candidate.slug, ws.settings)


def last_attempt(ws, application):
    return attempts(ws, application.id)[-1]


# --- Success ---


def test_job_to_confirmation_without_intervention(me, site):
    job = import_test_job(me, site)
    [result] = run(me)
    assert result.state == "submitted"

    [received] = site.received
    assert received.fields == {
        "first_name": "Morgan",
        "last_name": "Demo",
        "email": "morgan.demo@example.com",
        "phone": "555-010-0177",
        "linkedin": "https://www.linkedin.com/in/morgan-demo-example",
        "fax": "",  # Hidden trap for bots.
        "work_authorization": "1",
        "sponsorship": "0",
        "sql_years": "15",
        "source": "Job board",
        "other": "",  # Optional and unknown, so left empty.
        "certify": "on",  # "marketing" was ticked by the site and must be cleared.
    }
    package = content_of(latest_package(me, job.application.id))
    assert received.files == {d.field: (d.filename, d.sha256) for d in package.documents}
    assert set(received.files) == {"resume"}  # The optional letter was not approved.

    [entry] = submissions(me)
    assert (entry.origin, entry.status) == ("agent", "confirmed")
    assert "TEST-0001" in entry.confirmation
    assert job.application.resume_version.startswith("Morgan-Demo-Resume.docx")
    assert last_attempt(me, job.application).outcome == "submitted"

    assert run(me) == []
    assert len(site.received) == 1


def test_uploaded_resume_is_preferred_to_the_template(me, site):
    uploaded = me.add_document("resume", "My CV.docx", b"the candidate's own file")
    import_test_job(me, site)
    run(me)
    assert site.received[0].files["resume"] == ("My CV.docx", uploaded.sha256)


def test_a_generated_resume_contains_only_confirmed_facts(me, site):
    choose_resume(me, None)
    fact = next(f for f in me.facts() if f.content.get("name") == "Tableau")
    me.set_fact_status(fact.id, "unverified")
    approve_general_resume(me)
    application = shortlist(me, import_test_job(me, site).id)
    [item] = content_of(prepare(me, application.id, TEST_SITE)).documents
    with open(me.get(Document, item.document_id).stored_path, "rb") as file:
        words = "\n".join(p.text for p in open_docx(io.BytesIO(file.read())).paragraphs)
    assert "Python" in words and "Tableau" not in words
    assert item.fact_ids and fact.id not in item.fact_ids


def test_a_resume_nobody_approved_is_not_sent(me, site):
    choose_resume(me, None)
    import_test_job(me, site)
    [result] = run(me)
    assert result.state == "exception" and "Resume (needs your approval)" in result.detail
    assert site.received == []


def test_an_approved_letter_and_version_are_sent_for_this_job_only(me, site):
    job = import_test_job(me, site)
    site.postings[102] = JOB | {"title": "Head of Reporting", "requisition": "REQ-2002"}
    import_test_job(me, site, number=102)
    letter, original = approve_letter(me, job), chosen_resume(me)
    choose_resume(me, me.add_document("resume", "cv.docx", resume_with_skills(me, "Tableau")))
    version = approve_tailored_resume(me, job)
    assert version and version.sha256 != original.sha256
    run(me)
    sent = {r.job: {k: sha for k, (_, sha) in r.files.items()} for r in site.received}
    assert sent[101] == {
        "resume": version.sha256, "cover_letter": letter.sha256,
    }  # fmt: skip
    assert sent[102] == {"resume": chosen_resume(me).sha256}


def test_a_required_letter_waits_for_the_candidate(me):
    with LocalSite(fault="letter_required") as site:
        job = import_test_job(me, site)
        [result] = run(me)
        assert result.state == "exception"
        assert "Cover letter (needs your approval)" in result.detail
        assert run(me) == [] and site.received == []
        letter = approve_letter(me, job)
        move(me, job.application.id, "shortlisted", CANDIDATE)
        [result] = run(me)
        assert result.state == "submitted"
        assert site.received[0].files["cover_letter"][1] == letter.sha256


@pytest.mark.parametrize("what", ["withdrawn", "replaced", "posting"])
def test_a_document_changed_after_the_authorization_is_not_sent(me, site, what):
    job = import_test_job(me, site)
    letter = approve_letter(me, job)
    application = shortlist(me, job.id)
    prepare(me, application.id, TEST_SITE)
    assert request_authorization(me, application.id).outcome == "authorized"
    if what == "withdrawn":
        withdraw_version(me, letter.id)
    elif what == "replaced":
        text = letter.details["text"].replace("Thank you for your consideration.", "Thank you.")
        approve(me, make_letter(me, job, text))
    else:
        job.description += " One more duty."
    me.session.commit()
    [result] = run(me)
    assert result.state == "exception" and "cover letter" in result.detail
    assert site.received == []


def test_a_letter_approved_later_is_not_forgotten(me, approved, site):
    approve_letter(me, approved.job)
    [result] = run(me)
    assert result.state == "exception" and "is not included yet" in result.detail
    assert site.received == []


def test_a_kit_is_replaced_by_an_inspected_package_before_sending(me, site, approved):
    """Even if a kit was made after the approval, only the real form counts."""
    content = content_of(latest_package(me, approved.id))
    prepare_package(
        me, approved.id, documents=content.documents, answers=content.answers, form=content.form
    )
    assert content_of(latest_package(me, approved.id)).provenance == "published"
    assert run(me)[0].state == "submitted"
    assert content_of(latest_package(me, approved.id)).provenance == "inspected"
    assert last_attempt(me, approved).context["validated"]


def test_preparing_again_without_changes_reuses_the_package(me, site):
    application = shortlist(me, import_test_job(me, site).id)
    first = prepare(me, application.id, TEST_SITE)
    assert prepare(me, application.id, TEST_SITE).id == first.id


# --- Authorization ---


def test_turning_automation_off_while_filling_stops_it(me, site, approved):
    def turn_off(_):
        other = elsewhere(me)
        profile = other.profile.model_dump(mode="json")
        profile["authorization"]["mode"] = "off"
        other.candidate.profile = profile
        other.session.commit()
        other.session.close()

    execute(me, approved.id, TEST_SITE, observe=at("verified", turn_off))
    assert site.received == []
    assert approved.state == "exception"
    assert "turned off" in last_attempt(me, approved).detail


def test_changed_contact_details_stop_it(me, site, approved):
    def change_email(_):
        other = elsewhere(me)
        profile = demo_profile()
        profile.contact.email = "new@example.com"
        CandidateWorkspace.import_profile(other.session, profile, me.settings, confirm_facts=True)
        other.session.commit()
        other.session.close()

    execute(me, approved.id, TEST_SITE, observe=at("filled", change_email))
    assert site.received == []
    assert "not supported by confirmed facts" in last_attempt(me, approved).detail


def test_a_reused_fact_id_does_not_count_as_the_approved_fact(me, site):
    """SQLite gives a new row the ID of a deleted one if it was the highest."""
    newest = max(me.facts(), key=lambda f: f.id)
    assert newest.content["answer"] == "No"
    application = shortlist(me, import_test_job(me, site).id)
    prepare(me, application.id, TEST_SITE)
    assert request_authorization(me, application.id).outcome == "authorized"
    profile = demo_profile()
    profile.answers[-1].answer = "Yes"
    me.session.delete(newest)
    me.session.commit()
    CandidateWorkspace.import_profile(me.session, profile, me.settings, confirm_facts=True)
    me.session.commit()
    assert me.get(Fact, newest.id).content["answer"] == "Yes"
    [result] = run(me)
    assert (result.state, site.received) == ("exception", [])


def test_modified_package_stops_it(me, site, approved):
    package = latest_package(me, approved.id)
    changed = str(package.content).replace("'", '"')
    assert "morgan.demo@example.com" in changed
    me.session.execute(
        text(
            "UPDATE application_packages SET content = "
            "replace(content, 'morgan.demo@example.com', 'someone.else@example.com')"
        )
    )
    me.session.commit()
    [result] = run(me)
    assert (result.state, site.received) == ("exception", [])
    assert "altered" in result.detail


def test_page_changed_after_the_check_stops_it(me, site, approved):
    def tamper(page):
        page.locator("[name=sql_years]").evaluate("e => { e.value = '40' }")

    execute(me, approved.id, TEST_SITE, observe=at("verified", tamper))
    assert (approved.state, site.received) == ("failed", [])
    assert "sql_years" in last_attempt(me, approved).detail


@pytest.mark.parametrize(
    ("fault", "reason"),
    [
        ("new_question", "Which of our products do you use most?"),
        ("silent_check", "checks silently"),
        ("login", "new account"),
    ],
)
def test_forms_beyond_the_rules_go_to_the_candidate(me, site, fault, reason):
    job = import_test_job(me, site)
    site.fault = fault
    [result] = run(me)
    assert (result.state, site.received) == ("exception", [])
    assert reason in result.detail
    assert attempts(me, job.application.id) == []


@pytest.mark.parametrize("fault", ["new_question", "captcha", "silent_check", "login"])
def test_form_that_changes_after_approval_goes_to_the_candidate(me, site, approved, fault):
    site.fault = fault
    execute(me, approved.id, TEST_SITE)
    assert (approved.state, site.received) == ("exception", [])


def test_unapproved_declaration_goes_to_the_candidate(me, site):
    profile = me.profile.model_dump(mode="json")
    profile["authorization"]["approved_declarations"] = []
    me.candidate.profile = profile
    import_test_job(me, site)
    [result] = run(me)
    assert (result.state, site.received) == ("exception", [])
    assert "I certify that" in result.detail


def test_nothing_happens_while_automation_is_off(me, site):
    profile = me.profile.model_dump(mode="json")
    profile["authorization"]["mode"] = "off"
    me.candidate.profile = profile
    job = import_test_job(me, site)
    assert run(me) == []
    assert job.application is None


# --- Longer forms ---


def test_several_pages_custom_controls_and_questions_that_appear_later(me, site):
    job = import_test_job(me, site, number=201)
    [result] = run(me)
    assert result.state == "submitted", (result.detail, last_attempt(me, job.application).detail)
    [received] = site.received
    assert received.fields == {
        "first_name": "Morgan",
        "last_name": "Demo",
        "email": "morgan.demo@example.com",
        "location": "Tampa, Florida, United States",  # Not Tampa, Kansas.
        "country": "United States of America",
        "work_authorization": "1",
        "languages": "en,es",
        "source": "Other",
        "source_detail": "A job board",  # Only asked because of the answer before.
        "certify": "on",
    }
    assert list(received.files) == ["resume"]
    package = content_of(latest_package(me, job.application.id))
    # What was approved is the entry that was really chosen.
    assert "Tampa, Florida, United States" in {a.answer for a in package.answers}


def test_preparing_sends_nothing(me, site, monkeypatch):
    requests = []
    handler = site.RequestHandlerClass
    original = handler.do_POST
    monkeypatch.setattr(handler, "do_POST", lambda h: (requests.append(h.path), original(h)))
    for number in (101, 201):
        application = shortlist(me, import_test_job(me, site, number=number).id)
        assert content_of(prepare(me, application.id, TEST_SITE)).form.unanswered_questions == []
    assert requests == []


def test_uncertain_search_result_goes_to_the_candidate(me, site):
    site.fault = "ambiguous_place"
    import_test_job(me, site, number=201)
    [result] = run(me)
    assert (result.state, site.received) == ("exception", [])
    assert "Location" in result.detail and "Later pages" in result.detail


def test_open_question_on_a_later_page_is_found_before_approval(me, site):
    site.fault = "new_question"
    job = import_test_job(me, site, number=201)
    [result] = run(me)
    assert (result.state, site.received) == ("exception", [])
    assert "Which of our products do you use most?" in result.detail
    # The candidate answers once, and the application continues by itself.
    question = "Which of our products do you use most?"
    me.confirm_fact(ApplicationAnswer(question=question, answer="Example Product"))
    move(me, job.application.id, "shortlisted", CANDIDATE)
    assert run(me)[0].state == "submitted"
    assert site.received[0].fields["product"] == "Example Product"


# --- Embedded forms, separate upload hosts and pages the server stores ---


def allow(ws, **rules):
    profile = ws.profile.model_dump(mode="json")
    profile["authorization"] |= rules
    ws.candidate.profile = profile
    ws.session.commit()


def test_embedded_form_with_a_separate_upload_host_and_a_button_dropdown(me, site):
    job = import_test_job(me, site, number=301)
    [result] = run(me)
    assert result.state == "submitted", (result.detail, last_attempt(me, job.application).detail)
    [received] = site.received
    assert received.fields["first_name"] == "Morgan"
    assert received.fields["source"] == "Job board"
    # The same file went to the storage host, once, and only while applying.
    assert site.storage.stored == [received.files["resume"][1]]
    assert "TEST-0001" in submissions(me)[0].confirmation


def test_the_upload_host_can_be_used_for_nothing_else(me, site):
    application = shortlist(me, import_test_job(me, site, number=301).id)
    prepare(me, application.id, TEST_SITE)
    assert site.storage.stored == []  # Preparing sends nothing there either.
    assert request_authorization(me, application.id).outcome == "authorized"
    outcomes = []

    def try_reading(page):
        script = "u => fetch(u, {mode: 'no-cors'}).then(() => 'reached', () => 'blocked')"
        outcomes.append(page.evaluate(script, site.storage_url))

    execute(me, application.id, TEST_SITE, observe=at("opened", try_reading))
    assert outcomes == ["blocked"]


def test_stored_pages_need_the_candidates_permission(me, site):
    import_test_job(me, site, number=401)
    [result] = run(me)
    assert (result.state, site.received, site.drafts) == ("exception", [], [])
    assert "Later pages of the form have not been read" in result.detail


def test_stored_pages_are_filled_in_one_by_one(me, site):
    allow(me, allow_saving_drafts=True)
    job = import_test_job(me, site, number=401)
    [result] = run(me)
    assert result.state == "submitted", (result.detail, last_attempt(me, job.application).detail)
    [received] = site.received
    assert received.fields == {
        "first_name": "Morgan",
        "last_name": "Demo",
        "email": "morgan.demo@example.com",
        "work_authorization": "1",
        "certify": "on",
    }
    assert list(received.files) == ["resume"]


@pytest.mark.parametrize("obstacle", ["dry_run", "platform", "duplicate"])
def test_nothing_is_stored_if_the_application_could_not_be_sent_anyway(me, site, obstacle):
    allow(me, allow_saving_drafts=True)
    application = shortlist(me, import_test_job(me, site, number=401).id)
    if obstacle == "dry_run":
        allow(me, mode="dry_run")
    elif obstacle == "platform":
        allow(me, allowed_platforms=[])
    else:
        record_external(me, employer="Example Test Employer", title="X", requisition_id="REQ-1001")
    package = content_of(prepare(me, application.id, TEST_SITE))
    assert package.form.incomplete
    assert site.drafts == []


def test_open_question_on_a_stored_page_is_not_guessed(me, site):
    allow(me, allow_saving_drafts=True)
    site.fault = "new_question"
    import_test_job(me, site, number=401)
    [result] = run(me)
    assert (result.state, site.received) == ("exception", [])
    assert "Which of our products do you use most?" in result.detail


def test_a_crash_between_stored_pages_starts_again_and_sends_once(me, site, retry_now):
    allow(me, allow_saving_drafts=True)
    application = shortlist(me, import_test_job(me, site, number=401).id)
    prepare(me, application.id, TEST_SITE)
    assert request_authorization(me, application.id).outcome == "authorized"
    execute(me, application.id, TEST_SITE, observe=at("filled", close_browser))
    assert (application.state, site.received) == ("failed", [])
    assert submissions(me) == []
    assert run(me)[0].state == "submitted"
    assert len(site.received) == 1


def test_a_form_cannot_be_submitted_before_the_final_check(me, site, approved):
    """Even if something on the page tries to."""
    received = []

    def submit_early(page):
        page.evaluate("document.forms[0].submit()")
        page.wait_for_timeout(500)
        received.append(len(site.received))

    execute(me, approved.id, TEST_SITE, observe=at("filled", submit_early))
    assert received == [0]
    assert len(submissions(me)) == len(site.received)


# --- Human verification ---


def pass_verification(page):
    page.locator("#human").click()


@pytest.mark.parametrize("number", [101, 201])
def test_pauses_for_a_person_and_continues(me, site, number):
    site.fault = "captcha"
    job = import_test_job(me, site, number=number)
    [result] = run(me)
    assert (result.state, site.received) == ("needs_verification", [])
    assert "--attended" in result.detail
    assert run(me) == []  # Unattended runs leave it alone.
    steps = []

    def person(step, page):
        steps.append(step)
        if step == "waiting_for_human":
            pass_verification(page)

    [result] = run(me, attended=True, visible=False, observe=person)
    assert result.state == "submitted"
    assert "waiting_for_human" in steps and steps[-1] == "submitting"
    assert len(site.received) == 1
    assert [a.outcome for a in attempts(me, job.application.id)] == ["failed", "submitted"]


def test_rules_are_checked_again_after_the_verification(me, site):
    site.fault = "captcha"
    import_test_job(me, site)
    run(me)

    def person(step, page):
        if step == "waiting_for_human":
            pass_verification(page)
            other = elsewhere(me)
            profile = other.profile.model_dump(mode="json")
            profile["authorization"]["mode"] = "off"
            other.candidate.profile = profile
            other.session.commit()
            other.session.close()

    [result] = run(me, attended=True, visible=False, observe=person)
    assert (result.state, site.received) == ("exception", [])


def test_nobody_there_means_it_keeps_waiting_for_later(me, site):
    site.fault = "captcha"
    import_test_job(me, site)
    for _ in range(4):  # Not limited like failures.
        [result] = run(me, attended=True, visible=False, wait_for_person=0.5)
        assert (result.state, site.received) == ("needs_verification", [])


# --- Duplicates ---


def test_position_applied_to_outside_careerpilot_is_left_alone(me, site):
    record_external(me, employer="Example Test Employer", title="Old", requisition_id="REQ-1001")
    job = import_test_job(me, site)
    assert run(me) == []
    prepare(me, shortlist(me, job.id).id, TEST_SITE)
    assert "Already applied" in run(me)[0].detail
    assert site.received == []


@pytest.mark.parametrize("ending", ["withdrawn", "rejected"])
def test_finished_applications_are_never_sent_again(me, site, ending):
    job = import_test_job(me, site)
    run(me)
    move(me, job.application.id, ending, CANDIDATE)
    if ending == "withdrawn":
        move(me, job.application.id, "shortlisted", CANDIDATE)
    import_test_job(me, site, number=102)  # The same requisition, posted again.
    run(me)
    assert len(site.received) == 1


def test_simultaneous_runs_send_once(me, site):
    import_test_job(me, site)
    import_test_job(me, site, number=102)
    barrier, errors = threading.Barrier(3), []

    def work():
        mine = elsewhere(me)
        try:
            barrier.wait(timeout=30)
            run(mine)
        except Exception as error:
            # Losing a race may fail, as long as nothing is sent twice.
            errors.append(error)
        finally:
            mine.session.close()

    threads = [threading.Thread(target=work) for _ in range(3)]
    [t.start() for t in threads]
    [t.join(timeout=120) for t in threads]
    assert not any(t.is_alive() for t in threads)
    me.session.expire_all()
    run(me)  # Finish anything a losing run left behind.
    assert len(site.received) == 1
    assert len(submissions(me)) == 1


# --- Failures before anything was sent ---


@pytest.fixture
def retry_now(monkeypatch):
    monkeypatch.setattr(attempts_module, "RETRY_DELAY", attempts_module.timedelta(0))


def test_browser_crash_while_filling_is_retried_safely(me, site, approved, retry_now):
    execute(me, approved.id, TEST_SITE, observe=at("filled", close_browser))
    assert (approved.state, site.received) == ("failed", [])
    assert last_attempt(me, approved).failure == "browser_crash"
    assert submissions(me) == []
    [result] = run(me)
    assert result.state == "submitted"
    assert [a.outcome for a in attempts(me, approved.id)] == ["failed", "submitted"]
    assert len(site.received) == 1


@pytest.mark.parametrize(
    ("fault", "failure"), [("slow", "timeout"), ("unavailable", "site_unavailable")]
)
def test_temporary_site_problems_are_retried_later(me, site, approved, retry_now, fault, failure):
    site.fault = fault
    execute(me, approved.id, TEST_SITE, timeout=FAST)
    assert (approved.state, last_attempt(me, approved).failure) == ("failed", failure)
    site.fault = None
    assert run(me)[0].state == "submitted"
    assert len(site.received) == 1


def test_retries_wait_and_stop(me, site, approved, monkeypatch):
    site.fault = "unavailable"
    execute(me, approved.id, TEST_SITE)
    assert "too soon" in run(me)[0].detail
    monkeypatch.setattr(attempts_module, "RETRY_DELAY", attempts_module.timedelta(0))
    run(me)
    run(me)
    assert run(me) == []  # Paused after three failures.
    resume(me)
    assert "All 3 attempts" in run(me)[0].detail
    assert len(attempts(me, approved.id)) == 3


def test_site_down_during_preparation_leaves_the_application_ready(me, site):
    job = import_test_job(me, site)
    site.fault = "unavailable"
    [result] = run(me)
    assert (result.state, result.detail) == ("shortlisted", "The site answered HTTP 503")
    site.fault = None
    run(me)
    assert job.application.state == "submitted"


def test_refused_upload_is_not_submitted_or_retried(me, site, approved, retry_now):
    site.fault = "upload_error"
    execute(me, approved.id, TEST_SITE)
    assert (approved.state, last_attempt(me, approved).failure) == ("failed", "upload_rejected")
    site.fault = None
    assert "needs your attention" in run(me)[0].detail
    assert site.received == []


def test_validation_errors_from_the_site_are_not_a_submission(me, site, approved, retry_now):
    site.fault = "reject"
    execute(me, approved.id, TEST_SITE)
    attempt = last_attempt(me, approved)
    assert (approved.state, attempt.failure) == ("failed", "rejected_by_site")
    assert "phone number is not valid" in attempt.detail
    assert submissions(me) == []
    site.fault = None
    run(me)
    assert site.received == []


def test_interruption_before_submitting_can_be_retried(me, site, approved, retry_now):
    def interrupt(_):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        execute(me, approved.id, TEST_SITE, observe=at("filled", interrupt))
    assert (approved.state, last_attempt(me, approved).failure) == ("failed", "interrupted")
    assert run(me)[0].state == "submitted"
    assert len(site.received) == 1


# --- Uncertain outcomes ---


@pytest.mark.parametrize("fault", ["no_confirmation", "drop_connection"])
def test_received_but_unconfirmed_is_unknown_and_never_repeated(
    me, site, approved, retry_now, fault
):
    site.fault = fault
    execute(me, approved.id, TEST_SITE, timeout=FAST)
    assert approved.state == "submission_unknown"
    assert submissions(me)[0].status == "pending"
    site.fault = None
    import_test_job(me, site, number=102)
    assert run(me) == []  # Paused.
    resume(me)  # Even then, neither posting of this position is sent again.
    run(me)
    run(me)
    assert len(site.received) == 1


def test_browser_crash_at_the_moment_of_submitting_is_unknown(me, site, approved, retry_now):
    execute(me, approved.id, TEST_SITE, observe=at("submitting", close_browser))
    assert approved.state == "submission_unknown"
    assert run(me) == []
    # Nothing arrived this time, but CareerPilot cannot know that, so it must not retry.
    assert site.received == []


def test_interruption_after_submitting_is_unknown(me, site, approved, retry_now):
    def interrupt(_):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        execute(me, approved.id, TEST_SITE, observe=at("submitting", interrupt))
    assert approved.state == "submission_unknown"
    assert run(me) == []


# --- Limits of the browser and the planner ---


def test_browser_cannot_contact_other_sites(me, site, approved):
    outcomes = []

    def try_to_leave(page):
        address = f"http://localhost:{site.server_port}/jobs/101"  # Not an allowed host name.
        script = "u => fetch(u, {mode: 'no-cors'}).then(() => 'reached', () => 'blocked')"
        outcomes.append(page.evaluate(script, address))

    execute(me, approved.id, TEST_SITE, observe=at("opened", try_to_leave))
    assert outcomes == ["blocked"]


def plan(facts, **field):
    item = FormField(**({"name": "x", "label": "X", "kind": "text", "required": True} | field))
    return plan_answers(FormReport(fields=[item]), facts)


@pytest.mark.parametrize(
    ("field", "answer"),
    [
        ({"label": "E-mail address"}, None),
        ({"label": "Email address"}, "morgan.demo@example.com"),
        ({"label": "How many years of experience do you have with Python?"}, "9"),
        # Two skills: no single confirmed number answers this.
        ({"label": "How many years of experience do you have with Python and SQL?"}, None),
        ({"label": "Emergency contact name"}, None),
        (
            {
                "label": "Will you now or in the future require visa sponsorship?",
                "kind": "select",
                "options": ["No, never", "Yes"],
            },
            None,
        ),
    ],
)
def test_only_exact_confirmed_answers_are_used(me, field, answer):
    result = plan(me.facts("verified"), **field)
    assert [a.answer for a in result.answers] == ([answer] if answer else [])
    assert result.form.unanswered_questions == ([] if answer else [field["label"]])


def test_long_names_are_not_split_by_guessing(me):
    contact = next(f for f in me.facts() if f.kind == "contact")
    facts = [Fact(id=1, kind="contact", content={**contact.content, "name": "Ana Maria Lopez"})]
    assert plan(facts, label="First name").form.unanswered_questions == ["First name"]
    assert plan(facts, label="Full name").answers[0].answer == "Ana Maria Lopez"


def test_values_filled_in_by_the_site_need_an_answer(me):
    field = {"label": "Gender", "kind": "select", "options": ["A", "B"], "required": False}
    assert plan(me.facts("verified"), **field).form.unanswered_questions == []
    prefilled = plan(me.facts("verified"), **field, prefilled=True)
    assert prefilled.form.unanswered_questions == ["Gender"]
