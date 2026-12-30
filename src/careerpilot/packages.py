"""Frozen application materials and review-only candidate information."""

from __future__ import annotations

import hashlib
import re
import threading
from datetime import datetime
from typing import Literal

from sqlalchemy import select

from careerpilot.answers import is_demographic, is_demographic_answer, is_sensitive, plain_words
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


class ApplicationInformationItem(Model):
    section: str
    label: str
    value: str
    fact_ids: list[int]
    applicability: list[str] = []
    sensitive: bool = False
    demographic: bool = False
    needs_review: bool = False
    not_recorded: list[str] = []


class PackageContent(Model):
    application_url: str | None
    documents: list[PackageDocument]
    answers: list[PackageAnswer]
    declarations: list[PackageDeclaration] = []
    form: FormReport | None
    # Review-only candidate information. It is not sent by the application workflow.
    candidate_information: list[ApplicationInformationItem] | None = None
    # Fact ID -> fingerprint. An ID alone is not enough: SQLite can reuse a deleted row's ID.
    facts: dict[str, str] = {}
    # "inspected": a browser read the real form and tried these answers in it.
    # "published": prepared from known questions only, which is enough for the candidate but never
    # for submitting automatically. Packages from before this was recorded count as published.
    provenance: Literal["published", "inspected"] = "published"


_INFORMATION_SECTIONS = {
    "contact": "Contact",
    "residence": "Residence",
    "experience": "Employment history",
    "skill": "Skills",
    "education": "Education",
    "certification": "Certifications",
    "professional_development": "Professional development",
    "publication": "Publications",
    "professional_link": "Professional links",
    "professional_membership": "Professional memberships",
    "project": "Projects",
    "needs_classification": "Unclassified information",
    "industry": "Industry experience",
    "accomplishment": "Accomplishments",
    "statement": "Approved statements",
    "answer": "Approved application answers",
    "work_authorization": "Work authorization",
    "employer_record": "Employment history",
    "availability": "Availability",
    "salary_expectation": "Compensation expectations",
}
_INFORMATION_LABELS = {
    "authorized": "Work authorization",
    "needs_sponsorship": "Sponsorship",
    "people_managed": "People managed",
    "start": "Start date",
    "end": "End date",
    "start_year": "Start year",
    "completion_year": "Completion year",
    "end_year": "End year",
    "course_title": "Course",
    "publication_name": "Publisher",
    "certificate_status": "Certificate status",
    "earliest_start": "Earliest start",
    "notice_period": "Notice period",
    "amount": "Amount",
    "currency": "Currency",
    "period": "Period",
    "answer": "Answer",
}


def _information_value(value: object) -> str:
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, list):
        return "; ".join(map(str, value))
    return str(value)


