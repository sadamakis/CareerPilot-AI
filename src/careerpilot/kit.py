"""Application kits: everything a candidate needs to submit an application themselves.

A kit is a view of a frozen package. Making, viewing or exporting one never changes the state of
the application, and a kit made from published questions can never be used to submit automatically.

Kits hold personal data. They are written only to the candidate's own data folder, only after a
warning, and nothing here can send them anywhere.
"""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass
from html import escape
from pathlib import Path
from typing import TypeVar

from careerpilot.answers import JobContext, is_declaration, is_demographic, is_sensitive
from careerpilot.approvals import kit_approval, record_kit_approval
from careerpilot.automation.documents import get_document
from careerpilot.automation.forms import Plan, document_bytes, plan_answers
from careerpilot.db import Application, ApplicationPackage, Fact, Job, ReadinessRecord
from careerpilot.history import employer_limits, find_duplicates
from careerpilot.packages import (
    NOT_APPROVED,
    ApplicationInformationItem,
    PackageContent,
    PackageDocument,
    accepts,
    content_of,
    latest_package,
    package_problems,
)
from careerpilot.policy import FormField, FormReport
from careerpilot.versions import NAMES
from careerpilot.workflow import prepare_package
from careerpilot.workspace import CandidateWorkspace

_T = TypeVar("_T")

# Asked by most employers. Used when the questions of a form are not known.
_COMMON = [
    "First name", "Last name", "Email", "Phone", "LinkedIn profile", "Location",
    "Current company", "Current job title", "Notice period",
    "Are you authorized to work in the country where this role is located?",
    "Will you now or in the future require visa sponsorship?",
    "What is your expected salary?",
]  # fmt: skip
QUESTION_SOURCES = {
    "inspected": "Previously inspected from the real form; it may have changed since.",
    "published": "Based on published questions only; the live form was not inspected.",
    "none": "The employer's questions are uninspected and unknown; these are common questions.",
}


@dataclass(frozen=True)
class KitQuestion:
    question: str
    answer: str | None
    required: bool
    sensitive: bool
    by_ai: bool = False
    fact_ids: tuple[int, ...] = ()
    demographic: bool = False


@dataclass(frozen=True)
class Kit:
    application: Application
    job: Job
    package: ApplicationPackage
    questions: list[KitQuestion]
    information: list[ApplicationInformationItem]
    information_gaps: list[str]
    information_review: list[str]
    # Required, but only the candidate can fill these in.
    missing: list[str]
    declarations: list[str]
    documents: list[PackageDocument]
    source: str
    duplicates: list[str]
    limits: list[str]
    # Reasons to prepare it again before using it.
    outdated: list[str]
    # Documents that are not in the kit, because the candidate has not approved any.
    waiting: list[str]

    @property
    def link(self) -> str | None:
        return content_of(self.package).application_url


@dataclass(frozen=True)
class ApprovedKitInformation:
    """Information approved for manual use, not authorization for submission."""

    application_id: int
    package_version: int
    package_hash: str
    information: tuple[ApplicationInformationItem, ...]
    answers: tuple[KitQuestion, ...]
    documents: tuple[PackageDocument, ...]
    missing: tuple[str, ...]
    information_gaps: tuple[str, ...]
    information_review: tuple[str, ...]


# --- Preparing --------------------------------------------------------------------------


def known_form(ws: CandidateWorkspace, job: Job, application_id: int) -> FormReport | None:
    """The questions as last seen, on the real form or as published, whichever is newer."""
    packages = ws.query(ApplicationPackage).where(
        ApplicationPackage.application_id == application_id
    )
    inspected = next(
        (
            p
            for p in ws.session.scalars(packages.order_by(ApplicationPackage.version.desc()))
            if content_of(p).provenance == "inspected"
        ),
        None,
    )
    record = ws.session.scalar(ws.query(ReadinessRecord).where(ReadinessRecord.job_id == job.id))
    published = record if record and record.published_form else None
    if inspected and not (published and published.form_read_at > inspected.created_at):
        form = content_of(inspected).form
    elif published:
        form = FormReport.model_validate(published.published_form)
    else:
        return None
    return form.model_copy(
        update={"unanswered_questions": [], "unsupported_answers": [], "declarations": []}
    )


