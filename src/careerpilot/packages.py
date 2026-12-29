"""Application packages: exactly what will be sent, frozen before anyone approves it."""

from __future__ import annotations

import hashlib
import re
import threading
from datetime import datetime
from typing import Literal

from sqlalchemy import select

from careerpilot.db import Application, ApplicationPackage, Document, Fact, Job
from careerpilot.policy import FormField, FormReport
from careerpilot.schemas import Model
from careerpilot.sources.http import is_no_automation_url
from careerpilot.versions import NAMES, usable_document
from careerpilot.workspace import CandidateWorkspace, digest

_PACKAGE_LOCK = threading.Lock()

# After the name of a required document that the candidate has not approved.
NOT_APPROVED = "(needs your approval)"


class PackageDocument(Model):
    document_id: int
    kind: str
    filename: str
    sha256: str
    # The form field it is uploaded to, and the facts a generated document was written from.
    field: str | None = None
    fact_ids: list[int] = []


class PackageAnswer(Model):
    field: str | None = None
    question: str
    answer: str
    # The confirmed facts that support this answer.
    fact_ids: list[int]
    # All selected options of a multiple-choice question.
    choices: list[str] = []
    # Set if the answer is the date of application, which must still be right when it is sent.
    date_format: str | None = None
    # "ai" if an AI matched the question to the fact and the candidate has not confirmed it.
    source: str = "rule"


class PackageDeclaration(Model):
    field: str
    text: str


class PackageContent(Model):
    application_url: str | None
    documents: list[PackageDocument]
    answers: list[PackageAnswer]
    declarations: list[PackageDeclaration] = []
    form: FormReport | None
    # Fact ID -> fingerprint. An ID alone is not enough: SQLite can reuse a deleted row's ID.
    facts: dict[str, str] = {}
    # "inspected": a browser read the real form and tried these answers in it.
    # "published": prepared from known questions only, which is enough for the candidate but never
    # for submitting automatically. Packages from before this was recorded count as published.
    provenance: Literal["published", "inspected"] = "published"


def describe_document(
    document: Document, *, field: str | None = None, fact_ids: list[int] | None = None
) -> PackageDocument:
    return PackageDocument(
        document_id=document.id,
        kind=document.kind.removeprefix("generated_"),
        filename=document.filename,
        sha256=document.sha256,
        field=field,
        fact_ids=fact_ids or [],
    )


def upload_kind(label: str) -> str | None:
    """Which document a form asks for."""
    words = " ".join(re.findall(r"\w+", label.casefold()))
    if "cover letter" in words:
        return "cover_letter"
    return "resume" if re.search(r"\b(resume|résumé|cv)\b", words) else None


def accepts(item: FormField, filename: str) -> bool:
    allowed = [a.strip().lower() for a in item.accept.split(",") if a.strip().startswith(".")]
    return not allowed or filename.lower().endswith(tuple(allowed))


def _document_problems(ws: CandidateWorkspace, content: PackageContent, job: Job) -> list[str]:
    """Only documents the candidate approved for this job, in the version approved last."""
    problems = []
    for item in content.documents:
        usable, name = usable_document(ws, item.kind, job), NAMES.get(item.kind, "document")
        if usable is None:
            problems.append(f"Your {name} for this application needs your approval")
        elif usable.document.sha256 != item.sha256:
            problems.append(f"A different {name} is to be used now")
    included = {d.kind for d in content.documents}
    for item in content.form.fields if content.form else ():
        kind = upload_kind(item.label) if item.kind == "file" else None
        if kind and kind not in included and (usable := usable_document(ws, kind, job)):
            # A field for other types of files stays empty, or was reported when it was read.
            if accepts(item, usable.document.filename):
                problems.append(f"The {NAMES[kind]} you approved is not included yet")
    return problems


def application_url(job: Job) -> str | None:
    return job.apply_url or job.url


def content_of(package: ApplicationPackage) -> PackageContent:
    return PackageContent.model_validate(package.content)


