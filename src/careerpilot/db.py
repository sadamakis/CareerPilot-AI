"""Database tables and engine setup.

Every candidate-owned table carries candidate_id. Composite foreign keys make the database
itself refuse a row that links one candidate's application to another candidate's job.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path
from threading import Lock

from sqlalchemy import (
    JSON,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
    inspect,
    text,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker
from sqlalchemy.types import DateTime, TypeDecorator


def utcnow() -> datetime:
    return datetime.now(UTC)


class UtcDateTime(TypeDecorator):
    """SQLite drops time zones; normalize to UTC on write and restore on read."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return (value if value.tzinfo else value.replace(tzinfo=UTC)).astimezone(UTC)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return value if value.tzinfo else value.replace(tzinfo=UTC)


class Base(DeclarativeBase):
    type_annotation_map = {datetime: UtcDateTime, dict: JSON, list: JSON}


class Candidate(Base):
    __tablename__ = "candidates"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(50), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    profile: Mapped[dict]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class CandidateOwned:
    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), index=True
    )


class Fact(CandidateOwned, Base):
    """One claim about a candidate. Only verified facts may support an application."""

    __tablename__ = "facts"
    __table_args__ = (UniqueConstraint("candidate_id", "fingerprint"),)

    kind: Mapped[str] = mapped_column(String(30))
    content: Mapped[dict]
    fingerprint: Mapped[str] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default="unverified")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    verified_at: Mapped[datetime | None]


class Document(CandidateOwned, Base):
    __tablename__ = "documents"
    __table_args__ = (UniqueConstraint("candidate_id", "sha256"),)

    kind: Mapped[str] = mapped_column(String(30))
    filename: Mapped[str] = mapped_column(String(300))
    stored_path: Mapped[str] = mapped_column(String(500))
    sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Job(CandidateOwned, Base):
    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint("candidate_id", "source", "source_job_id"),
        UniqueConstraint("candidate_id", "id"),
    )

    source: Mapped[str] = mapped_column(String(50))
    source_job_id: Mapped[str] = mapped_column(String(300))
    title: Mapped[str] = mapped_column(String(300))
    company: Mapped[str | None] = mapped_column(String(300))
    location: Mapped[str | None] = mapped_column(String(300))
    url: Mapped[str | None] = mapped_column(Text)
    apply_url: Mapped[str | None] = mapped_column(Text)
    platform: Mapped[str | None] = mapped_column(String(50))
    description: Mapped[str] = mapped_column(Text, default="")
    description_complete: Mapped[bool] = mapped_column(default=True)
    employment_type: Mapped[str | None] = mapped_column(String(30))
    arrangement: Mapped[str | None] = mapped_column(String(30))
    salary: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    posted_at: Mapped[datetime | None]
    requisition_keys: Mapped[list] = mapped_column(default=list)
    source_metadata: Mapped[dict] = mapped_column(JSON, default=dict, server_default=text("'{}'"))
    discovered_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(default=utcnow)

    evaluation: Mapped[Evaluation | None] = relationship(
        back_populates="job", cascade="all, delete-orphan", overlaps="application,job"
    )
    application: Mapped[Application | None] = relationship(
        back_populates="job", overlaps="evaluation,job"
    )


class Evaluation(CandidateOwned, Base):
    """The latest evaluation of a job. Re-evaluating replaces it."""

    __tablename__ = "evaluations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["candidate_id", "job_id"], ["jobs.candidate_id", "jobs.id"], ondelete="CASCADE"
        ),
        UniqueConstraint("job_id"),
    )

    job_id: Mapped[int]
    score: Mapped[float]
    confidence: Mapped[float]
    recommendation: Mapped[str] = mapped_column(String(20))
    role_type: Mapped[str] = mapped_column(String(30))
    result: Mapped[dict]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    job: Mapped[Job] = relationship(back_populates="evaluation", overlaps="application")


