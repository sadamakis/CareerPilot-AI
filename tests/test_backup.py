"""Backups: portable, verifiable, private to one person, and never a way to apply twice."""

import hashlib
import io
import json
import zipfile

import pytest
from conftest import start_validated
from sqlalchemy import select

from careerpilot.backup import (
    BackupError,
    check_backup,
    create_backup,
    restore_backup,
    save_backup,
)
from careerpilot.cli import main
from careerpilot.db import Document, PositionClaim, open_database
from careerpilot.history import find_duplicates, submissions
from careerpilot.packages import PackageAnswer, describe_document, latest_package, package_problems
from careerpilot.policy import FormReport
from careerpilot.safety import pause_reason
from careerpilot.schemas import ProfileFile, Skill
from careerpilot.services import evaluate_jobs
from careerpilot.settings import Settings
from careerpilot.workflow import move, prepare_package, request_authorization, shortlist
from careerpilot.workspace import CandidateWorkspace, list_candidates


@pytest.fixture
def full(ws, session, settings, make_job, authorize):
    """Alex has applied once and has another application ready. Riley has only a secret."""
    authorize()
    resume = ws.add_document("resume", "resume.docx", b"the resume of Alex")
    for number in ("1", "2"):
        ws.save_job(make_job(source_job_id=number, url=f"https://boards.greenhouse.io/acme/jobs/{number}",
                             title="Director, Data Analytics" if number == "1" else "Head of Data"))  # fmt: skip
    evaluate_jobs(ws)
    first, second = sorted(ws.jobs(), key=lambda j: j.source_job_id)
    sent = shortlist(ws, first.id)
    move(ws, sent.id, "handed_over", "candidate")
    move(ws, sent.id, "submitted", "candidate", "EX-1")
    ready = shortlist(ws, second.id)
    contact = next(f for f in ws.facts() if f.kind == "contact")
    prepare_package(
        ws, ready.id, documents=[describe_document(resume)], form=FormReport(), inspected=True,
        answers=[PackageAnswer(question="Email", answer="a@example.com", fact_ids=[contact.id])],
    )  # fmt: skip
    assert request_authorization(ws, ready.id).outcome == "authorized"
    riley = CandidateWorkspace.import_profile(
        session, ProfileFile(slug="riley-stone", name="Riley Stone", skills=[Skill(name="xylophone")]),
        settings,
    )  # fmt: skip
    riley.add_document("resume", "riley.docx", b"the resume of Riley")
    session.commit()
    return ws


@pytest.fixture
def elsewhere(tmp_path):
    """An empty CareerPilot on another computer: another folder, nothing in it."""
    folder = tmp_path / "another computer" / "data"
    return Settings("prod", folder, f"sqlite:///{(folder / 'careerpilot.db').as_posix()}")


@pytest.fixture
def opened():
    factories = []

    def open_there(settings, slug="alex-example"):
        factories.append(open_database(settings.database_url))
        session = factories[-1]()
        return CandidateWorkspace.open(session, slug, settings)

    yield open_there
    for factory in factories:
        factory.kw["bind"].dispose()


def repack(data, change):
    """The same archive after `change(files)`."""
    with zipfile.ZipFile(io.BytesIO(data)) as old:
        files = {n: old.read(n) for n in old.namelist()}
    change(files)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as new:
        for name, content in files.items():
            new.writestr(name, content)
    return buffer.getvalue()


def restate(archive, /, **changes):
    archive["manifest.json"] = json.dumps(json.loads(archive["manifest.json"]) | changes).encode()


