"""CandidateWorkspace: the only route from application code to candidate data.

Isolation is enforced here rather than remembered at each call site: every read is filtered
by the workspace's candidate, and every write is stamped with it.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from collections.abc import Iterable
from datetime import timedelta
from pathlib import Path

from sqlalchemy import Select, delete, select
from sqlalchemy.orm import Session, joinedload

from careerpilot.answers import is_demographic_answer
from careerpilot.db import (
    AISuggestion,
    Application,
    ApplicationAttempt,
    ApplicationPackage,
    AuditEvent,
    Candidate,
    Document,
    Fact,
    Job,
    JobDocument,
    PositionClaim,
    ReadinessRecord,
    ReadinessSnapshot,
    RecruiterMessage,
    Submission,
    utcnow,
)
from careerpilot.schemas import (
    SINGLE_FACTS,
    CandidateProfile,
    FactContent,
    JobPosting,
    ProfileFile,
)
from careerpilot.settings import Settings
from careerpilot.text import enrich

PROFILE_FILE_SOURCE = "profile-file"
# Written by the resume reader where it found nothing. Must never reach an application.
PLACEHOLDER = "REVIEW"


class NotFound(LookupError):
    pass


def digest(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


def stored_name(path: str) -> str:
    """The file's own name. Older entries hold the full path on the computer they were made on."""
    return re.split(r"[\\/]", path)[-1]


def posting_of(job: Job) -> JobPosting:
    return JobPosting(**{name: getattr(job, name) for name in JobPosting.model_fields})


def list_candidates(session: Session) -> list[Candidate]:
    return list(session.scalars(select(Candidate).order_by(Candidate.name)))