class Application(CandidateOwned, Base):
    __tablename__ = "applications"
    __table_args__ = (
        ForeignKeyConstraint(["candidate_id", "job_id"], ["jobs.candidate_id", "jobs.id"]),
        UniqueConstraint("job_id"),
        UniqueConstraint("candidate_id", "id"),
    )

    job_id: Mapped[int]
    state: Mapped[str] = mapped_column(String(30), default="shortlisted")
    decision: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    # Submissions the candidate has confirmed are for a different position.
    distinct_from: Mapped[list] = mapped_column(default=list)
    resume_version: Mapped[str | None] = mapped_column(String(300))
    cover_letter_version: Mapped[str | None] = mapped_column(String(300))
    submitted_at: Mapped[datetime | None]
    confirmation: Mapped[str | None] = mapped_column(Text)
    recruiter: Mapped[str | None] = mapped_column(Text)
    interview_on: Mapped[date | None]
    follow_up_on: Mapped[date | None]
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    job: Mapped[Job] = relationship(back_populates="application", overlaps="evaluation")


def _belongs_to(table: str, column: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(["candidate_id", column], [f"{table}.candidate_id", f"{table}.id"])


class ApplicationPackage(CandidateOwned, Base):
    """Exactly what will be sent. Frozen when created; approval is written once."""

    __tablename__ = "application_packages"
    __table_args__ = (
        _belongs_to("applications", "application_id"),
        UniqueConstraint("application_id", "version"),
        UniqueConstraint("candidate_id", "id"),
    )

    application_id: Mapped[int]
    version: Mapped[int]
    content: Mapped[dict]
    content_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    # active_history: the write-once guard below needs the previous value, even if not loaded.
    decision: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), active_history=True)
    rules: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), active_history=True)
    authorized_at: Mapped[datetime | None] = mapped_column(active_history=True)


class JobDocument(CandidateOwned, Base):
    """One version of a document made for one job. Without a job: a resume for all of them."""

    __tablename__ = "job_documents"
    __table_args__ = (
        ForeignKeyConstraint(
            ["candidate_id", "job_id"], ["jobs.candidate_id", "jobs.id"], ondelete="CASCADE"
        ),
        UniqueConstraint("candidate_id", "job_id", "kind", "version"),
    )

    job_id: Mapped[int | None]
    kind: Mapped[str] = mapped_column(String(20))  # resume or cover_letter
    version: Mapped[int]
    document_id: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64))
    # The candidate's original, for a tailored resume.
    base_document_id: Mapped[int | None]
    base_sha256: Mapped[str | None] = mapped_column(String(64))
    # What was changed or written, the facts it relies on and the fingerprint of the posting.
    details: Mapped[dict]
    # The PDFs, and what the comparison found. Known before the approval, fixed with it.
    rendering_id: Mapped[int | None]
    base_rendering_id: Mapped[int | None]
    result: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    approved_at: Mapped[datetime | None] = mapped_column(active_history=True)
    ended_at: Mapped[datetime | None] = mapped_column(active_history=True)


class ApplicationAttempt(CandidateOwned, Base):
    """One browser session working on an application."""

    __tablename__ = "application_attempts"
    __table_args__ = (
        _belongs_to("applications", "application_id"),
        _belongs_to("application_packages", "package_id"),
        UniqueConstraint("application_id", "number"),
        Index(
            "uq_one_running_attempt",
            "application_id",
            unique=True,
            sqlite_where=text("outcome = 'running'"),
            postgresql_where=text("outcome = 'running'"),
        ),
    )

    application_id: Mapped[int]
    package_id: Mapped[int]
    number: Mapped[int]
    # running, submitted, unknown, failed, or stopped (by a rule or by the candidate)
    outcome: Mapped[str] = mapped_column(String(20), default="running")
    step: Mapped[str] = mapped_column(String(50), default="started")
    failure: Mapped[str | None] = mapped_column(String(30))
    detail: Mapped[str | None] = mapped_column(Text)
    context: Mapped[dict] = mapped_column(default=dict)
    final_check: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    confirmation: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(default=utcnow)
    submitting_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]