def _candidate_information(facts: list[Fact]) -> list[ApplicationInformationItem]:
    """Make an ordered, candidate-facing snapshot from verified facts only."""
    experiences = [f for f in facts if f.kind == "experience"]
    company_roles: dict[str, list[Fact]] = {}
    for role in experiences:
        company_roles.setdefault(role.content["company"].casefold(), []).append(role)

    items = []
    for fact in facts:
        content = fact.content
        kind = fact.kind
        section = _INFORMATION_SECTIONS.get(kind)
        if section is None:
            continue
        if kind == "experience":
            title = f"{content['title']} — {content['company']}"
            end = content.get("end")
            value = [f"Dates: {content['start']} – {end or 'Present'}"]
            if content.get("people_managed") is not None:
                value.append(f"People managed: {content['people_managed']}")
            for label, key in (
                ("Employment status", "employment_status"),
                ("Responsibilities", "responsibilities"),
                ("Leadership experience", "leadership"),
                ("Fields of work", "domains"),
                ("Technologies", "technologies"),
                ("Methodologies", "methodologies"),
                ("Accomplishments", "highlights"),
            ):
                if content.get(key):
                    value.append(f"{label}: {_information_value(content[key])}")
            related = [
                f
                for f in facts
                if f.kind == "accomplishment"
                and (f.content.get("company") or "").casefold()
                == content["company"].casefold()
                and len(company_roles.get(content["company"].casefold(), [])) == 1
            ]
            value.extend(f"Accomplishment: {f.content['text']}" for f in related)
            not_recorded = [
                label
                for label, key in (
                    ("Employment status", "employment_status"),
                    ("Responsibilities", "responsibilities"),
                    ("Leadership experience", "leadership"),
                    ("Technologies", "technologies"),
                    ("Methodologies", "methodologies"),
                    ("Accomplishments", "highlights"),
                )
                if not content.get(key) and not (key == "highlights" and related)
            ]
            items.append(
                ApplicationInformationItem(
                    section=section,
                    label=title,
                    value="\n".join(value),
                    fact_ids=[fact.id, *(f.id for f in related)],
                    not_recorded=not_recorded,
                )
            )
            continue
        if kind == "accomplishment":
            company = content.get("company")
            role_count = len(company_roles.get((company or "").casefold(), []))
            if company and role_count == 1:
                continue
            ambiguous = bool(company)
            items.append(
                ApplicationInformationItem(
                    section=section,
                    label=(
                        f"Company-level accomplishment; role not identified ({company})"
                        if ambiguous else "Unassigned accomplishment"
                    ),
                    value=content["text"],
                    fact_ids=[fact.id],
                    needs_review=ambiguous,
                )
            )
            continue

        if kind == "answer":
            label = content.get("question") or content.get("topic") or "Approved answer"
            applicability = [
                *(f"Employer: {name}" for name in content.get("employers") or []),
                *(f"Country: {name}" for name in content.get("countries") or []),
            ]
            items.append(
                ApplicationInformationItem(
                    section=section,
                    label=label,
                    value=content["answer"],
                    fact_ids=[fact.id],
                    applicability=applicability,
                    sensitive=is_sensitive(f"{label} {content.get('topic') or ''}"),
                    demographic=is_demographic_answer(content),
                )
            )
            continue

        title_key = next(
            (
                key
                for key in ("name", "title", "course_title", "label", "country")
                if content.get(key)
            ),
            None,
        )
        label = str(content[title_key]) if title_key else section
        if kind == "work_authorization":
            value = (
                f"Authorized to work: {_information_value(content['authorized'])}\n"
                f"Needs sponsorship: {_information_value(content['needs_sponsorship'])}"
            )
        else:
            details = [
                f"{_INFORMATION_LABELS.get(key, key.replace('_', ' ').capitalize())}: "
                f"{_information_value(value)}"
                for key, value in content.items()
                if key not in {"kind", title_key} and value not in (None, "", [])
            ]
            value = "\n".join(details) if details else label
        items.append(
            ApplicationInformationItem(
                section=section,
                label=label,
                value=value,
                fact_ids=[fact.id],
                sensitive=(
                    is_sensitive(section + " " + label)
                    or any(is_sensitive(key.replace("_", " ")) for key in content if key != "kind")
                ),
                needs_review=kind == "needs_classification",
            )
        )
    return items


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
    verified = ws.facts("verified")
    cited = {i for item in (*documents, *answers) for i in item.fact_ids}
    cited.update(f.id for f in verified)
    return PackageContent(
        application_url=application_url(ws.get(Job, application.job_id)),
        documents=documents,
        answers=answers,
        declarations=declarations,
        form=form,
        candidate_information=_candidate_information(verified),
        facts={str(f.id): f.fingerprint for f in verified if f.id in cited},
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
    if not by_person:
        demographics = [
            fact for fact in ws.facts("verified")
            if fact.kind == "answer" and is_demographic_answer(fact.content)
        ]
        demographic_ids = {fact.id for fact in demographics}
        demographic_questions = {
            plain_words(fact.content["question"])
            for fact in demographics if fact.content.get("question")
        }
        if any(
            is_demographic(answer.question)
            or plain_words(answer.question) in demographic_questions
            or demographic_ids.intersection(answer.fact_ids)
            for answer in content.answers
        ) or any(
            is_demographic(declaration.text)
            or plain_words(declaration.text) in demographic_questions
            for declaration in content.declarations
        ):
            problems.append("Demographic answers are not authorized for automatic completion")
    if content.candidate_information is not None and set(content.facts) != set(verified):
        problems.append("Your confirmed candidate information has changed")
    elif content.candidate_information is not None and any(
        verified.get(fact_id) != fingerprint
        for fact_id, fingerprint in content.facts.items()
    ):
        problems.append("Your confirmed candidate information has changed")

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
