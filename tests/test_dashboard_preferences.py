"""The dashboard form for what a candidate is looking for."""

import pytest
from streamlit.testing.v1 import AppTest
from test_dashboard import APP, open_page

from careerpilot.approvals import approval_problem
from careerpilot.matching.preferred import preferred
from careerpilot.packages import latest_package
from careerpilot.policy import FormReport
from careerpilot.schemas import Preferences
from careerpilot.services import evaluate_jobs
from careerpilot.workflow import approve, prepare_package, request_authorization, shortlist


@pytest.fixture
def form(ws, settings, make_job, monkeypatch):
    monkeypatch.setenv("CAREERPILOT_ENV", "dev")
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(settings.data_dir.parent))
    monkeypatch.setenv("CAREERPILOT_DATABASE_URL", settings.database_url)
    ws.save_job(make_job())
    evaluate_jobs(ws)
    ws.session.commit()
    app = AppTest.from_file(str(APP), default_timeout=30).run()
    return open_page(app, "My job search")


def field(app, kind, label):
    return next(f for f in app.main.get(kind) if f.label == label)


def save(app, ws):
    next(b for b in app.main.button if b.label == "Save my job search").click().run()
    assert not app.exception
    ws.session.expire_all()
    return ws.profile


def test_saving_without_changes_changes_nothing(form, ws):
    data = ws.profile.model_dump(mode="json")
    data["scoring"] = {"weights": {"compensation": 15}, "recommendation": {"strong": 85}}
    data["authorization"] |= {"allow_unknown_compensation": True, "minimum_confidence": 0.65}
    data["discovery"]["greenhouse_boards"] = ["example"]
    ws.candidate.profile = data
    ws.session.commit()
    form.run()
    after = save(form, ws).model_dump(mode="json")
    # Only the spellings of places are completed.
    assert set(data["preferences"].pop("remote_regions")) < set(
        after["preferences"].pop("remote_regions")
    )
    assert after == data


def test_everything_can_be_set_without_text_editing(form, ws):
    for label, value in {
        "Job titles you want": "Analytics Manager\nData Manager, Claims\n",
        "Reject jobs with these words in the title": "intern",
        "Places for hybrid or on-site work": "Tampa\nflorida",
        "Countries where you may work remotely": "USA",
        "Employers you prefer": "Sunrise Example Health",
        "Employers you do not want": "Unwanted Example Corp",
        "Industries you would like to work in": "health care",
    }.items():
        field(form, "text_area", label).set_value(value)
    field(form, "selectbox", "Lowest level").set_value("lead")
    field(form, "selectbox", "Highest level").set_value("senior_manager")
    field(form, "multiselect", "How you want to work").set_value(["hybrid"])
    field(form, "multiselect", "Kind of job").set_value(["permanent"])
    field(form, "checkbox", "Only jobs where I lead people").uncheck()
    field(form, "number_input", "Lowest pay you accept").set_value(95_000)
    field(form, "number_input", "Good, from score").set_value(70)
    field(form, "number_input", "At most per day").set_value(3)
    profile = save(form, ws)
    wishes = profile.preferences
    assert wishes.target_titles == ["Analytics Manager", "Data Manager, Claims"]
    assert wishes.excluded_title_keywords == ["intern"]
    assert wishes.locations == ["Tampa", "Florida", "FL"]
    assert set(wishes.remote_regions) >= {"United States", "US", "USA"}
    assert (wishes.minimum_level, wishes.maximum_level) == ("lead", "senior_manager")
    assert (wishes.arrangements, wishes.employment_types) == (["hybrid"], ["permanent"])
    assert (wishes.requires_people_leadership, wishes.compensation.minimum) == (False, 95_000)
    assert wishes.preferred_companies == ["Sunrise Example Health"]
    assert wishes.excluded_companies == ["Unwanted Example Corp"]
    assert wishes.preferred_industries == ["health care"]
    assert profile.scoring == {"recommendation": {"good": 70}}
    assert profile.authorization.maximum_per_day == 3
    # Wanting to work somewhere is not experience.
    assert not any(f.content.get("name") == "health care" for f in ws.facts())


@pytest.mark.parametrize(
    "kind, label, value, message",
    [
        ("selectbox", "Lowest level", "c_level", "above the highest"),
        ("number_input", "Possible, from score", 90, "must go down"),
        ("text_area", "Employers you prefer", "Example Corp", "Both preferred and unwanted"),
        ("radio", "Who applies?", "auto", "Tick the authorization"),
    ],
)
def test_contradictions_are_explained_and_not_saved(form, ws, kind, label, value, message):
    field(form, "text_area", "Employers you do not want").set_value("example corp")
    before = ws.profile
    field(form, kind, label).set_value(value)
    assert save(form, ws) == before
    assert any(message in e.value for e in form.error)


def test_a_new_limit_ends_an_approval(form, ws, authorize):
    authorize(mode="supervised")
    job = ws.jobs()[0]
    application = shortlist(ws, job.id)
    prepare_package(ws, application.id, documents=[], answers=[], form=FormReport(), inspected=True)
    request_authorization(ws, application.id)
    approve(ws, application.id, 1)
    ws.session.commit()

    def problem():
        return approval_problem(ws, application, job, latest_package(ws, application.id))

    form.run()
    field(form, "text_area", "Employers you prefer").set_value("Somebody")
    save(form, ws)
    assert problem() is None  # A wish is not part of what was approved.
    field(form, "number_input", "At most per day").set_value(1)
    save(form, ws)
    assert "Something changed" in problem()


def test_wishes_are_pointed_out_but_not_scored(ws, make_job):
    ws.save_job(make_job())
    evaluate_jobs(ws)
    [job] = ws.jobs()
    before = job.evaluation.result
    profile = ws.profile.model_dump(mode="json")
    profile["preferences"] |= {
        "preferred_companies": ["acme lending"],
        "preferred_industries": ["mortgage"],
    }
    ws.candidate.profile = profile
    evaluate_jobs(ws)
    assert job.evaluation.result == before
    assert preferred(job.company, job.description, ws.profile.preferences) == [
        "employer: acme lending", "industry: mortgage",
    ]  # fmt: skip
    assert preferred("Other", None, Preferences(preferred_companies=["Acme"])) == []