def _plan(ws: CandidateWorkspace, job: Job, form: FormReport | None, facts: list[Fact]) -> Plan:
    context = JobContext(job.company or "", job.location or "")
    if form is not None:
        plan = plan_answers(form, facts, context, manual_kit=True)
        by_name = {f.name: f for f in plan.form.fields}
        for name, kind in plan.uploads.items():
            item, document = by_name[name], get_document(ws, kind, job)
            if item.required and document is None:
                plan.form.unanswered_questions.append(f"{item.label} {NOT_APPROVED}")
            elif item.required and not accepts(item, document.filename):
                plan.form.unanswered_questions.append(f"{item.label} (accepts {item.accept})")
        return plan
    common = [FormField(name=str(n), label=text, kind="text") for n, text in enumerate(_COMMON)]
    return plan_answers(FormReport(fields=common), facts, context, manual_kit=True)


def _needs_renewal(ws: CandidateWorkspace, job: Job, package: ApplicationPackage) -> list[str]:
    if problems := package_problems(ws, package, job, by_person=True):
        return problems
    content, facts, problems = content_of(package), ws.facts("verified"), []
    if content.candidate_information is None:
        return ["Prepare this kit again to include structured application information"]
    form = known_form(ws, job, package.application_id)
    plan = _plan(ws, job, form, facts)
    if content.provenance == "inspected":
        # Answers picked in the browser can be worded differently, so compare only what is open.
        before = content.form.unanswered_questions if content.form else []
        if form != content.form.model_copy(
            update={"unanswered_questions": [], "unsupported_answers": [], "declarations": []}
        ):
            problems.append("The questions have changed")
        elif set(before) - set(plan.form.unanswered_questions):
            problems.append("Answers that were missing are available now")
    else:
        if (plan.form if form else None) != content.form:
            problems.append("The questions, or which of them can be answered, have changed")
        elif plan.answers != content.answers:
            problems.append("Some answers have changed")
    have = {d.kind for d in content.documents}
    known = content.provenance != "inspected"  # Otherwise the real form decides what is needed.
    if known and any(k not in have and get_document(ws, k, job) for k in _useful(form, plan)):
        problems.append("You have approved another document")
    return problems


def _useful(form: FormReport | None, plan: Plan) -> list[str]:
    """A resume is always useful; a letter if it is asked for or that is not known."""
    letter = form is None or "cover_letter" in plan.uploads.values()
    return ["resume", *(["cover_letter"] if letter else [])]


def prepare_kit(ws: CandidateWorkspace, application_id: int) -> ApplicationPackage:
    """Freeze everything known about this application for the candidate. Uses no network."""
    application = ws.get(Application, application_id)
    job, facts = ws.get(Job, application.job_id), ws.facts("verified")
    if not any(f.kind == "contact" for f in facts):
        raise ValueError("Confirm your contact details on the Facts page first")
    package = latest_package(ws, application.id)
    if package and not _needs_renewal(ws, job, package):
        return package
    form = known_form(ws, job, application.id)
    plan = _plan(ws, job, form, facts)
    fields = {kind: name for name, kind in plan.uploads.items()}
    documents = [get_document(ws, k, job, fields.get(k)) for k in _useful(form, plan)]
    return prepare_package(
        ws,
        application.id,
        documents=[d for d in documents if d],
        answers=plan.answers,
        declarations=plan.declarations if form else [],
        form=plan.form if form else None,
    )


# --- Viewing ----------------------------------------------------------------------------


def missing_answers(form: FormReport) -> list[str]:
    """Required questions without an answer, apart from things to agree to."""
    return [q for q in form.unanswered_questions if not is_declaration(q)]


