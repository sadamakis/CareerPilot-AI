"""Tabular views and Excel export."""

from __future__ import annotations

import io

import pandas as pd
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from careerpilot.db import Application, Job
from careerpilot.history import applied_status, submissions
from careerpilot.matching.preferred import preferred
from careerpilot.readiness import METRIC_NAMES, Rate, Readiness, refresh, snapshots
from careerpilot.schemas import EvaluationResult, Importance, Match
from careerpilot.workspace import CandidateWorkspace

JOB_COLUMNS = [
    "ID", "Score", "Professional fit", "Eligibility", "Restrictions", "Evaluation", "Confidence",
    "Recommendation", "Title", "Employer", "Location", "You prefer", "Role type", "Arrangement",
    "Employment", "Salary", "Status", "Source", "Discovered", "Link",
]  # fmt: skip
APPLICATION_COLUMNS = [
    "ID", "Job ID", "Title", "Employer", "Status", "Score", "Submitted", "Confirmation",
    "Resume version", "Cover letter version", "Recruiter", "Interview", "Follow up", "Source",
    "Link", "Notes",
]  # fmt: skip
HISTORY_COLUMNS = [
    "ID", "Employer", "Title", "Location", "Applied on", "Recorded as", "Record", "Outcome",
    "Confirmation", "Note", "Link",
]  # fmt: skip


def format_salary(salary: dict | None) -> str:
    if not salary:
        return ""
    amounts = [a for a in (salary["minimum"], salary["maximum"]) if a]
    text = "–".join(f"{a:,.0f}" for a in dict.fromkeys(amounts))
    period = f"/{salary['period']}" if salary["period"] else ""
    return f"{salary['currency'] or ''} {text}{period}".strip()


def _status(job: Job, applied: dict[int, str]) -> str:
    if job.application:
        return job.application.state
    if job.id in applied:
        return applied[job.id]
    return "new" if job.description_complete else "needs description"


RANKING_OPTIONS = {
    "opportunities": "Best opportunities to pursue",
    "professional_fit": "Highest professional-fit score",
    "adjusted_score": "Highest adjusted score",
}


def restriction_reasons(result: EvaluationResult) -> list[str]:
    return list(dict.fromkeys([*result.eligibility_restrictions, *result.blockers]))


def eligibility_label(result: EvaluationResult) -> str:
    """Existing blockers can be preferences; none proves a confirmed employer restriction."""
    location = result.dimension("location")
    uncertain = any(
        requirement.importance is Importance.MANDATORY
        and requirement.match in (Match.UNCERTAIN, Match.TRANSFERABLE)
        for requirement in result.requirements
    )
    if restriction_reasons(result) or uncertain or location is None or location.score is None:
        return "Needs verification"
    return "No restriction found"


def _descending(value: float | None) -> tuple[bool, float]:
    return value is None, -value if value is not None else 0


def jobs_table(ws: CandidateWorkspace) -> pd.DataFrame:
    rows = []
    jobs = ws.jobs()
    applied = applied_status(ws, jobs)
    wishes = ws.profile.preferences
    results = {
        job.id: EvaluationResult.model_validate(job.evaluation.result)
        for job in jobs if job.evaluation
    }

    def rank(job: Job) -> tuple:
        e, result = job.evaluation, results.get(job.id)
        fit = result.professional_score if result else None
        score = e.score if e else None
        confidence = e.confidence if e else None
        common = (*_descending(confidence), -job.discovered_at.timestamp(), job.id)
        if wishes.job_ranking == "professional_fit":
            return (e is None, *_descending(fit), *common)
        if wishes.job_ranking == "adjusted_score":
            return (e is None, *_descending(score), *_descending(fit), *common)
        category = 1 if result and eligibility_label(result) == "Needs verification" else 0
        return (e is None, category, *_descending(score), *_descending(fit), *common)

    jobs.sort(key=rank)
    for job in jobs:
        e = job.evaluation
        result = results.get(job.id)
        rows.append([
            job.id, e.score if e else None, result.professional_score if result else None,
            eligibility_label(result) if result else "Not assessed",
            "; ".join(restriction_reasons(result)) if result else "",
            "Evaluated" if e else "Not yet evaluated",
            e.confidence if e else None, e.recommendation if e else None, job.title,
            job.company, job.location,
            "; ".join(preferred(job.company, job.description, wishes)) or None,
            e and e.role_type, job.arrangement, job.employment_type,
            format_salary(job.salary), _status(job, applied), job.source,
            job.discovered_at.astimezone().date(), job.url,
        ])  # fmt: skip
    table = pd.DataFrame(rows, columns=JOB_COLUMNS)
    return table


