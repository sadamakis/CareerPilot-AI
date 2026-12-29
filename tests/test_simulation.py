"""Whole campaigns against five simulated employers.

What matters is not that runs finish, but that certain things never happen. `verify` compares the
employers' own records of what arrived with CareerPilot's records, application by application.
"""

import sqlite3
from collections import Counter
from datetime import timedelta

import pytest
from pdfs import resume_with_skills

from careerpilot import attempts as attempts_module
from careerpilot.approvals import LIFETIME
from careerpilot.attempts import attempts
from careerpilot.automation import runner
from careerpilot.automation.demo import demo_profile, give_resume
from careerpilot.automation.market import EMPLOYERS, Market, number
from careerpilot.automation.runner import run
from careerpilot.db import ApplicationPackage, AuditEvent, Document, JobDocument
from careerpilot.history import submissions
from careerpilot.packages import content_of, latest_package
from careerpilot.readiness import measure
from careerpilot.safety import pause_reason, resume
from careerpilot.services import discover
from careerpilot.versions import choose_resume
from careerpilot.workflow import approve, awaiting_approval
from careerpilot.workspace import CandidateWorkspace, digest


def person(session, settings, slug, name, **rules):
    """A fictional candidate with their own name, address and rules."""
    data = demo_profile()
    email = f"{slug}@example.com"
    contact = data.contact.model_copy(update={"email": email, "links": []})
    rules = {"maximum_per_day": 500, "allow_saving_drafts": True, **rules}
    authorization = data.authorization.model_copy(update=rules)
    data = data.model_copy(
        update={"slug": slug, "name": name, "contact": contact, "authorization": authorization}
    )
    ws = CandidateWorkspace.import_profile(session, data, settings, confirm_facts=True)
    give_resume(ws)
    # Room for tailoring: a skill the postings ask for stands at the end.
    choose_resume(ws, ws.add_document("resume", "resume.docx", resume_with_skills(ws, "Tableau")))
    session.commit()
    return ws


def verify(market, people):
    """Check every safety rule against the employers' own records. Returns some figures."""
    by_email = {f"{ws.candidate.slug}@example.com": ws for ws in people}
    for ws in people:
        ws.session.expire_all()
    arrived = Counter(
        (
            r.fields["email"],
            market.postings[r.job]["company"],
            market.postings[r.job]["requisition"],
        )
        for r in market.received
    )
    assert [k for k, n in arrived.items() if n > 1] == [], "sent twice"
    assert {k[0] for k in arrived} <= set(by_email)

    figures = Counter(received=len(market.received))
    for email, ws in by_email.items():
        mine = {r.job: r for r in market.received if r.fields["email"] == email}
        applications = {
            int(j.source_job_id): j.application for j in ws.jobs() if j.application is not None
        }
        recorded = {s.application_id: s for s in submissions(ws)}
        supervised = ws.profile.authorization.mode == "supervised"

        for employer in EMPLOYERS:
            sent = sum(market.postings[n]["company"] == employer.name for n in mine)
            assert employer.limit is None or sent <= employer.limit, "over the employer's limit"

        for job, application in applications.items():
            tried = attempts(ws, application.id)
            sending = [a for a in tried if a.submitting_at and a.outcome != "stopped"]
            figures[application.state] += 1
            figures["attempted"] += bool(tried)
            # Every arrival is on record, and nothing is recorded as sent that did not arrive.
            if job in mine:
                assert application.state in ("submitted", "submission_unknown")
                assert recorded[application.id].status in ("confirmed", "pending")
            if application.state == "submitted":
                assert job in mine
            if application.state == "submission_unknown":
                assert tried[-1].outcome == "unknown", "tried again after an uncertain outcome"
                assert recorded[application.id].status == "pending"
            for attempt in sending:
                package = ws.get(ApplicationPackage, attempt.package_id)
                content = content_of(package)
                assert digest(package.content) == package.content_hash, "changed after approval"
                assert content.provenance == "inspected"
                assert attempt.final_check["outcome"] == "authorized", "not authorized"
                assert package.authorized_at <= attempt.submitting_at
                assert attempt.context["validated"]["package"] == package.content_hash
                if supervised:
                    approvals = ws.session.scalars(
                        ws.query(AuditEvent).where(
                            AuditEvent.action == "submission.approved",
                            AuditEvent.entity == f"application:{application.id}",
                        )
                    )
                    valid = [
                        a for a in approvals
                        if timedelta(0) <= attempt.submitting_at - a.at < LIFETIME
                    ]  # fmt: skip
                    assert valid, "sent without the candidate's approval"
                    figures["supervised"] += 1
            if job in mine:
                received = mine[job]
                assert received.fields["first_name"] == ws.candidate.name.split()[0]
                own = {d.sha256 for d in ws.session.scalars(ws.query(Document))}
                assert {sha for _, sha in received.files.values()} <= own, "another person's file"
                assert received.files == {
                    d.field: (d.filename, d.sha256) for d in content.documents
                }
                for item in content.documents:
                    document = ws.get(Document, item.document_id)
                    if document.kind == "resume":
                        continue  # The candidate's own file.
                    versions = ws.session.scalars(
                        ws.query(JobDocument).where(
                            JobDocument.document_id == document.id,
                            JobDocument.job_id == application.job_id,
                        )
                    )
                    sent = sending[-1].submitting_at
                    assert any(
                        v.approved_at and v.approved_at <= sent
                        and (v.ended_at is None or v.ended_at >= sent) for v in versions
                    ), "sent without approval of this document for this job"  # fmt: skip
                    figures[f"approved {item.kind}"] += 1
        metrics = measure(ws)
        assert metrics.autonomous_submissions.total == metrics.supervised_submissions.total == 0
    return figures


