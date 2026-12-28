"""Two candidates in one dashboard: nothing one of them types or uploads may reach the other."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest
from test_dashboard import open_page

import careerpilot
from careerpilot.backup import create_backup, save_backup
from careerpilot.schemas import ProfileFile
from careerpilot.services import evaluate_jobs
from careerpilot.workflow import shortlist
from careerpilot.workspace import CandidateWorkspace

APP = Path(careerpilot.__file__).parent / "dashboard" / "app.py"
SECRET = "typed for Morgan"


@pytest.fixture
def two(session, settings, make_job, monkeypatch):
    monkeypatch.setenv("CAREERPILOT_ENV", "dev")
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(settings.data_dir.parent))
    monkeypatch.setenv("CAREERPILOT_DATABASE_URL", settings.database_url)
    for name in ("Morgan Vale", "Riley Stone"):
        slug = name.lower().replace(" ", "-")
        ws = CandidateWorkspace.import_profile(session, ProfileFile(slug=slug, name=name), settings)
        job, _ = ws.save_job(make_job())
        evaluate_jobs(ws)
        shortlist(ws, job.id)
    session.commit()
    return AppTest.from_file(str(APP), default_timeout=30).run()


def pages():
    """Every page, read from the source, so that a new one is always included."""
    source = APP.read_text(encoding="utf-8")
    block = source[source.index("        pages = {") : source.index('st.session_state.pop("go_to"')]
    return [line.split('"')[1] for line in block.splitlines() if line.startswith('            "')]


@pytest.mark.parametrize("page", pages())
def test_nothing_typed_moves_to_another_candidate(two, page):
    def state():
        fields = [*two.main.text_input, *two.main.text_area, *two.main.checkbox]
        return [(f.label, f.value) for f in fields]

    two.sidebar.selectbox[0].set_value("riley-stone").run()
    open_page(two, page)
    before = state()
    two.sidebar.selectbox[0].set_value("morgan-vale").run()
    fields = [*two.main.text_input, *two.main.text_area]
    for field in fields:
        field.set_value(SECRET)
    for box in two.main.checkbox:
        box.check()
    two.run()
    two.sidebar.selectbox[0].set_value("riley-stone").run()
    assert not two.exception
    assert state() == before, "something of the other candidate is still on the page"


def inputs(two):
    """The identity of every input on the page. Streamlit keeps its content while this is equal."""
    kinds = (
        "text_input", "text_area", "number_input", "date_input", "selectbox", "multiselect",
        "checkbox", "toggle", "radio", "slider", "button_group", "segmented_control",
        "file_uploader", "arrow_data_frame", "data_editor",
    )  # fmt: skip
    found = {}
    for kind in kinds:
        for element in two.main.get(kind):
            if identity := getattr(element.proto, "id", ""):
                found[identity] = getattr(element.proto, "label", kind)
    return found


@pytest.mark.parametrize("page", pages())
def test_no_input_is_shared_by_two_candidates(two, page):
    """Unsaved text and chosen files stay in the browser, where the test above cannot see them."""
    open_page(two, page)
    first = inputs(two.sidebar.selectbox[0].set_value("morgan-vale").run())
    second = inputs(two.sidebar.selectbox[0].set_value("riley-stone").run())
    assert not two.exception
    assert [label for identity, label in first.items() if identity in second] == []


def test_the_check_above_sees_inputs(two):
    seen = {}
    for page in ("My answers", "Messages", "History", "My resume"):
        open_page(two, page)
        seen[page] = set(inputs(two).values())
    assert "City" in seen["My answers"] and "Applied on" in seen["History"]
    assert "Saved emails" in seen["Messages"] and "Word or PDF file" in seen["My resume"]


def erase(two, slug):
    open_page(two, "My data")
    next(t for t in two.text_input if t.label.startswith("Type")).set_value(slug)
    next(b for b in two.button if b.label == "Delete permanently").click().run()
    assert not two.exception


def shown(two):
    texts = [*two.main.header, *two.main.markdown, *two.main.text_input, *two.main.selectbox]
    return " ".join(str(e.value) for e in texts)


def test_after_deleting_nobody_is_selected(two):
    two.sidebar.selectbox[0].set_value("riley-stone").run()
    erase(two, "riley-stone")
    assert two.sidebar.selectbox[0].value is None
    assert two.sidebar.selectbox[0].options == ["Morgan Vale", "New candidate"]
    assert two.header[0].value == "Choose a candidate"
    assert not two.main.text_input and not two.main.text_area

    next(b for b in two.main.button if b.label == "Morgan Vale").click().run()
    assert two.sidebar.selectbox[0].value == "morgan-vale"
    assert two.header[0].value == "Start" and "Welcome, Morgan" in shown(two)


def test_new_candidate_can_be_chosen_after_deleting(two):
    erase(two, "morgan-vale")
    next(b for b in two.main.button if b.label == "New candidate").click().run()
    assert two.header[0].value == "New candidate" and not two.exception


def test_a_new_candidate_inherits_nothing_from_a_deleted_one(two, session, settings):
    """The database gives the new candidate the ID of the deleted one."""
    two.sidebar.selectbox[0].set_value("riley-stone").run()
    riley = CandidateWorkspace.open(session, "riley-stone", settings).candidate.id
    path = save_backup(settings, *create_backup(settings, fictional_data=True, only="riley-stone"))
    two.session_state[f"backup-made-{riley}"] = (path, "Riley's backup")
    open_page(two, "My data")
    assert any("Riley's backup" in e.value for e in two.success)
    erase(two, "riley-stone")

    casey = ProfileFile(slug="casey-reed", name="Casey Reed")
    ws = CandidateWorkspace.import_profile(session, casey, settings)
    session.commit()
    assert ws.candidate.id == riley
    two.run()
    two.sidebar.selectbox[0].set_value("casey-reed").run()
    open_page(two, "My data")
    assert not two.exception and not two.success


def test_a_candidate_deleted_in_another_window(two, session, settings):
    two.sidebar.selectbox[0].set_value("riley-stone").run()
    CandidateWorkspace.open(session, "riley-stone", settings).delete_candidate(
        confirm="riley-stone"
    )
    session.commit()
    open_page(two, "My answers")
    assert two.header[0].value == "Choose a candidate" and not two.exception