class Submission(CandidateOwned, Base):
    """History of every application sent, or possibly sent, from anywhere.

    Holds its own copy of the position's details, so it outlives changes to the job.
    """

    __tablename__ = "submissions"
    __table_args__ = (
        _belongs_to("applications", "application_id"),
        UniqueConstraint("candidate_id", "id"),
    )

    application_id: Mapped[int | None]
    origin: Mapped[str] = mapped_column(String(20))  # agent, manual or external
    status: Mapped[str] = mapped_column(String(20))  # pending, confirmed or void
    employer: Mapped[str | None] = mapped_column(String(300))
    title: Mapped[str | None] = mapped_column(String(300))
    location: Mapped[str | None] = mapped_column(String(300))
    url: Mapped[str | None] = mapped_column(Text)
    keys: Mapped[list] = mapped_column(default=list)
    submitted_on: Mapped[date | None]
    confirmation: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class PositionClaim(CandidateOwned, Base):
    """Makes the database refuse a second submission to the same position."""

    __tablename__ = "position_claims"
    __table_args__ = (
        _belongs_to("submissions", "submission_id"),
        UniqueConstraint("candidate_id", "key"),
    )

    submission_id: Mapped[int]
    key: Mapped[str] = mapped_column(String(500))


class ReadinessRecord(CandidateOwned, Base):
    """The latest readiness of one job, and the questions its employer publishes."""

    __tablename__ = "readiness"
    __table_args__ = (
        ForeignKeyConstraint(
            ["candidate_id", "job_id"], ["jobs.candidate_id", "jobs.id"], ondelete="CASCADE"
        ),
        UniqueConstraint("job_id"),
    )

    job_id: Mapped[int]
    published_form: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    form_read_at: Mapped[datetime | None]
    # Fingerprint of everything the result depends on.
    inputs: Mapped[str | None] = mapped_column(String(64))
    result: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    assessed_at: Mapped[datetime | None]


class ReadinessSnapshot(CandidateOwned, Base):
    """Metrics at one moment, to compare progress over time."""

    __tablename__ = "readiness_snapshots"

    at: Mapped[datetime] = mapped_column(default=utcnow)
    label: Mapped[str] = mapped_column(String(100), default="")
    metrics: Mapped[dict]


class AISuggestion(CandidateOwned, Base):
    """A checked AI reply. `key` covers everything it was based on, so it is not asked twice."""

    __tablename__ = "ai_suggestions"
    __table_args__ = (UniqueConstraint("candidate_id", "key"),)

    kind: Mapped[str] = mapped_column(String(20))  # match, draft or requirements
    key: Mapped[str] = mapped_column(String(64))
    label: Mapped[str] = mapped_column(Text)
    # pending, approved, rejected, superseded, declined (no usable reply) or stored
    status: Mapped[str] = mapped_column(String(20))
    output: Mapped[dict]
    context: Mapped[dict] = mapped_column(default=dict)
    provider: Mapped[str] = mapped_column(String(30))
    model: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    decided_at: Mapped[datetime | None]


class RecruiterMessage(CandidateOwned, Base):
    """An email the candidate saved, and what it seems to mean. Untrusted text."""

    __tablename__ = "recruiter_messages"
    __table_args__ = (
        _belongs_to("applications", "application_id"),
        UniqueConstraint("candidate_id", "sha256"),
    )

    application_id: Mapped[int | None]
    sha256: Mapped[str] = mapped_column(String(64))
    sender: Mapped[str] = mapped_column(String(300))
    subject: Mapped[str] = mapped_column(String(300))
    sent_at: Mapped[datetime | None]
    text: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(20))  # See followup.KINDS.
    evidence: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20))  # pending, accepted or dismissed
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class AuditEvent(CandidateOwned, Base):
    __tablename__ = "audit_events"

    at: Mapped[datetime] = mapped_column(default=utcnow)
    actor: Mapped[str] = mapped_column(String(30))
    action: Mapped[str] = mapped_column(String(80))
    entity: Mapped[str | None] = mapped_column(String(80))
    detail: Mapped[dict] = mapped_column(default=dict)