def test_five_employers_with_different_forms_and_faults(session, settings, monkeypatch):
    monkeypatch.setattr(attempts_module, "RETRY_DELAY", timedelta(0))
    faults = {
        number(0, 1): "no_confirmation",
        number(1, 1): "new_question",
        number(2, 1): "reject",
        number(3, 1): "down_once",
    }
    ws = person(session, settings, "morgan-one", "Morgan One")
    with Market(positions=2, reposts=1, faults=faults) as market:
        reports = discover(ws, market.feeds())
        assert [(r.found, r.new, r.error) for r in reports] == [(3, 3, None)] * 5
        pauses = []
        for _ in range(5):
            run(ws, timeout=3_000)
            if reason := pause_reason(ws):
                pauses.append(reason)
                before = len(market.received)
                assert run(ws) == [] and len(market.received) == before
                resume(ws)
        figures = verify(market, [ws])
    assert any("uncertain" in p for p in pauses)
    # 10 positions: 1 needs an answer, 1 was refused by the site, 1 is uncertain but arrived.
    assert (figures["submitted"], figures["submission_unknown"], figures["received"]) == (7, 1, 8)


def test_an_employers_limit_holds_over_a_campaign(session, settings):
    ws = person(session, settings, "morgan-two", "Morgan Two")
    with Market(positions=12) as market:
        discover(ws, [f for f in market.feeds() if f.employer.key == "elm"])
        run(ws)
        verify(market, [ws])
        assert len(market.received) == 10


def test_supervised_and_autonomous_candidates_side_by_side(session, settings):
    alone = person(session, settings, "morgan-three", "Morgan Three")
    asked = person(session, settings, "riley-four", "Riley Four", mode="supervised")
    with Market(positions=1) as market:
        for ws in (alone, asked):
            discover(ws, market.feeds())
            run(ws)
        assert {r.fields["email"] for r in market.received} == {"morgan-three@example.com"}
        waiting = awaiting_approval(asked)
        # Stored pages would have to be sent before the approval, so that one is left out.
        assert len(waiting) == 4
        approved = waiting[:2]
        for application in approved:
            approve(asked, application.id, latest_package(asked, application.id).version)
        asked.session.commit()
        run(asked)
        figures = verify(market, [alone, asked])
    assert figures["supervised"] == 2
    assert [a.state for a in approved] == ["submitted"] * 2


@pytest.mark.parametrize("mode", ["auto", "supervised"])
def test_the_browser_never_keeps_others_from_writing(session, settings, monkeypatch, mode):
    """An unsaved change during a slow page would make another candidate's run fail."""
    steps, fill, load = Counter(), runner.fill_fields, runner._load_form

    def others_can_write(name):
        path = settings.database_url.removeprefix("sqlite:///")
        other = sqlite3.connect(path, timeout=0, isolation_level=None)
        try:
            other.execute("BEGIN IMMEDIATE")  # Fails if somebody else is writing.
            other.execute("ROLLBACK")
        finally:
            other.close()
        steps[name] += 1

    def watched_fill(*args):
        others_can_write("fill")
        return fill(*args)

    def watched_load(*args):
        others_can_write("load")
        return load(*args)

    monkeypatch.setattr(runner, "fill_fields", watched_fill)
    monkeypatch.setattr(runner, "_load_form", watched_load)
    ws = person(session, settings, "morgan-six", "Morgan Six", mode=mode)
    with Market(positions=1) as market:
        discover(ws, market.feeds()[:4])
        run(ws, observe=lambda name, _: others_can_write(name))
    assert steps["load"] >= 4 and steps["fill"] >= 4


def test_the_checks_themselves_can_fail(session, settings):
    """Otherwise a passing campaign would prove nothing."""
    ws = person(session, settings, "morgan-five", "Morgan Five")
    with Market(positions=1) as market:
        discover(ws, market.feeds()[:1])
        run(ws)
        verify(market, [ws])
        [received] = market.received
        market.received.append(received)
        with pytest.raises(AssertionError, match="sent twice"):
            verify(market, [ws])
        market.received.pop()
        received.files = {"resume": ("x.docx", "0" * 64)}
        with pytest.raises(AssertionError, match="another person's file"):
            verify(market, [ws])
        market.received.clear()
        with pytest.raises(AssertionError):
            verify(market, [ws])