def test_everything_comes_back_on_another_computer(full, settings, elsewhere, opened):
    data, manifest = create_backup(settings, fictional_data=True)
    assert manifest.candidates == {"alex-example": "Alex Example", "riley-stone": "Riley Stone"}
    restore_backup(elsewhere, data)
    there = opened(elsewhere)
    seen = lambda ws: [(f.kind, f.status, f.content) for f in ws.facts()]  # noqa: E731
    assert seen(there) == seen(full)
    assert there.profile == full.profile
    assert [(s.title, s.confirmation) for s in submissions(there)] == [
        (s.title, s.confirmation) for s in submissions(full)
    ]
    # Documents are found in the new place, so prepared applications are still valid.
    ready = next(j for j in there.jobs() if j.application.state == "authorized")
    assert package_problems(there, latest_package(there, ready.application.id), ready) == []
    document = there.session.scalar(there.query(Document))
    assert there.file_of(document).read_bytes() == b"the resume of Alex"
    assert elsewhere.data_dir in there.file_of(document).parents
    assert str(settings.data_dir) not in document.stored_path


def test_a_position_stays_applied_to(full, settings, elsewhere, opened, make_job):
    restore_backup(elsewhere, create_backup(settings, fictional_data=True)[0])
    there = opened(elsewhere)
    again, _ = there.save_job(make_job(source="link", source_job_id="x"))
    assert find_duplicates(there, again).same
    assert len(list(there.session.scalars(select(PositionClaim)))) == len(
        list(full.session.scalars(select(PositionClaim)))
    )


def test_nothing_is_sent_after_a_restore_until_the_history_is_checked(
    full, settings, elsewhere, opened
):
    restore_backup(elsewhere, create_backup(settings, fictional_data=True)[0])
    for slug in ("alex-example", "riley-stone"):
        assert "Restored from a backup" in pause_reason(opened(elsewhere, slug))
    there = opened(elsewhere)
    ready = next(j.application for j in there.jobs() if j.application.state == "authorized")
    from careerpilot.attempts import SubmissionBlocked

    with pytest.raises(SubmissionBlocked, match="Restored from a backup"):
        start_validated(there, ready.id)


def test_a_backup_of_one_person_holds_nothing_of_the_others(full, settings, elsewhere, opened):
    data, manifest = create_backup(settings, fictional_data=True, only="alex-example")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        everything = b"".join(archive.read(n) for n in archive.namelist())
    assert b"Alex Example" in everything
    for secret in (b"Riley", b"riley", b"xylophone"):
        assert secret not in everything
    restore_backup(elsewhere, data)
    assert [c.slug for c in list_candidates(opened(elsewhere).session)] == ["alex-example"]
    # Riley is still complete here.
    riley = opened(settings, "riley-stone")
    document = riley.session.scalar(riley.query(Document))
    assert riley.file_of(document).read_bytes() == b"the resume of Riley"
    assert len(riley.facts()) == 2


def test_only_fictional_data_can_be_backed_up(full, settings):
    with pytest.raises(BackupError, match="not encrypted"):
        create_backup(settings, fictional_data=False)
    with pytest.raises(BackupError, match="No candidate"):
        create_backup(settings, fictional_data=True, only="nobody")


@pytest.mark.parametrize(
    "damage, message",
    [
        (lambda f: f.update({"careerpilot.db": f["careerpilot.db"][:-10] + b"x" * 10}), "damaged"),
        (lambda f: f.pop(next(n for n in f if n.startswith("documents"))), "incomplete"),
        (lambda f: f.update({"documents/1/extra.docx": b"x"}), "something was added"),
        (lambda f: f.pop("manifest.json"), "not a CareerPilot backup"),
        (lambda f: restate(f, format=99), "newer CareerPilot"),
        (lambda f: restate(f, revision="9999"), "newer CareerPilot"),
        (lambda f: restate(f, candidates={"someone": "Else"}), "what it claims"),
        (lambda f: restate(f, counts={}), "what it claims"),
        (lambda f: f.update({"manifest.json": b"{"}), "damaged"),
        (lambda f: _smuggle(f, "documents/../../evil.txt"), "unexpected place"),
        (
            lambda f: _smuggle(f, "documents/1/..\\..\\evil.txt"),
            "unexpected place|something was added",
        ),
        (lambda f: _smuggle(f, "startup/evil.cmd"), "unexpected place"),
        (lambda f: _smuggle(f, "careerpilot.db", b"not a database"), "database in the backup"),
    ],
)
def test_a_damaged_or_changed_backup_is_refused(full, settings, elsewhere, damage, message):
    data = repack(create_backup(settings, fictional_data=True)[0], damage)
    for attempt in (check_backup, restore_backup):
        with pytest.raises(BackupError, match=message):
            attempt(elsewhere, data)
    assert not (elsewhere.data_dir / "careerpilot.db").exists()
    assert not list(elsewhere.data_dir.rglob("*.txt"))


