"""Entering one job in one form, and what the candidate sees at once."""

import pytest
from streamlit.testing.v1 import AppTest
from test_dashboard import APP, open_page

from careerpilot.history import find_duplicates, record_external
from careerpilot.services import add_job

DETAILS = {
    "url": "https://careers.example.com/jobs/7?utm_source=mail",
    "title": "Director, Data Analytics",
    "company": "Acme Lending",
    "location": "Remote, United States",
    "description": "Lead a team of analysts.\nRequirements\n- 5+ years of experience in analytics",
}


def test_a_job_is_scored_and_stored_once(ws):
    job, new = add_job(ws, **DETAILS)
    assert new and job.evaluation.score > 0 and job.description_complete
    assert job.url == "https://careers.example.com/jobs/7"  # Without tracking.
    again, new = add_job(ws, **DETAILS | {"description": "Something else entirely."})
    assert (again.id, new, again.description) == (job.id, False, "Something else entirely.")


def test_a_job_without_a_link(ws):
    first, _ = add_job(ws, **DETAILS | {"url": ""})
    same, new = add_job(ws, **DETAILS | {"url": " ", "title": "director, data analytics"})
    other, _ = add_job(ws, **DETAILS | {"url": "", "location": "Tampa, FL"})
    assert same.id == first.id != other.id and not new


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"title": " "}, "job title"),
        ({"company": ""}, "employer"),
        ({"description": "\n"}, "description"),
        ({"url": "careers.example.com/7"}, "must start with https"),
    ],
)
def test_what_is_missing_is_named(ws, changes, message):
    with pytest.raises(ValueError, match=message):
        add_job(ws, **DETAILS | changes)
    assert ws.jobs() == []


@pytest.fixture
def page(ws, settings, monkeypatch):
    monkeypatch.setenv("CAREERPILOT_ENV", "dev")
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(settings.data_dir.parent))
    monkeypatch.setenv("CAREERPILOT_DATABASE_URL", settings.database_url)
    app = AppTest.from_file(str(APP), default_timeout=30).run()
    return open_page(app, "Add a job")


def fill(app, **changes):
    labels = {
        "url": "Link to the job", "title": "Job title", "company": "Employer",
        "location": "Place, as the posting says it", "description": "The whole job description",
    }  # fmt: skip
    for key, value in (DETAILS | changes).items():
        fields = [*app.main.text_input, *app.main.text_area]
        next(f for f in fields if f.label == labels[key]).set_value(value)
    next(b for b in app.main.button if b.label == "Save and show the score").click().run()
    assert not app.exception
    return app


def test_the_score_and_a_duplicate_are_shown_at_once(page, ws):
    record_external(ws, employer="Acme Lending", title="Director, Data Analytics")
    ws.session.commit()
    fill(page)
    assert "Score" in [m.label for m in page.main.metric]
    assert any("Possible duplicate" in w.value for w in page.main.warning)
    assert "Shortlist" in [b.label for b in page.main.button]
    # Ready for the next job.
    assert next(t for t in page.main.text_input if t.label == "Job title").value == ""
    [job] = ws.jobs()
    assert find_duplicates(ws, job).possible


def test_a_mistake_does_not_lose_what_was_typed(page, ws):
    fill(page, title="")
    assert any("job title" in e.value for e in page.main.error)
    box = next(t for t in page.main.text_area if t.label == "The whole job description")
    assert box.value == DETAILS["description"]
    ws.session.expire_all()
    assert ws.jobs() == []