def applications_table(ws: CandidateWorkspace) -> pd.DataFrame:
    rows = []
    for job in ws.jobs():
        if a := job.application:
            rows.append([
                a.id, job.id, job.title, job.company, a.state,
                job.evaluation and job.evaluation.score,
                a.submitted_at and a.submitted_at.astimezone().date(), a.confirmation,
                a.resume_version, a.cover_letter_version, a.recruiter, a.interview_on,
                a.follow_up_on, job.source, job.url, a.notes,
            ])  # fmt: skip
    return pd.DataFrame(rows, columns=APPLICATION_COLUMNS)


def history_table(ws: CandidateWorkspace) -> pd.DataFrame:
    states = {a.id: a.state for a in ws.session.scalars(ws.query(Application))}
    rows = [
        [s.id, s.employer, s.title, s.location, s.submitted_on, s.origin, s.status,
         states.get(s.application_id), s.confirmation, s.note, s.url]
        for s in submissions(ws, include_void=True)
    ]  # fmt: skip
    return pd.DataFrame(rows, columns=HISTORY_COLUMNS)


def readiness_table(ws: CandidateWorkspace, results: dict) -> pd.DataFrame:
    rows = []
    for job in ws.jobs():
        r = results.get(job.id)
        if isinstance(r, Readiness):
            rows.append([
                job.id, r.status.value, "yes" if r.assisted_ready else "no", job.title,
                job.company, job.platform, r.answered_questions,
                r.required_questions, "; ".join(b.text for b in r.blockers),
            ])  # fmt: skip
    columns = ["Job ID", "Readiness", "Ready for you to submit", "Title", "Employer", "Platform",
               "Answered", "Required", "In the way"]  # fmt: skip
    return pd.DataFrame(rows, columns=columns)


def progress_table(ws: CandidateWorkspace) -> pd.DataFrame:
    # Older measurements do not have every figure. That is unknown, not 0%.
    rows = [
        [s.at.replace(tzinfo=None), s.label]
        + [
            Rate.model_validate(s.metrics[name]).share if name in s.metrics else None
            for name in METRIC_NAMES
        ]
        for s in snapshots(ws)
    ]
    names = [f"{name}: share" for name in METRIC_NAMES.values()]
    return pd.DataFrame(rows, columns=["At", "Label", *names])


def export_workbook(ws: CandidateWorkspace) -> bytes:
    jobs, applications = jobs_table(ws), applications_table(ws)
    summary = pd.DataFrame(
        [
            ("Jobs tracked", len(jobs)),
            *((f"Recommended: {k}", v) for k, v in jobs["Recommendation"].value_counts().items()),
            ("Applications", len(applications)),
            *((f"Status: {k}", v) for k, v in applications["Status"].value_counts().items()),
        ],
        columns=["Measure", "Count"],
    )
    return write_workbook(
        {
            "Summary": summary,
            "Jobs": jobs,
            "Applications": applications,
            "History": history_table(ws),
            "Readiness": readiness_table(ws, refresh(ws)),
            "Readiness over time": progress_table(ws),
        }
    )


def write_workbook(tables: dict[str, pd.DataFrame]) -> bytes:
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        for name, table in tables.items():
            clean = table.map(
                lambda v: ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v
            )
            clean.to_excel(writer, sheet_name=name, index=False)
            sheet = writer.sheets[name]
            sheet.freeze_panes = "A2"
            sheet.auto_filter.ref = sheet.dimensions
            for cell in sheet[1]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="1F4E78")
                cell.alignment = Alignment(vertical="center")
            for index, column in enumerate(clean.columns, start=1):
                longest = max([len(str(column)), *(len(str(v)) for v in clean[column])])
                sheet.column_dimensions[get_column_letter(index)].width = min(longest + 2, 50)
            for row in sheet.iter_rows(min_row=2):
                for cell in row:
                    if (
                        isinstance(cell.value, float)
                        and "share" in str(sheet.cell(1, cell.column).value).lower()
                    ):
                        cell.number_format = "0.0%"
                    # Employer-supplied text such as "=HYPERLINK(...)" must never run.
                    if cell.data_type == "f":
                        cell.data_type = "s"
    return buffer.getvalue()