def _smuggle(files, name, content=b"evil"):
    """Add a file and declare it, as somebody would who wants to misuse a backup."""
    files[name] = content
    listed = json.loads(files["manifest.json"])["files"]
    restate(files, files=listed | {name: hashlib.sha256(content).hexdigest()})


@pytest.mark.parametrize("data", [b"", b"text", b"PK\x03\x04broken"])
def test_other_files_are_refused(settings, data):
    with pytest.raises(BackupError):
        check_backup(settings, data)


def test_existing_people_are_never_overwritten_silently(full, settings, opened):
    data, _ = create_backup(settings, fictional_data=True, only="riley-stone")
    full.confirm_fact(Skill(name="entered after the backup"))
    full.session.commit()
    with pytest.raises(BackupError, match="never overwritten"):
        restore_backup(settings, data)
    assert "entered after" in str([f.content for f in full.facts()])
    full.session.close()
    # With explicit permission, the present data is moved aside, complete.
    _, saved = restore_backup(settings, data, replace=True)
    assert [c.slug for c in list_candidates(opened(settings, "riley-stone").session)] == [
        "riley-stone"
    ]
    aside = Settings("prod", saved, f"sqlite:///{(saved / 'careerpilot.db').as_posix()}")
    alex = opened(aside)
    assert "entered after" in str([f.content for f in alex.facts()])
    document = alex.session.scalar(alex.query(Document))
    assert alex.file_of(document).read_bytes() == b"the resume of Alex"


def test_a_missing_document_is_noticed_when_the_backup_is_made(full, settings):
    full.file_of(full.session.scalar(full.query(Document))).unlink()
    with pytest.raises(BackupError, match="resume.docx"):
        create_backup(settings, fictional_data=True)


def test_making_a_backup_changes_nothing_and_never_replaces_one(full, settings):
    before = {p: p.read_bytes() for p in settings.documents_dir.rglob("*") if p.is_file()}
    data, manifest = create_backup(settings, fictional_data=True)
    path = save_backup(settings, data, manifest)
    with pytest.raises(FileExistsError):
        save_backup(settings, data, manifest)
    assert {p: p.read_bytes() for p in settings.documents_dir.rglob("*") if p.is_file()} == before
    assert [p.name for p in settings.data_dir.glob("backup-*")] == []  # No temporary copies left.
    assert path.name.startswith("CareerPilot-backup-everyone-")


def test_the_commands(full, settings, tmp_path, monkeypatch, capsys):
    def computer(name):
        folder = tmp_path / name / "prod"
        return Settings("prod", folder, f"sqlite:///{(folder / 'careerpilot.db').as_posix()}")

    here, there = computer("here"), computer("there")
    restore_backup(here, create_backup(settings, fictional_data=True)[0])
    monkeypatch.setenv("CAREERPILOT_ENV", "prod")
    monkeypatch.delenv("CAREERPILOT_DATABASE_URL", raising=False)

    def run(*args, on=here):
        monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(on.data_dir.parent))
        return main(list(args)), capsys.readouterr()

    code, output = run("backup")
    assert code == 2 and "not encrypted" in output.err
    assert run("backup", "alex-example", "--fictional-data")[0] == 0
    [path] = (here.data_dir / "backups").glob("*.zip")
    assert run("check-backup", str(path), on=there)[0] == 0
    assert run("restore", str(path), on=there)[0] == 0
    code, output = run("restore", str(path), on=there)
    assert code == 2 and "never overwritten" in output.err
    code, output = run("restore", str(path), "--replace", on=there)
    assert code == 0 and "previous data is in" in output.out
