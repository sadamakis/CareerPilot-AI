"""Routes: permission for one way of applying never covers another."""

import pytest
from pdfs import approve_letter

import careerpilot.sites as sites
from careerpilot.history import submissions
from careerpilot.kit import prepare_kit
from careerpilot.policy import FormReport, decide
from careerpilot.routes import (
    authorized_routes,
    confirm_invitation,
    confirmed_invitation,
    draft_email,
    find_invitations,
)
from careerpilot.schemas import EvaluationResult

ALLOWED = {"status": "authorized", "basis": "Test"}
INVITATION = "To apply, email your resume to jobs@acme.example."


@pytest.fixture
def registry(monkeypatch):
    def use(platform, employers=None):
        rules = {
            "platforms": {"testsite": sites.SiteRule(**platform)},
            "employers": {k: sites.SiteRule(**v) for k, v in (employers or {}).items()},
        }
        monkeypatch.setattr(sites, "_registry", lambda: rules)

    return use


@pytest.fixture
def invited(ws, application):
    application.job.description += f"\n{INVITATION}"
    ws.session.flush()
    return application


# --- Finding invitations ---


@pytest.mark.parametrize(
    ("text", "address"),
    [
        (INVITATION, "jobs@acme.example"),
        ("Send your CV and a short note to careers@acme.co.uk", "careers@acme.co.uk"),
        ("Interested? Apply: talent@acme.example", "talent@acme.example"),
        # Seen in real postings: addresses for other purposes.
        (
            "If you need an accommodation to submit an application, please contact us at: "
            "reasonableaccommodations@acme.example.",
            None,
        ),
        ("Please do not email your resume to jobs@acme.example.", None),
        ("Report fraud about an application to safety@acme.example, or send an email.", None),
        ("Agencies: send your CVs of candidates to vendors@acme.example", None),
        ("We never ask you to submit payment; email security@acme.example", None),
        ("Questions about your application? Email us at hr@acme.example", None),
        ("Our team can be reached at hello@acme.example", None),
        (None, None),
    ],
)
def test_finding_invitations(text, address):
    assert [i.address for i in find_invitations(text)] == ([address] if address else [])


def test_an_invitation_counts_only_after_the_candidate_confirms_it(ws, invited, registry):
    registry({})
    job = invited.job
    assert authorized_routes(ws, job, invited) == []
    confirm_invitation(ws, invited.id, INVITATION)
    assert authorized_routes(ws, job, invited) == ["email"]
    confirm_invitation(ws, invited.id, INVITATION, confirmed=False)
    assert authorized_routes(ws, job, invited) == []


def test_only_sentences_from_the_posting_can_be_confirmed(ws, invited):
    with pytest.raises(ValueError, match="does not contain"):
        confirm_invitation(ws, invited.id, "Email your resume to me@elsewhere.example.")


def test_an_invitation_ends_when_the_posting_changes(ws, invited):
    confirm_invitation(ws, invited.id, INVITATION)
    assert confirmed_invitation(ws, invited.job, invited)
    invited.job.description = invited.job.description.replace("jobs@acme", "new@acme")
    assert confirmed_invitation(ws, invited.job, invited) is None


# --- Permission per route ---


@pytest.mark.parametrize(
    ("platform", "expected"),
    [
        ({"complete": ALLOWED, "submit": ALLOWED}, ["web_form"]),
        ({"submit": ALLOWED}, []),  # Sending without filling in is no use.
        ({"api": ALLOWED}, ["api"]),
        ({"api": {"status": "conditional"}}, []),
        ({"complete": {"status": "manual_only"}, "submit": ALLOWED, "api": ALLOWED}, ["api"]),
        ({}, []),
    ],
)
def test_routes_are_permitted_separately(ws, application, registry, platform, expected):
    registry(platform)
    assert authorized_routes(ws, application.job, application) == expected


def test_an_employer_can_close_one_route(ws, application, registry):
    everything = {"complete": ALLOWED, "submit": ALLOWED, "api": ALLOWED}
    registry(everything, {"acmelending": {"api": {"status": "manual_only"}}})
    assert authorized_routes(ws, application.job, application) == ["web_form"]


@pytest.mark.parametrize("route", ["web_form", "api", "email"])
def test_permission_for_one_route_does_not_authorize_another(
    ws, application, authorize, registry, route
):
    permitted = {
        "web_form": {"complete": ALLOWED, "submit": ALLOWED},
        "api": {"api": ALLOWED},
        "email": {},
    }[route]
    registry(permitted)

    def outcome(used):
        return decide(
            ws.profile.authorization,
            EvaluationResult.model_validate(application.job.evaluation.result),
            platform="testsite", employer="acmelending", package_problems=[], form=FormReport(),
            form_inspected=True, submitted_today=0, duplicates=[], employer_limits=[],
            today=sites.date.today(), route=used, invited=route == "email",
        )  # fmt: skip

    for used in ("web_form", "api", "email"):
        denied = "permission" in {p.category for p in outcome(used).problems}
        assert denied == (used != route), used
        # Only the web form can be carried out without the candidate.
        assert (outcome(used).outcome == "authorized") == (used == route == "web_form")


# --- Email ---


def test_the_email_is_only_a_draft(ws, invited):
    with pytest.raises(ValueError, match="Confirm first"):
        draft_email(ws, invited.id)
    confirm_invitation(ws, invited.id, INVITATION)
    with pytest.raises(ValueError, match="Prepare the kit"):
        draft_email(ws, invited.id)
    ws.add_document("resume", "alex.docx", b"the resume")
    prepare_kit(ws, invited.id)
    draft = draft_email(ws, invited.id)
    assert draft.to == "jobs@acme.example"
    assert "Director, Data Analytics" in draft.subject and "Alex Example" in draft.body
    assert "skills" not in draft.body  # Claims only come from a letter the candidate approved.
    letter = approve_letter(ws, invited.job)
    assert draft_email(ws, invited.id).body == letter.details["text"]
    assert draft.attachments and not any(a.endswith(".zip") for a in draft.attachments)
    assert (invited.state, submissions(ws)) == ("shortlisted", [])