def latest_package(ws: CandidateWorkspace, application_id: int) -> ApplicationPackage | None:
    query = ws.query(ApplicationPackage).where(ApplicationPackage.application_id == application_id)
    return ws.session.scalar(query.order_by(ApplicationPackage.version.desc()).limit(1))


def save_package(
    ws: CandidateWorkspace, application: Application, content: PackageContent
) -> ApplicationPackage:
    with _PACKAGE_LOCK:
        previous = latest_package(ws, application.id)
        data = content.model_dump(mode="json")
        if previous and not previous.authorized_at and previous.content_hash == digest(data):
            return previous
        package = ApplicationPackage(
            candidate_id=ws.candidate.id,
            application_id=application.id,
            version=previous.version + 1 if previous else 1,
            content=data,
            content_hash=digest(data),
        )
        ws.session.add(package)
        ws.session.flush()
        ws.audit("agent", "package.prepared", package, {"version": package.version})
        return package


def build_content(
    ws: CandidateWorkspace,
    application: Application,
    *,
    documents: list[PackageDocument],
    answers: list[PackageAnswer],
    declarations: list[PackageDeclaration],
    form: FormReport | None,
    inspected: bool,
) -> PackageContent:
    for item in documents:
        ws.get(Document, item.document_id)  # Must belong to this candidate.
    cited = {i for item in (*documents, *answers) for i in item.fact_ids}
    return PackageContent(
        application_url=application_url(ws.get(Job, application.job_id)),
        documents=documents,
        answers=answers,
        declarations=declarations,
        form=form,
        facts={str(f.id): f.fingerprint for f in ws.facts() if f.id in cited},
        provenance="inspected" if inspected and form is not None else "published",
    )


def package_problems(
    ws: CandidateWorkspace, package: ApplicationPackage, job: Job, *, by_person: bool = False
) -> list[str]:
    """Reasons the package can no longer be trusted as it stands.

    `by_person`: the candidate will submit it, so a site that prohibits automation is no problem.
    """
    problems = []
    if digest(package.content) != package.content_hash:
        return ["The application package was altered after it was prepared"]
    content = content_of(package)

    if not content.application_url or content.application_url != application_url(job):
        problems.append("The application link is missing or has changed")
    elif not by_person and is_no_automation_url(content.application_url):
        problems.append("The application link is on a site that prohibits automation")

    for item in content.documents:
        document = ws.session.scalar(ws.query(Document).where(Document.id == item.document_id))
        path = ws.file_of(document) if document else None
        if not path or not path.is_file():
            problems.append(f"{item.filename} is missing")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != item.sha256:
            problems.append(f"{item.filename} has changed")

    problems += _document_problems(ws, content, job)
    verified = {
        str(id_): fingerprint
        for id_, fingerprint in ws.session.execute(
            select(Fact.id, Fact.fingerprint).where(
                Fact.candidate_id == ws.candidate.id, Fact.status == "verified"
            )
        )
    }

    def confirmed(fact_ids: list[int]) -> bool:
        return all(
            str(i) in content.facts and verified.get(str(i)) == content.facts[str(i)]
            for i in fact_ids
        )

    dates = [a for a in content.answers if a.date_format]
    if any(datetime.now().strftime(a.date_format) != a.answer for a in dates):
        problems.append("The application date in the package is no longer today")
    others = [a for a in content.answers if not a.date_format]
    unsupported = [a for a in others if not a.fact_ids or not confirmed(a.fact_ids)]
    if unsupported:
        problems.append(f"{len(unsupported)} answer(s) are not supported by confirmed facts")
    for item in content.documents:
        if not confirmed(item.fact_ids):
            problems.append(f"{item.filename} contains facts that are no longer confirmed")
    listed = {d.text for d in content.declarations}
    if content.form and listed - set(content.form.declarations):
        problems.append("The package accepts a declaration that was not reported for approval")
    return problems