def _questions(content: PackageContent) -> list[KitQuestion]:
    by_field = {a.field: a for a in content.answers}
    demographics = {
        fact_id
        for info in content.candidate_information or []
        if info.demographic
        for fact_id in info.fact_ids
    }

    def demographic(question: str, fact_ids: list[int]) -> bool:
        return is_demographic(question) or bool(demographics.intersection(fact_ids))

    if content.form is None:
        # Whether these are required is unknown, so sensitive ones count as optional.
        return [
            KitQuestion(
                a.question, a.answer, False,
                is_sensitive(a.question) or demographic(a.question, a.fact_ids),
                fact_ids=tuple(a.fact_ids), demographic=demographic(a.question, a.fact_ids),
            )
            for a in content.answers
        ]
    declared = {d.field for d in content.declarations}
    found = []
    for item in content.form.fields:
        if item.kind == "file" or item.name in declared:
            continue
        answer = by_field.get(item.name)
        if answer is None and (is_declaration(item.label) or item.kind == "checkbox"):
            continue
        is_demo = demographic(item.label, answer.fact_ids if answer else [])
        found.append(
            KitQuestion(
                item.label,
                answer.answer if answer else None,
                item.required,
                is_sensitive(item.label) or is_demo,
                answer is not None and answer.source == "ai",
                tuple(answer.fact_ids) if answer else (),
                is_demo,
            )
        )
    return found


def read_kit(ws: CandidateWorkspace, application_id: int) -> Kit | None:
    """The kit as it stands, or None if none was prepared. Changes nothing."""
    application = ws.get(Application, application_id)
    package = latest_package(ws, application.id)
    if package is None:
        return None
    job, content = ws.get(Job, application.job_id), content_of(package)
    form = content.form or FormReport()
    agree = [d.text for d in content.declarations]
    agree += [q for q in form.unanswered_questions if is_declaration(q)]
    information = content.candidate_information or []
    return Kit(
        application=application,
        job=job,
        package=package,
        questions=_questions(content),
        information=information,
        information_gaps=[
            f"{item.label}: {detail}"
            for item in information
            for detail in item.not_recorded
        ],
        information_review=[
            (
                f"{item.label}: the employer-level accomplishment is not tied to a specific role"
                if item.needs_review and item.section == "Accomplishments"
                else f"{item.label}: review this unclassified information"
            )
            for item in information
            if item.needs_review
        ],
        missing=[*missing_answers(form), *form.unsupported_fields],
        declarations=list(dict.fromkeys(agree)),
        documents=content.documents,
        source=content.provenance if content.form else "none",
        duplicates=find_duplicates(ws, job, application).reasons(),
        limits=employer_limits(ws, job, application),
        outdated=_needs_renewal(ws, job, package),
        waiting=[
            f"No {NAMES[k]} is included, because you have not approved one for this job"
            for k in _useful(content.form, _plan(ws, job, content.form, ws.facts("verified")))
            if k not in {d.kind for d in content.documents}
        ],
    )


# --- Exporting --------------------------------------------------------------------------


class ExportNotConfirmed(ValueError):
    """Carries the warnings the candidate must see first."""

    def __init__(self, warnings: list[str]):
        super().__init__("Read the warnings, then confirm the export")
        self.warnings = warnings


def _left_out(
    item: KitQuestion,
    include_optional: bool,
    leave_out_required: bool,
    include_demographic: bool = False,
) -> bool:
    if not item.sensitive or item.answer is None:
        return False
    if item.demographic:
        return not include_demographic
    return leave_out_required if item.required else not include_optional


def _information_included(
    item: ApplicationInformationItem, include_optional: bool, include_demographic: bool
) -> bool:
    return not (
        item.demographic and not include_demographic
        or item.sensitive and not item.demographic and not include_optional
    )


def approved_kit_information(
    ws: CandidateWorkspace, application_id: int
) -> ApprovedKitInformation | None:
    """Return only the current, explicitly exported manual selection."""
    kit = read_kit(ws, application_id)
    if kit is None or kit.outdated:
        return None
    event = kit_approval(ws, kit.package)
    if event is None:
        return None

    def selected(name: str, items: list[_T]) -> tuple[_T, ...]:
        indices = event.detail.get(name)
        if not isinstance(indices, list) or any(
            type(index) is not int or index < 0 or index >= len(items) for index in indices
        ) or len(indices) != len(set(indices)):
            raise ValueError("Invalid manual kit approval record")
        return tuple(items[index] for index in indices)

    answers = selected("answer_indices", kit.questions)
    return ApprovedKitInformation(
        application_id=application_id,
        package_version=kit.package.version,
        package_hash=kit.package.content_hash,
        information=selected("information_indices", kit.information),
        answers=answers,
        documents=tuple(kit.documents),
        missing=tuple(dict.fromkeys([
            *kit.missing,
            *(q.question for q in kit.questions if q.required and q.answer and q not in answers),
        ])),
        information_gaps=tuple(kit.information_gaps),
        information_review=tuple(kit.information_review),
    )


