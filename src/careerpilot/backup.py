"""Portable, verifiable backups, and restoring them without losing anything.

A backup is a .zip file with a consistent copy of the database, the documents and a list of
fingerprints. It can hold everybody or one person, and works on another computer or user name.

It is NOT encrypted, so it may only hold fictional data; see `create_backup`. Restoring never
overwrites silently. A backup does not know what was sent after it was made, so automation is paused
afterwards until the candidate has checked the history.
"""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import sqlite3
import tempfile
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path, PurePosixPath

from pydantic import ValidationError
from sqlalchemy import func, make_url, select

from careerpilot.db import (
    Application,
    ApplicationAttempt,
    Document,
    Fact,
    Job,
    Submission,
    known_revisions,
    open_database,
)
from careerpilot.safety import pause
from careerpilot.schemas import Model
from careerpilot.settings import Settings
from careerpilot.workspace import CandidateWorkspace, list_candidates, stored_name

FORMAT = 1
WARNING = (
    "A backup is not encrypted: anyone who gets the file can read everything in it. It is suitable "
    "only for fictional data. Protected backups for real people are not available yet."
)
_DATABASE = "careerpilot.db"
_MANIFEST = "manifest.json"
_COUNTED = (Fact, Document, Job, Application, ApplicationAttempt, Submission)
_MAX_BYTES = 2_000_000_000


class BackupError(ValueError):
    """Nothing was changed, unless the message says otherwise."""


class Manifest(Model):
    format: int
    created: datetime
    revision: str
    fictional_data: bool
    candidates: dict[str, str]  # slug -> name
    counts: dict[str, int]
    files: dict[str, str]  # path in the backup -> SHA-256


def _sqlite_file(settings: Settings) -> Path:
    url = make_url(settings.database_url)
    if url.get_backend_name() != "sqlite" or not url.database:
        raise BackupError("Backups are only available for the built-in database")
    return Path(url.database)


@contextmanager
def _workplace(settings: Settings) -> Iterator[Path]:
    """A temporary folder next to the data, so that copies stay where the data already is."""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="backup-", dir=settings.data_dir, ignore_cleanup_errors=True
    ) as folder:
        yield Path(folder)


def _copy_database(source: Path, target: Path) -> None:
    """A consistent copy, even while CareerPilot is running."""
    with _connection(source) as old, _connection(target) as new:
        old.backup(new)


@contextmanager
def _connection(path: Path) -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(path, timeout=30)
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


@contextmanager
def _session(settings: Settings):
    """Unlike the dashboard's, this lets go of the file afterwards. Upgrades an old database."""
    factory = open_database(settings.database_url)
    try:
        with factory() as session:
            yield session
    finally:
        factory.kw["bind"].dispose()


def _at(folder: Path, name: str = _DATABASE) -> Settings:
    return Settings("backup", folder, f"sqlite:///{(folder / name).as_posix()}")


def _counts(session) -> dict[str, int]:
    return {m.__tablename__: session.scalar(select(func.count(m.id))) for m in _COUNTED}


def create_backup(
    settings: Settings, *, fictional_data: bool, only: str | None = None
) -> tuple[bytes, Manifest]:
    """`fictional_data` is the user's statement that no real person's data is in it.

    `only`: the slug of one candidate. Nothing of the others is in the file then.
    """
    if not fictional_data:
        raise BackupError(WARNING)
    source = _sqlite_file(settings)
    if not source.is_file():
        raise BackupError("There is no data yet")
    with _workplace(settings) as folder:
        _copy_database(source, folder / _DATABASE)
        copy = _at(folder)
        contents: dict[str, bytes] = {}
        with _session(copy) as session:
            people = list_candidates(session)
            if only and only not in {c.slug for c in people}:
                raise BackupError(f"No candidate {only!r}")
            for candidate in people:
                if only and candidate.slug != only:
                    # Works on the copy. Its folder is empty, so no documents are touched.
                    CandidateWorkspace(session, candidate, copy).delete_candidate(
                        confirm=candidate.slug
                    )
            people = list_candidates(session)
            if not people:
                raise BackupError("There is no data yet")
            for document in session.scalars(select(Document)):
                document.stored_path = stored_name(document.stored_path)
            for attempt in session.scalars(select(ApplicationAttempt)):
                if picture := attempt.context.get("screenshot"):
                    attempt.context = {**attempt.context, "screenshot": stored_name(picture)}
            session.commit()
            for candidate in people:
                home = settings.documents_dir / str(candidate.id)
                for path in sorted(p for p in home.rglob("*") if p.is_file()):
                    name = PurePosixPath(
                        "documents", str(candidate.id), *path.relative_to(home).parts
                    )
                    contents[str(name)] = path.read_bytes()
            missing = [
                d.filename
                for d in session.scalars(select(Document))
                if f"documents/{d.candidate_id}/{d.stored_path}" not in contents
            ]
            if missing:
                raise BackupError(f"These documents are missing: {', '.join(missing[:5])}")
            names, counts = {c.slug: c.name for c in people}, _counts(session)
        with _connection(folder / _DATABASE) as connection:
            # Deleted rows otherwise stay readable in the file.
            connection.isolation_level = None
            connection.execute("VACUUM")
            revision = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        contents[_DATABASE] = (folder / _DATABASE).read_bytes()
    manifest = Manifest(
        format=FORMAT, created=datetime.now().astimezone(), revision=revision,
        fictional_data=True, candidates=names, counts=counts,
        files={n: hashlib.sha256(c).hexdigest() for n, c in contents.items()},
    )  # fmt: skip
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(_MANIFEST, manifest.model_dump_json(indent=2))
        for name, content in contents.items():
            archive.writestr(name, content)
    data = buffer.getvalue()
    check_backup(settings, data)  # A backup that cannot be restored is worse than none.
    return data, manifest


