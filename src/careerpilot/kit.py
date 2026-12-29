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

from careerpilot.answers import JobContext, is_declaration, is_sensitive
from careerpilot.automation.documents import get_document
from careerpilot.automation.forms import Plan, document_bytes, plan_answers
from careerpilot.db import Application, ApplicationPackage, Fact, Job, ReadinessRecord
from careerpilot.history import employer_limits, find_duplicates
from careerpilot.packages import (
    NOT_APPROVED,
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

# Asked by most employers. Used when the questions of a form are not known.
_COMMON = [
    "First name", "Last name", "Email", "Phone", "LinkedIn profile", "Location",
    "Current company", "Current job title", "Notice period",
    "Are you authorized to work in the country where this role is located?",
    "Will you now or in the future require visa sponsorship?",
    "What is your expected salary?",
]  # fmt: skip
QUESTION_SOURCES = {
    "inspected": "Read from the real form. It may have changed since.",
    "published": "Prepared from known questions, not from the live form. It may ask for more.",
    "none": "This employer's questions are not known. These are answers that most forms ask for.",
}


@dataclass(frozen=True)
class KitQuestion:
    question: str
    answer: str | None
    required: bool
    sensitive: bool
    by_ai: bool = False


@dataclass(frozen=True)
class Kit:
    application: Application
    job: Job
    package: ApplicationPackage
    questions: list[KitQuestion]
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
        plan = plan_answers(form, facts, context)
        by_name = {f.name: f for f in plan.form.fields}
        for name, kind in plan.uploads.items():
            item, document = by_name[name], get_document(ws, kind, job)
            if item.required and document is None:
                plan.form.unanswered_questions.append(f"{item.label} {NOT_APPROVED}")
            elif item.required and not accepts(item, document.filename):
                plan.form.unanswered_questions.append(f"{item.label} (accepts {item.accept})")
        return plan
    common = [FormField(name=str(n), label=text, kind="text") for n, text in enumerate(_COMMON)]
    return plan_answers(FormReport(fields=common), facts, context)


def _needs_renewal(ws: CandidateWorkspace, job: Job, package: ApplicationPackage) -> list[str]:
    if problems := package_problems(ws, package, job, by_person=True):
        return problems
    content, facts, problems = content_of(package), ws.facts("verified"), []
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
    if content.form is None:
        # Whether these are required is unknown, so sensitive ones count as optional.
        return [
            KitQuestion(a.question, a.answer, False, is_sensitive(a.question))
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
        found.append(
            KitQuestion(
                item.label,
                answer.answer if answer else None,
                item.required,
                is_sensitive(item.label),
                answer is not None and answer.source == "ai",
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
    return Kit(
        application=application,
        job=job,
        package=package,
        questions=_questions(content),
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


def _left_out(item: KitQuestion, include_optional: bool, leave_out_required: bool) -> bool:
    if not item.sensitive or item.answer is None:
        return False
    return leave_out_required if item.required else not include_optional


def export_warnings(
    kit: Kit, *, include_optional: bool = False, leave_out_required: bool = False
) -> list[str]:
    options = (include_optional, leave_out_required)
    answered = [q for q in kit.questions if q.sensitive and q.answer is not None]
    out = [q.question for q in answered if _left_out(q, *options)]
    included = [q.question for q in answered if not _left_out(q, *options)]
    content = ["your contact details", "your answers", *(d.filename for d in kit.documents)]
    warnings = [
        f"The file is not encrypted. It contains {', '.join(content[:-1])} and {content[-1]}."
    ]
    if included:
        warnings.append(f"It includes sensitive answers: {'; '.join(included)}")
    if out:
        warnings.append(f"These sensitive answers are left out: {'; '.join(out)}")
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


def _page(kit: Kit, options: tuple[bool, bool]) -> str:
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
    ]
    for title, texts in (
        ("Before you apply", [*kit.duplicates, *kit.limits, *kit.waiting]),
        ("Missing: only you can answer these", kit.missing),
    ):
        if texts:
            parts.append(f"<h2>{title}</h2>{items(texts)}")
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
) -> Path:
    """Write the kit to the candidate's data folder.

    `confirm` must repeat the kit's version, which shows that the warnings were about this kit.
    """
    kit = read_kit(ws, application_id)
    if kit is None:
        raise ValueError("Prepare the kit first")
    if kit.outdated:
        raise ValueError(f"Prepare the kit again first: {'; '.join(kit.outdated)}")
    options = (include_optional, leave_out_required)
    if confirm != kit.package.version:
        raise ExportNotConfirmed(
            export_warnings(
                kit, include_optional=include_optional, leave_out_required=leave_out_required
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
    ws.audit("candidate", "kit.exported", kit.package, {
        "version": kit.package.version,
        "sensitive_included": [q.question for q in sensitive if not _left_out(q, *options)],
        "sensitive_left_out": [q.question for q in sensitive if _left_out(q, *options)],
    })  # fmt: skip
    ws.session.flush()
    return path