def export_warnings(
    kit: Kit,
    *,
    include_optional: bool = False,
    leave_out_required: bool = False,
    include_demographic: bool = False,
) -> list[str]:
    options = (include_optional, leave_out_required, include_demographic)
    answered = [q for q in kit.questions if q.sensitive and q.answer is not None]
    out = [q.question for q in answered if _left_out(q, *options)]
    included = [q.question for q in answered if not _left_out(q, *options)]
    information_out = [
        item.label for item in kit.information
        if item.demographic and not include_demographic
        or item.sensitive and not item.demographic and not include_optional
    ]
    information_included = [
        item.label for item in kit.information
        if item.sensitive
        and not (
            item.demographic and not include_demographic
            or not item.demographic and not include_optional
        )
    ]
    content = ["your contact details", "your answers", *(d.filename for d in kit.documents)]
    warnings = [
        f"The file is not encrypted. It contains {', '.join(content[:-1])} and {content[-1]}."
    ]
    if included:
        warnings.append(f"It includes sensitive answers: {'; '.join(included)}")
    if out:
        warnings.append(f"These sensitive answers are left out: {'; '.join(out)}")
    if information_included:
        warnings.append(
            "It includes sensitive candidate information: " + "; ".join(information_included)
        )
    if information_out:
        warnings.append(
            "Sensitive candidate information is left out: " + "; ".join(information_out)
        )
    if any(item.demographic for item in kit.information) or any(
        q.demographic and q.answer is not None for q in kit.questions
    ):
        warnings.append(
            "Demographic disclosures are excluded unless you explicitly choose to include them."
        )
    return [*warnings, *kit.duplicates, *kit.limits, *kit.waiting]


_PAGE_NAME = "Application.html"


def _file_names(kit: Kit) -> list[str]:
    """One name per document. Two files with the same name would overwrite each other."""
    names: list[str] = []
    for item in kit.documents:
        name = Path(item.filename).name
        if name.casefold() in {n.casefold() for n in (_PAGE_NAME, *names)}:
            name = f"{item.kind}-{len(names) + 1}-{name}"
        names.append(name)
    return names


def _page(kit: Kit, options: tuple[bool, bool, bool]) -> str:
    def items(texts: list[str]) -> str:
        return "<ul>" + "".join(f"<li>{escape(t)}</li>" for t in texts) + "</ul>"

    rows = []
    for q in kit.questions:
        if q.answer is None:
            text = "<em>Missing: answer this yourself</em>" if q.required else "<em>Left empty</em>"
        elif _left_out(q, *options):
            text = "<em>Sensitive, left out: decide on the form</em>"
        else:
            text = escape(q.answer) + (" <em>(matched by AI, please check)</em>" if q.by_ai else "")
        star = " *" if q.required else ""
        rows.append(f"<tr><th>{escape(q.question)}{star}</th><td>{text}</td></tr>")
    link = kit.link or ""
    shown = escape(link)
    if re.match(r"https?://", link):
        shown = f'<a href="{escape(link)}" rel="noreferrer">{shown}</a>'
    parts = [
        f"<h1>{escape(kit.job.title)}</h1>",
        f"<p>{escape(kit.job.company or 'Employer unknown')}. {shown}</p>",
        f"<p>Kit version {kit.package.version}, prepared "
        f"{kit.package.created_at.astimezone():%Y-%m-%d}. "
        f"{escape(QUESTION_SOURCES[kit.source])}</p>",
        "<p><strong>This generic kit may be incomplete. It does not establish that the "
        "employer's application is complete.</strong></p>",
    ]
    for title, texts in (
        ("Before you apply", [*kit.duplicates, *kit.limits, *kit.waiting]),
        ("Missing: only you can answer these", kit.missing),
        ("Professional information not recorded", kit.information_gaps),
        ("Information to review", kit.information_review),
    ):
        if texts:
            parts.append(f"<h2>{title}</h2>{items(texts)}")
    visible_information = [
        item for item in kit.information if _information_included(item, options[0], options[2])
    ]
    information_rows = "".join(
        f"<tr><th>{escape(item.section)}: {escape(item.label)}</th>"
        f"<td>{escape(item.value)}</td>"
        f"<td>{escape('; '.join(item.applicability))}</td></tr>"
        for item in visible_information
    )
    parts.append(
        "<h2>Copy-ready candidate information</h2><p>Review and adapt these confirmed facts "
        "for the employer's form. This section does not establish that the application is complete."
        " Do not upload this kit as a substitute for the employer's form.</p>"
        f"<table><thead><tr><th>Section and item</th><th>Information</th>"
        f"<th>Applies to</th></tr></thead><tbody>{information_rows}</tbody></table>"
    )
    parts.append(f"<h2>Answers</h2><table>{''.join(rows)}</table><p>* required</p>")
    if kit.declarations:
        parts.append(
            "<h2>Declarations</h2><p>Read these on the form and decide yourself. Nothing has been "
            f"agreed to for you.</p>{items(kit.declarations)}"
        )
    parts.append(f"<h2>Documents</h2>{items(_file_names(kit))}")
    parts.append(
        "<h2>Afterwards</h2><p>Tell CareerPilot what happened: submitted, not submitted, or not "
        "sure. Until then it does not count as submitted.</p>"
    )
    style = (
        "body{font:16px system-ui;max-width:50rem;margin:2rem auto;padding:0 1rem}"
        "th,td{text-align:left;vertical-align:top;padding:.4rem;border-bottom:1px solid #ccc}"
        "th{width:45%}td{white-space:pre-wrap}"
    )
    return (
        "<!doctype html><html lang=en><meta charset=utf-8><title>Application kit</title>"
        f"<style>{style}</style><body>{''.join(parts)}</body></html>"
    )