def _read(data: bytes) -> tuple[Manifest, dict[str, bytes]]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            if sum(i.file_size for i in infos) > _MAX_BYTES:
                raise BackupError("This file is too large for a CareerPilot backup")
            names = [i.filename for i in infos]
            if _MANIFEST not in names or len(set(names)) != len(names):
                raise BackupError("This is not a CareerPilot backup")
            stated = json.loads(archive.read(_MANIFEST))
            if stated.get("format", 0) > FORMAT:
                raise BackupError("This backup was made by a newer CareerPilot. Update first")
            manifest = Manifest.model_validate(stated)
            contents = {n: archive.read(n) for n in names if n != _MANIFEST}
    except BackupError:
        raise
    except (zipfile.BadZipFile, OSError, EOFError, AttributeError, ValidationError, ValueError,
            NotImplementedError, RuntimeError) as error:  # fmt: skip
        raise BackupError("The file is damaged, or not a CareerPilot backup") from error
    if set(contents) != set(manifest.files) or _DATABASE not in contents:
        raise BackupError("The backup is incomplete, or something was added to it")
    for name, content in contents.items():
        if hashlib.sha256(content).hexdigest() != manifest.files[name]:
            raise BackupError(f"The backup is damaged: {name} has changed")
        parts = name.split("/")
        safe = parts[0] == "documents" and len(parts) in (3, 4) and parts[1].isdigit()
        if name != _DATABASE and (not safe or any(p in ("", ".", "..") for p in parts)
                                  or any(c in name for c in '\\:*?"<>|')):  # fmt: skip
            raise BackupError("The backup contains a file in an unexpected place")
    return manifest, contents


@contextmanager
def _unpacked(settings: Settings, data: bytes) -> Iterator[tuple[Manifest, dict[str, bytes], Path]]:
    """Everything is checked before anything else can happen."""
    manifest, contents = _read(data)
    if manifest.revision not in known_revisions():
        raise BackupError("This backup was made by a newer CareerPilot. Update first")
    with _workplace(settings) as folder:
        (folder / _DATABASE).write_bytes(contents[_DATABASE])
        try:
            with _connection(folder / _DATABASE) as connection:
                healthy = connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                healthy &= not connection.execute("PRAGMA foreign_key_check").fetchall()
        except sqlite3.DatabaseError:
            healthy = False
        if not healthy:
            raise BackupError("The database in the backup is damaged")
        with _session(_at(folder)) as session:  # Also upgrades it, as a trial.
            people = {c.slug: c.name for c in list_candidates(session)}
            if people != manifest.candidates or _counts(session) != manifest.counts:
                raise BackupError("The backup does not contain what it claims")
            for document in session.scalars(select(Document)):
                name = f"documents/{document.candidate_id}/{stored_name(document.stored_path)}"
                if manifest.files.get(name) != document.sha256:
                    raise BackupError(f"A document in the backup is missing: {document.filename}")
        yield manifest, contents, folder


def check_backup(settings: Settings, data: bytes) -> Manifest:
    """Whether this file can be restored. Changes nothing."""
    with _unpacked(settings, data) as (manifest, _, _):
        return manifest


def save_backup(settings: Settings, data: bytes, manifest: Manifest) -> Path:
    """Keep it in the data folder. A copy elsewhere is up to the user."""
    who = next(iter(manifest.candidates)) if len(manifest.candidates) == 1 else "everyone"
    folder = settings.data_dir / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"CareerPilot-backup-{who}-{manifest.created:%Y%m%d-%H%M%S}.zip"
    with path.open("xb") as file:  # Never replaces another backup.
        file.write(data)
    return path


def restore_backup(
    settings: Settings, data: bytes, *, replace: bool = False
) -> tuple[Manifest, Path | None]:
    """Bring everything back. Returns the manifest and where the previous data was saved.

    If there are candidates already, this is refused. `replace` is the explicit permission to put
    the backup in their place; their data is moved to another folder first, not deleted.
    """
    target = _sqlite_file(settings)
    with _unpacked(settings, data) as (manifest, contents, folder):
        present: list[str] = []
        if target.is_file():
            with _session(settings) as session:
                present = [c.slug for c in list_candidates(session)]
        if present and not replace:
            raise BackupError(
                f"There are already {len(present)} candidate(s) here, and their data is never "
                "overwritten. Restore into an empty CareerPilot, or replace them on purpose"
            )
        saved, documents = None, settings.documents_dir
        if present:
            # Moved aside rather than packed: it stays as protected as it was.
            saved = settings.data_dir / f"replaced-{datetime.now():%Y%m%d-%H%M%S}"
            saved.mkdir()
            _copy_database(target, saved / _DATABASE)
            if documents.exists():
                shutil.move(documents, saved / documents.name)
        elif documents.exists() and any(p.is_file() for p in documents.rglob("*")):
            raise BackupError(f"The folder {documents} is not empty. Nothing was changed")
        for name, content in contents.items():
            if name != _DATABASE:
                path = settings.data_dir / Path(*name.split("/"))
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
        target.parent.mkdir(parents=True, exist_ok=True)
        _copy_database(folder / _DATABASE, target)
    with _session(settings) as session:
        for candidate in list_candidates(session):
            ws = CandidateWorkspace(session, candidate, settings)
            ws.audit("candidate", "backup.restored", detail={"made": str(manifest.created)})
            pause(
                ws,
                f"Restored from a backup of {manifest.created:%Y-%m-%d %H:%M}. First record every "
                "application you sent after that time on the History page",
                "agent",
            )
        session.commit()
    return manifest, saved