@event.listens_for(AuditEvent, "before_update")
def _audit_is_append_only(mapper, connection, target):
    raise RuntimeError("Audit events are append-only")


def _changed(target) -> dict[str, object]:
    """Changed attributes and the values they had before."""
    changes = {}
    for attribute in inspect(target).attrs:
        history = attribute.history
        if history.has_changes():
            changes[attribute.key] = history.deleted[0] if history.deleted else None
    return changes


@event.listens_for(ApplicationPackage, "before_update")
def _package_is_frozen(mapper, connection, target):
    approval = {"decision", "rules", "authorized_at"}
    for name, previous in _changed(target).items():
        if name not in approval or previous is not None:
            raise RuntimeError("Application packages cannot be changed; prepare a new version")


@event.listens_for(JobDocument, "before_update")
def _version_is_frozen(mapper, connection, target):
    changes = _changed(target)
    once = {name for name in ("approved_at", "ended_at") if name in changes}
    allowed = set(once)
    if target.approved_at is None or "approved_at" in changes:
        allowed |= {"rendering_id", "base_rendering_id", "result"}
    if set(changes) - allowed or any(changes[name] is not None for name in once):
        raise RuntimeError("A version cannot be changed; make a new one")


@event.listens_for(Submission, "before_update")
def _history_is_preserved(mapper, connection, target):
    if set(_changed(target)) - {"status", "confirmation", "note"}:
        raise RuntimeError("Application history cannot be rewritten")


@event.listens_for(Submission, "before_delete")
def _history_is_kept(mapper, connection, target):
    raise RuntimeError("Application history cannot be deleted; void the entry instead")


_migration_lock = Lock()  # Alembic keeps global state.


def _migrate(engine: Engine) -> None:
    from alembic import command
    from alembic.config import Config

    config = Config()
    config.set_main_option("script_location", "careerpilot:migrations")
    with _migration_lock:
        _keep_old_version(engine)
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")


def _keep_old_version(engine: Engine) -> None:
    """Before an update changes the database, copy it next to the original. Never replaces one."""
    file = Path(engine.url.database or "")
    if engine.dialect.name != "sqlite" or not file.is_file():
        return
    source = sqlite3.connect(file, timeout=30)
    try:
        tables = {name for (name,) in source.execute("SELECT name FROM sqlite_master")}
        if "alembic_version" not in tables:
            return  # New and empty.
        [revision] = source.execute("SELECT version_num FROM alembic_version").fetchone()
        if revision not in known_revisions():
            raise ValueError(
                "This data was written by a newer CareerPilot. Update the program first. "
                "Nothing was changed"
            )
        copy = file.with_name(f"{file.stem}-before-update-{revision}.db")
        if revision == _newest_revision() or copy.exists():
            return
        target = sqlite3.connect(copy)
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()


def _versions():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config()
    config.set_main_option("script_location", "careerpilot:migrations")
    return ScriptDirectory.from_config(config)


def known_revisions() -> set[str]:
    """Every version of the database this program can open and upgrade."""
    return {s.revision for s in _versions().walk_revisions()}


def _newest_revision() -> str:
    return _versions().get_current_head()


def open_database(url: str) -> sessionmaker:
    engine: Engine = create_engine(url)
    if engine.dialect.name == "sqlite":

        @event.listens_for(engine, "connect")
        def _pragmas(connection, _record):
            connection.execute("PRAGMA foreign_keys=ON")
            # Only one program can write at a time. Others wait this long for their turn.
            connection.execute("PRAGMA busy_timeout=30000")

    _migrate(engine)
    return sessionmaker(engine, expire_on_commit=False)