def _outside_repositories(path: Path) -> Path:
    for folder in path.resolve().parents:
        if (folder / ".git").exists():
            raise ValueError(f"Kits contain personal data and cannot be saved inside {folder}")
    return path


def export_kit(
    ws: CandidateWorkspace,
    application_id: int,
    *,
    confirm: int | None = None,
    include_optional: bool = False,
    leave_out_required: bool = False,
    include_demographic: bool = False,
) -> Path:
    """Write the kit to the candidate's data folder.

    `confirm` must repeat the kit's version, which shows that the warnings were about this kit.
    """
    kit = read_kit(ws, application_id)
    if kit is None:
        raise ValueError("Prepare the kit first")
    if kit.outdated:
        raise ValueError(f"Prepare the kit again first: {'; '.join(kit.outdated)}")
    options = (include_optional, leave_out_required, include_demographic)
    if confirm != kit.package.version:
        raise ExportNotConfirmed(
            export_warnings(
                kit,
                include_optional=include_optional,
                leave_out_required=leave_out_required,
                include_demographic=include_demographic,
            )
        )
    name = re.sub(r"[^\w-]+", "-", f"{kit.job.company or ''} {kit.job.title}")[:60].strip("-")
    folder = ws.documents_dir / "kits"
    path = folder / f"{application_id}-{name}-v{kit.package.version}.zip"
    _outside_repositories(path)
    content = io.BytesIO()
    with zipfile.ZipFile(content, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(_PAGE_NAME, _page(kit, options))
        for name, item in zip(_file_names(kit), kit.documents, strict=True):
            archive.writestr(name, document_bytes(ws, item))
    folder.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.getvalue())
    sensitive = [q for q in kit.questions if q.sensitive and q.answer is not None]
    # Which questions, never the answers.
    record_kit_approval(ws, kit.package, {
        "version": kit.package.version,
        "sensitive_included": [q.question for q in sensitive if not _left_out(q, *options)],
        "sensitive_left_out": [q.question for q in sensitive if _left_out(q, *options)],
        "demographic_included": include_demographic,
        "information_indices": [
            index for index, item in enumerate(kit.information)
            if _information_included(item, include_optional, include_demographic)
        ],
        "answer_indices": [
            index for index, item in enumerate(kit.questions)
            if item.answer is not None and not _left_out(item, *options)
        ],
        "candidate_information_sensitive_included": [
            item.label for item in kit.information
            if item.sensitive and _information_included(item, include_optional, include_demographic)
        ],
    })  # fmt: skip
    return path