class CandidateWorkspace:
    def __init__(self, session: Session, candidate: Candidate, settings: Settings):
        self.session = session
        self.candidate = candidate
        self.settings = settings

    # --- lifecycle ---

    @classmethod
    def open(cls, session: Session, slug: str, settings: Settings) -> CandidateWorkspace:
        candidate = session.scalar(select(Candidate).where(Candidate.slug == slug))
        if candidate is None:
            raise NotFound(f"No candidate {slug!r}")
        return cls(session, candidate, settings)

    @classmethod
    def import_profile(
        cls,
        session: Session,
        data: ProfileFile,
        settings: Settings,
        *,
        confirm_facts: bool = False,
        complete: bool = False,
    ) -> CandidateWorkspace:
        """Create or update a candidate. Facts dropped from the file are removed.

        Facts entered in the dashboard are only removed if `complete` says that the file was made
        from everything known about this candidate.
        """
        candidate = session.scalar(select(Candidate).where(Candidate.slug == data.slug))
        if candidate is None:
            candidate = Candidate(slug=data.slug, name=data.name, profile={})
            session.add(candidate)
        candidate.name = data.name
        candidate.profile = data.profile().model_dump(mode="json")
        session.flush()

        ws = cls(session, candidate, settings)
        contents = data.facts()
        keep = {ws.fingerprint(c) for c in contents}
        replaced = {c.kind for c in contents} & SINGLE_FACTS
        for fact in ws.facts():
            dropped = fact.source == PROFILE_FILE_SOURCE or fact.kind in replaced
            dropped |= complete and fact.status != "rejected"
            if fact.kind == "answer" and is_demographic_answer(fact.content):
                dropped = False
            if dropped and fact.fingerprint not in keep:
                session.delete(fact)
        session.flush()
        facts = [ws.add_fact(c, PROFILE_FILE_SOURCE) for c in contents]
        if confirm_facts:
            for fact in facts:
                ws.set_fact_status(fact.id, "verified")
        ws.audit("candidate", "profile.imported", detail={"facts": len(facts)})
        return ws

    def delete_candidate(self, *, confirm: str) -> None:
        """Erase the candidate, their application history and stored documents.

        `confirm` must repeat the candidate's slug, so no caller can do this by accident.
        """
        if confirm != self.candidate.slug:
            raise ValueError("To delete this candidate, confirm by typing the slug exactly")
        for model in (
            RecruiterMessage, PositionClaim, Submission, ApplicationAttempt, ApplicationPackage,
            Application, ReadinessRecord, ReadinessSnapshot, JobDocument, Job, Fact,
            Document, AISuggestion, AuditEvent,
        ):  # fmt: skip
            self.session.execute(delete(model).where(model.candidate_id == self.candidate.id))
        self.session.execute(delete(Candidate).where(Candidate.id == self.candidate.id))
        self.session.commit()
        if self.documents_dir.exists():
            shutil.rmtree(self.documents_dir)

    # --- helpers ---

    @property
    def profile(self) -> CandidateProfile:
        return CandidateProfile.model_validate(self.candidate.profile)

    @property
    def documents_dir(self) -> Path:
        return self.settings.documents_dir / str(self.candidate.id)

    def file_of(self, document: Document) -> Path:
        """Where a document is now, which may differ from where it was when it was added."""
        return self.documents_dir / stored_name(document.stored_path)

    def query(self, model) -> Select:
        return select(model).where(model.candidate_id == self.candidate.id)

    def get(self, model, entity_id: int):
        found = self.session.scalar(self.query(model).where(model.id == entity_id))
        if found is None:
            raise NotFound(f"No {model.__name__.lower()} {entity_id} for this candidate")
        return found

    def audit(
        self, actor: str, action: str, entity: object = None, detail: dict | None = None
    ) -> None:
        label = f"{type(entity).__name__.lower()}:{entity.id}" if entity is not None else None
        self.session.add(
            AuditEvent(
                candidate_id=self.candidate.id,
                actor=actor,
                action=action,
                entity=label,
                detail=detail or {},
            )
        )

    # --- facts ---

    @staticmethod
    def fingerprint(content: FactContent) -> str:
        return digest(content.model_dump(mode="json"))

    def facts(self, status: str | None = None) -> list[Fact]:
        query = self.query(Fact).order_by(Fact.kind, Fact.id)
        if status:
            query = query.where(Fact.status == status)
        return list(self.session.scalars(query))

    def add_fact(self, content: FactContent, source: str) -> Fact:
        fingerprint = self.fingerprint(content)
        fact = self.session.scalar(self.query(Fact).where(Fact.fingerprint == fingerprint))
        if fact is None:
            fact = Fact(
                candidate_id=self.candidate.id,
                kind=content.kind,
                content=content.model_dump(mode="json"),
                fingerprint=fingerprint,
                source=source,
                status="unverified",
            )
            self.session.add(fact)
            self.session.flush()
        return fact

    def confirm_fact(self, content: FactContent, source: str = "answers-page") -> Fact:
        """Save something the candidate has just stated as true."""
        if content.kind in SINGLE_FACTS:
            for old in self.facts():
                if old.kind == content.kind and old.fingerprint != self.fingerprint(content):
                    self.session.delete(old)
            self.session.flush()
        fact = self.add_fact(content, source)
        return self.set_fact_status(fact.id, "verified")

    def set_fact_status(self, fact_id: int, status: str) -> Fact:
        if status not in ("verified", "unverified", "rejected"):
            raise ValueError(f"Invalid fact status {status!r}")
        fact = self.get(Fact, fact_id)
        if status == "verified" and re.search(rf"\b{PLACEHOLDER}\b", json.dumps(fact.content)):
            raise ValueError(f"Replace the text marked {PLACEHOLDER} before you confirm this")
        if fact.status != status:
            fact.status = status
            fact.verified_at = utcnow() if status == "verified" else None
            self.audit("candidate", f"fact.{status}", fact)
        return fact

    def start_fresh_extraction(self, source: str) -> int:
        """Archive unconfirmed extraction rows; never remove confirmed or unrelated facts."""
        count = 0
        for fact in self.facts():
            if fact.status == "unverified" and fact.source.startswith("resume:"):
                fact.status = "rejected"
                fact.verified_at = None
                count += 1
        self.audit(
            "candidate",
            "resume.fresh_extraction",
            detail={"source": source[:200], "archived": count},
        )
        self.session.flush()
        return count

    def reclassify_fact(self, fact_id: int, content: FactContent) -> Fact:
        """Move an extracted claim to the candidate-confirmed category chosen in review."""
        old = self.get(Fact, fact_id)
        new = self.add_fact(content, f"reclassified from {old.source}"[:200])
        self.set_fact_status(old.id, "rejected")
        self.set_fact_status(new.id, "verified")
        self.audit(
            "candidate",
            "fact.reclassified",
            new,
            {"replaces": old.id, "before": old.kind, "after": content.kind},
        )
        self.session.flush()
        return new

    def correct_fact(self, fact_id: int, content: FactContent) -> Fact:
        """The candidate replaces a fact with a true version, which is confirmed at once.

        Facts are never edited. The old one is no longer used but stays visible, so applications
        prepared from it are recognized as outdated, and the log says what replaced it.
        """
        old = self.get(Fact, fact_id)
        if old.kind != content.kind:
            raise ValueError(f"This fact is about {old.kind}, not {content.kind}")
        if old.fingerprint == self.fingerprint(content):
            return self.set_fact_status(old.id, "verified")
        before = old.content
        new = self.add_fact(content, f"corrected from {old.source}"[:200])
        self.set_fact_status(old.id, "rejected")
        self.set_fact_status(new.id, "verified")
        after = new.content
        changed = sorted(k for k in after if after[k] != before.get(k))
        self.audit("candidate", "fact.corrected", new, {"replaces": old.id, "changed": changed})
        if content.kind == "contact":
            self.candidate.name = content.name
            contact = {k: v for k, v in after.items() if k not in ("kind", "name")}
            self.candidate.profile |= {"name": content.name, "contact": contact}
        self.session.flush()
        return new

    def profile_file(self) -> ProfileFile:
        """The editable form of this candidate: profile plus every fact not rejected."""
        groups = {
            "experience": "experience", "skill": "skills", "education": "education",
            "certification": "certifications", "industry": "industries", "answer": "answers",
            "professional_development": "professional_development",
            "publication": "publications", "professional_link": "professional_links",
            "professional_membership": "professional_memberships", "project": "projects",
            "needs_classification": "needs_classification",
            "work_authorization": "work_authorization", "accomplishment": "accomplishments",
            "statement": "statements",
        }  # fmt: skip
        data: dict = dict(self.candidate.profile)
        for fact in self.facts():
            if fact.kind == "answer" and is_demographic_answer(fact.content):
                continue
            if fact.status != "rejected" and fact.kind in groups:
                data.setdefault(groups[fact.kind], []).append(fact.content)
            elif fact.status != "rejected" and fact.kind != "contact":
                data[fact.kind] = fact.content
        return ProfileFile.model_validate(data)

    def add_document(self, kind: str, filename: str, content: bytes) -> Document:
        sha256 = hashlib.sha256(content).hexdigest()
        existing = self.session.scalar(self.query(Document).where(Document.sha256 == sha256))
        if existing:
            return existing
        self.documents_dir.mkdir(parents=True, exist_ok=True)
        # The stored name is derived from the content, never from the uploaded filename.
        path = self.documents_dir / f"{sha256}{Path(filename).suffix.lower()}"
        path.write_bytes(content)
        document = Document(
            candidate_id=self.candidate.id,
            kind=kind,
            filename=Path(filename).name,
            stored_path=str(path),
            sha256=sha256,
        )
        self.session.add(document)
        self.session.flush()
        self.audit("candidate", "document.added", document, {"kind": kind})
        return document

    # --- jobs ---

    def save_job(
        self, posting: JobPosting, *, enrich_fields: bool = True, refresh_existing: bool = True
    ) -> tuple[Job, bool]:
        """Insert or refresh a posting. Returns (job, created)."""
        if enrich_fields:
            posting = enrich(posting)
        job = self.session.scalar(
            self.query(Job).where(
                Job.source == posting.source, Job.source_job_id == posting.source_job_id
            )
        )
        values = posting.model_dump(exclude={"salary"})
        values["salary"] = posting.salary.model_dump() if posting.salary else None
        created = job is None
        if job is not None and not refresh_existing:
            return job, False
        if created:
            job = Job(candidate_id=self.candidate.id, **values)
            self.session.add(job)
        else:
            # A later snippet must not overwrite a full description the candidate supplied.
            if job.description_complete and not posting.description_complete:
                values = {}
            for key, value in values.items():
                setattr(job, key, value)
            job.last_seen_at = utcnow()
        self.session.flush()
        return job, created

    def jobs(self) -> list[Job]:
        query = (
            self.query(Job)
            .options(joinedload(Job.evaluation), joinedload(Job.application))
            .order_by(Job.discovered_at.desc())
        )
        return list(self.session.scalars(query))

    def complete_lead(self, job_id: int, *, description: str, **fields: str | None) -> Job:
        """Fill in a lead with details the candidate supplied."""
        allowed = {"title", "company", "location", "apply_url"}
        if unknown := set(fields) - allowed:
            raise ValueError(f"Cannot set {sorted(unknown)}")
        job = self.get(Job, job_id)
        for key, value in fields.items():
            if value:
                setattr(job, key, value)
        job.description = description
        job.description_complete = True
        posting = enrich(posting_of(job))
        job.employment_type, job.arrangement = posting.employment_type, posting.arrangement
        job.salary = posting.salary.model_dump() if posting.salary else None
        self.audit("candidate", "job.completed", job)
        self.session.flush()
        return job

    def purge_stale_jobs(self, older_than_days: int) -> int:
        """Retention: drop postings not seen recently that were never applied to."""
        cutoff = utcnow() - timedelta(days=older_than_days)
        stale: Iterable[Job] = [
            j for j in self.jobs() if j.application is None and j.last_seen_at < cutoff
        ]
        count = 0
        for job in stale:
            self.session.delete(job)
            count += 1
        self.audit("candidate", "jobs.purged", detail={"count": count, "days": older_than_days})
        return count
