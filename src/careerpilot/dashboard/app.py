"""Streamlit dashboard. Presentation only: every action goes through the shared services."""

from __future__ import annotations

from datetime import date

import streamlit as st
from sqlalchemy.exc import SQLAlchemyError

from careerpilot import modes
from careerpilot.ai import approve, describe_fact, pending, reject
from careerpilot.answers import is_demographic, load_categories, needs_country
from careerpilot.approvals import approval_problem, approved_until
from careerpilot.attempts import attempts
from careerpilot.daily import AlreadyRunning
from careerpilot.dashboard.add_jobs import add_page
from careerpilot.dashboard.additional import additional_page
from careerpilot.dashboard.common import open_page, plain, readable, saving, status_name
from careerpilot.dashboard.data import data_page, restore_section
from careerpilot.dashboard.discovery import discovery_controls, show_evaluation_failures
from careerpilot.dashboard.facts import facts_page
from careerpilot.dashboard.preferences import preferences_page
from careerpilot.dashboard.resumes import new_candidate_page, resume_page
from careerpilot.dashboard.start import start_page
from careerpilot.dashboard.tailoring import letter_section, resume_section
from careerpilot.db import Application, AuditEvent, Candidate, Document, Job, open_database
from careerpilot.discovery import evaluate_remaining_jobs, possible_duplicate_jobs
from careerpilot.followup import (
    KINDS,
    accept,
    add_message,
    assign,
    dismiss,
    draft_follow_up,
    due_follow_ups,
    messages,
    set_follow_up,
    suggested_changes,
)
from careerpilot.history import (
    confirm_distinct,
    describe,
    find_duplicates,
    import_history,
    record_external,
)
from careerpilot.kit import QUESTION_SOURCES, export_kit, export_warnings, prepare_kit, read_kit
from careerpilot.matching.config import load_scoring
from careerpilot.matching.preferred import preferred
from careerpilot.packages import content_of, latest_package, package_problems
from careerpilot.places import countries_in
from careerpilot.readiness import (
    METRIC_NAMES,
    measure,
    open_questions,
    read_published_forms,
    record_snapshot,
    refresh,
)
from careerpilot.reporting import (
    RANKING_OPTIONS,
    applications_table,
    eligibility_label,
    export_workbook,
    format_salary,
    history_table,
    jobs_table,
    progress_table,
    readiness_table,
    restriction_reasons,
)
from careerpilot.resume import profile_from_yaml, profile_to_yaml
from careerpilot.routes import (
    confirm_invitation,
    confirmed_invitation,
    draft_email,
    find_invitations,
)
from careerpilot.safety import (
    emergency_stop,
    lift_emergency_stop,
    pause,
    pause_reason,
    resume,
    stop_everything,
)
from careerpilot.schemas import (
    ApplicationAnswer,
    Availability,
    CandidateProfile,
    EmployerRecord,
    EvaluationResult,
    Match,
    Residence,
    SalaryExpectation,
    WorkAuthorization,
)
from careerpilot.services import evaluate_jobs
from careerpilot.settings import load_settings
from careerpilot.sites import matrix
from careerpilot.sources.http import make_client
from careerpilot.workflow import (
    CANDIDATE,
    awaiting_approval,
    move,
    next_states,
    request_authorization,
    shortlist,
    void_submission,
    waiting_handoffs,
    withdraw_approval,
)
from careerpilot.workflow import approve as approve_application
from careerpilot.workspace import CandidateWorkspace, list_candidates, stored_name

# Later, the documents have been sent.
DOCUMENTS_MATTER = (
    "shortlisted", "exception", "authorized", "failed", "needs_verification", "handed_over",
)  # fmt: skip
NEEDS_ATTENTION = ["exception", "failed", "submission_unknown", "needs_verification"]
HANDOFF_LABELS = {
    "submitted": "I submitted it",
    "submission_unknown": "I am not sure it went through",
    "shortlisted": "I did not submit it, and release it",
    "withdrawn": "I no longer want this",
}
UNCERTAIN_LABELS = {"submitted": "It arrived", "exception": "It did not arrive"}
NEW_CANDIDATE = "+new"  # Not a valid slug, so it cannot collide.

MATCH_LABELS = {
    Match.MET: ":green[Met]",
    Match.TRANSFERABLE: ":blue[Transferable]",
    Match.UNCERTAIN: ":orange[Uncertain]",
    Match.MISSING: ":red[Missing]",
}


@st.cache_resource
def database(url: str):
    return open_database(url)


PROFILE_HELP = """
Change only the part after the colon, and keep the spaces at the start of each line. Put lists in
square brackets, with commas between the items. `null` or `[]` means that you have no preference.
After saving, a list is shown with one item per line, each starting with a dash. To add an item,
copy such a line and change it. To remove one, delete its line.

| Setting | What it is for | Example |
|---|---|---|
| `target_titles` | Jobs you want | `[Analytics Manager, Data Manager]` |
| `excluded_title_keywords` | Refuse jobs with these words in the title | `[intern, sales]` |
| `minimum_level`, `maximum_level` | How senior. One of: LEVELS | `manager` |
| `requires_people_leadership` | `true` refuses jobs without a team to lead | `false` |
| `minimum` under `compensation` | Lowest pay, without commas | `95000` |
| `locations` | Places for hybrid or on-site work | `[Tampa, Florida, FL]` |
| `remote_regions` | Where you may work remotely, in all spellings | `[United States, US, USA]` |
| `arrangements` | Any of: remote, hybrid, onsite | `[remote, hybrid]` |
| `employment_types` | permanent, contract, temporary, part_time, internship | `[permanent]` |
| `excluded_companies` | Employers you do not want | `[Example Corp]` |
| `people_managed` in a job | Size of the team you led; `0` for none | `4` |
| `years` in a skill | Years of experience | `8` |
"""


def profile_editor(session, settings, ws: CandidateWorkspace | None) -> None:
    """Everything as text, for settings that have no form."""
    owner = ws.candidate.id if ws else "new"
    with st.expander("What can I change here, and how?"):
        st.markdown(PROFILE_HELP.replace("LEVELS", ", ".join(load_scoring().levels)))
    edited = st.text_area(
        "Profile",
        profile_to_yaml(ws.profile_file()) if ws else "",
        height=520,
        key=f"profile-{owner}",
    )
    confirm = st.checkbox(
        "Every fact above is true and may be used in my applications", key=f"true-{owner}"
    )
    if st.button("Save profile", type="primary", disabled=not edited.strip()):
        with saving(session, "Profile saved and jobs re-scored."):
            data = profile_from_yaml(edited)
            if ws and data.slug != ws.candidate.slug:
                raise ValueError("The first line, slug, cannot be changed here")
            if ws is None and any(c.slug == data.slug for c in list_candidates(session)):
                raise ValueError(f"A candidate with the slug {data.slug!r} already exists")
            saved = CandidateWorkspace.import_profile(
                session, data, settings, confirm_facts=confirm, complete=ws is not None
            )
            evaluate_jobs(saved)
            if ws is None:
                st.session_state["open_candidate"] = data.slug


def show_evaluation(result: EvaluationResult) -> None:
    fit, eligibility = st.columns(2)
    fit.metric(
        "Professional-fit score",
        f"{result.professional_score:g}"
        if result.professional_score is not None else "Not available",
    )
    eligibility.metric("Application eligibility", eligibility_label(result))
    st.caption("This assessment does not confirm eligibility or work authorization.")
    if restrictions := restriction_reasons(result):
        st.subheader("Application restrictions")
        for restriction in restrictions:
            st.warning(plain(restriction))
    if result.score_adjustments:
        st.caption("Applied adjustments: " + " ".join(result.score_adjustments))
    for blocker in result.blockers:
        st.error(plain(blocker))
    left, right = st.columns(2)
    with left:
        st.markdown("**Why it fits**")
        for item in result.strengths or ["Nothing stands out yet."]:
            st.markdown(f"- {plain(item)}")
    with right:
        st.markdown("**Gaps**")
        for item in result.gaps or ["No material gaps found."]:
            st.markdown(f"- {plain(item)}")
    st.markdown(f"**Role type:** {readable(result.role_type)}")
    for item in result.role_evidence:
        st.caption(plain(item))
    with st.expander(f"Requirements ({len(result.requirements)})"):
        for r in result.requirements:
            st.markdown(f"{MATCH_LABELS[r.match]} · {r.importance.capitalize()} · {plain(r.text)}")
            st.caption(plain(r.reason))
    with st.expander("How the score was calculated"):
        st.dataframe(
            [
                {
                    "Dimension": readable(d.name),
                    "Weight": d.weight,
                    "Effective": f"{d.effective_percent:g}%"
                    if d.effective_percent is not None
                    else None,
                    "Score": None if d.score is None else round(d.score * 100),
                    "Reason": d.reason,
                }
                for d in result.dimensions
            ],
            hide_index=True,
        )


def show_job(ws: CandidateWorkspace, job: Job) -> None:
    st.subheader(job.title)
    details = [job.company, job.location, readable(job.arrangement), readable(job.employment_type)]
    st.write(plain(" · ".join(filter(None, [*details, format_salary(job.salary)]))))
    preference_check = job.source_metadata.get("careerpilot_preference_check")
    if (
        isinstance(preference_check, dict)
        and preference_check.get("status") == "needs_verification"
    ):
        st.info("At discovery, this job needed verification: " + plain(
            "; ".join(str(reason) for reason in preference_check.get("reasons", []))
        ))
    buttons = st.columns(3)
    if job.url and job.url.startswith(("https://", "http://")):
        buttons[0].link_button("Open posting", job.url)
    if job.application is None:
        if buttons[1].button("Shortlist", type="primary"):
            with saving(ws.session, "Added to applications."):
                shortlist(ws, job.id)
    else:
        buttons[1].write(f"Status: {status_name(job.application.state)}")
        if job.application.state == "shortlisted" and buttons[2].button("Prepare the application"):
            st.session_state[f"application-{ws.candidate.id}"] = job.application.id
            open_page("Applications")

    if job.application is None:
        for reason in find_duplicates(ws, job).reasons():
            st.warning(plain(reason))
        for other in possible_duplicate_jobs(ws, job):
            st.warning(plain(f"Possible duplicate posting: {other.title} ({other.source})"))

    if wishes := preferred(job.company, job.description, ws.profile.preferences):
        st.info(plain(f"You prefer this {', '.join(wishes)}"))
    if job.evaluation:
        a, b, c = st.columns(3)
        a.metric("Score", f"{job.evaluation.score:g}")
        b.metric("Confidence", f"{job.evaluation.confidence:.0%}")
        c.metric("Recommendation", readable(job.evaluation.recommendation))
        st.caption("Score is the adjusted application score.")
        st.caption(f"Assessed {job.evaluation.created_at.astimezone():%Y-%m-%d %H:%M:%S}")
        show_evaluation(EvaluationResult.model_validate(job.evaluation.result))
        if st.button("Recalculate match", key=f"recalculate-{ws.candidate.id}-{job.id}"):
            with saving(ws.session, "Match recalculated."):
                evaluate_jobs(ws, [job])
    elif job.description_complete and st.button(
        "Assess job", key=f"assess-{ws.candidate.id}-{job.id}"
    ):
        with saving(ws.session, "Job assessed."):
            evaluate_jobs(ws, [job])

    with st.expander("Description", expanded=not job.description_complete):
        if job.description_complete:
            st.text(job.description)
        else:
            st.warning(
                "Only a link or snippet is available. Paste the full description to score it."
            )
            with st.form(f"complete-{job.id}"):
                title = st.text_input("Title", job.title)
                company = st.text_input("Employer", job.company or "")
                location = st.text_input("Location", job.location or "")
                apply_url = st.text_input("Employer application link", job.apply_url or "")
                description = st.text_area("Description", job.description, height=300)
                if st.form_submit_button("Save and score"):
                    with saving(ws.session, "Description saved."):
                        if not description.strip():
                            raise ValueError("Paste the job description first")
                        ws.complete_lead(
                            job.id,
                            description=description,
                            title=title,
                            company=company,
                            location=location,
                            apply_url=apply_url,
                        )
                        evaluate_jobs(ws, [job])


def in_plain_words(table):
    """The same table, with the words the pages use."""
    names = {"Status": status_name, "Recommendation": readable, "Role type": readable,
             "Arrangement": readable, "Employment": readable}  # fmt: skip
    changed = {
        column: table[column].map(name, na_action="ignore")
        for column, name in names.items()
        if column in table
    }
    return table.assign(**changed)


def jobs_page(ws: CandidateWorkspace) -> None:
    discovery_controls(ws)
    owner = ws.candidate.id
    result_key = f"remaining-evaluation-{owner}"
    if st.button("Evaluate remaining jobs", key=f"evaluate-remaining-{owner}"):
        st.session_state.pop(result_key, None)
        try:
            with st.spinner("Evaluating remaining jobs"):
                st.session_state[result_key] = evaluate_remaining_jobs(ws)
        except AlreadyRunning:
            st.error("Another discovery or evaluation is running for this candidate.")
        except (ValueError, SQLAlchemyError):
            ws.session.rollback()
            st.error(
                "Could not load remaining jobs. Check the database and settings before retrying."
            )
    if summary := st.session_state.get(result_key):
        st.write(
            f"Evaluated: {summary.evaluated} · Failed: {summary.failed} · "
            f"Incomplete descriptions: {summary.incomplete} · Remaining: {summary.waiting}"
        )
        if summary.error:
            st.error(summary.error)
        show_evaluation_failures(summary)
    selected = st.selectbox(
        "Rank jobs by", list(RANKING_OPTIONS),
        index=list(RANKING_OPTIONS).index(ws.profile.preferences.job_ranking),
        format_func=RANKING_OPTIONS.get, key=f"ranking-{owner}",
    )
    if selected != ws.profile.preferences.job_ranking:
        with saving(ws.session, "Job ranking saved."):
            data = ws.profile.model_dump(mode="json")
            data["preferences"]["job_ranking"] = selected
            ws.candidate.profile = CandidateProfile.model_validate(data).model_dump(mode="json")
            ws.audit("candidate", "jobs.ranking_saved")
    table = jobs_table(ws)
    if table.empty:
        st.info("No jobs yet. Open Add a job to enter the first one.")
        return
    a, b, c, d = st.columns([3, 2, 2, 2])
    search = a.text_input("Search title, employer or location", key=f"search-{owner}")
    recommendations = b.multiselect(
        "Recommendation",
        sorted(table["Recommendation"].dropna().unique()),
        format_func=readable,
        key=f"recommendation-{owner}",
    )
    statuses = c.multiselect(
        "Status", sorted(table["Status"].unique()), format_func=status_name, key=f"status-{owner}"
    )
    minimum = d.slider("Minimum score", 0, 100, 0, step=5, key=f"minimum-{owner}")
    only = table["You prefer"].notna().any() and st.toggle(
        "Only employers and industries I prefer", key=f"preferred-{owner}"
    )
    evaluations = st.multiselect(
        "Evaluation status", sorted(table["Evaluation"].unique()), key=f"evaluation-filter-{owner}"
    )
    eligibility = st.multiselect(
        "Application eligibility", sorted(table["Eligibility"].unique()),
        key=f"eligibility-filter-{owner}",
    )
    strong = st.toggle("Only strong professional-fit matches", key=f"strong-fit-{owner}")
    shown = table[
        (table["Score"].notna() & (table["Score"] >= minimum))
        | (table["Score"].isna() & (minimum == 0))
    ]
    if only:
        shown = shown[shown["You prefer"].notna()]
    if search:
        text = shown[["Title", "Employer", "Location"]].fillna("").agg(" ".join, axis=1)
        shown = shown[text.str.contains(search, case=False, regex=False)]
    if recommendations:
        shown = shown[shown["Recommendation"].isin(recommendations)]
    if statuses:
        shown = shown[shown["Status"].isin(statuses)]
    if evaluations:
        shown = shown[shown["Evaluation"].isin(evaluations)]
    if eligibility:
        shown = shown[shown["Eligibility"].isin(eligibility)]
    if strong:
        threshold = load_scoring(ws.profile.scoring).recommendation.strong
        shown = shown[shown["Professional fit"] >= threshold]
    st.caption(
        "Eligibility needs review when restrictions or relevant unknowns are found. "
        "No restriction found is not confirmation of eligibility."
    )
    st.caption(f"{len(shown)} of {len(table)} jobs. Select a row to see the details.")
    shown = shown.reset_index(drop=True)
    event = st.dataframe(
        in_plain_words(shown),
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key=f"jobs-{owner}",
        column_config={
            "Link": st.column_config.LinkColumn(display_text="Open"),
            "Confidence": st.column_config.NumberColumn(format="percent"),
            "Score": st.column_config.NumberColumn("Adjusted score"),
        },
    )
    rows = event.selection.rows
    if rows and rows[0] < len(shown):
        st.divider()
        show_job(ws, ws.get(Job, int(shown.loc[rows[0], "ID"])))


def show_kit(ws: CandidateWorkspace, application: Application) -> None:
    """Everything needed to submit it by hand. Nothing here changes the application's status."""
    st.subheader("Apply yourself")
    kit = read_kit(ws, application.id)
    for reason in kit.outdated if kit else ():
        st.warning(f"Prepare the kit again: {plain(reason)}")
    label = "Prepare the kit again" if kit else "Prepare a kit"
    if (kit is None or kit.outdated) and st.button(label):
        with saving(ws.session, "Kit prepared. Nothing has been submitted."):
            prepare_kit(ws, application.id)
    if kit is None or kit.outdated:
        return
    st.caption(f"Version {kit.package.version}. {QUESTION_SOURCES[kit.source]}")
    st.warning(
        "This generic kit may be incomplete. It does not establish that the employer's application "
        "is complete. Do not upload this kit as a substitute for the employer's form."
    )
    if kit.link and kit.link.startswith(("https://", "http://")):
        st.link_button("Open the application page", kit.link)
        st.caption("Opening it does not record anything. Say below what happened.")
    for title, texts in (
        ("Only you can answer these", kit.missing),
        ("Professional information not recorded", kit.information_gaps),
        ("Information to review", kit.information_review),
        ("Read and decide yourself on the form", kit.declarations),
        ("Before you apply", [*kit.duplicates, *kit.limits, *kit.waiting]),
    ):
        if texts:
            st.markdown(f"**{title}**\n" + "\n".join(f"- {plain(t)}" for t in texts))
    with st.expander("Copy-ready professional and application information"):
        st.caption(
            "Confirmed information for you to review and copy into employer forms. It is not "
            "submitted by CareerPilot."
        )
        show_demographic = st.checkbox(
            "Show my saved demographic disclosures for review",
            key=f"show-demographic-{application.id}",
        )
        st.dataframe(
            [
                {
                    "Section": item.section,
                    "Information": item.label,
                    "Details": item.value,
                    "Applies to": "; ".join(item.applicability),
                    "Review needed": item.needs_review,
                    "Supporting My Facts IDs": ", ".join(map(str, item.fact_ids)),
                }
                for item in kit.information
                if show_demographic or not item.demographic
            ],
            hide_index=True,
        )
    with st.expander(f"Answers ({sum(q.answer is not None for q in kit.questions)})"):
        st.dataframe(
            [
                {
                    "Question": q.question,
                    "Answer": q.answer if show_demographic or not q.demographic else "[hidden]",
                    "Required": q.required,
                    "Sensitive": q.sensitive,
                    "Matched by AI": q.by_ai,
                    "Supporting My Facts IDs": ", ".join(map(str, q.fact_ids)),
                }
                for q in kit.questions
            ],
            hide_index=True,
        )
    with st.expander("Save the kit as a file"):
        extra = st.checkbox(
            "Include other sensitive candidate information and optional sensitive answers",
            key=f"extra-{application.id}",
        )
        less = st.checkbox(
            "Also leave out sensitive answers the form requires", key=f"less-{application.id}"
        )
        demographic = st.checkbox(
            "Include my explicitly saved demographic disclosures",
            key=f"demographic-{application.id}",
        )
        for text in export_warnings(
            kit,
            include_optional=extra,
            leave_out_required=less,
            include_demographic=demographic,
        ):
            st.warning(plain(text))
        read = st.checkbox(
            "I reviewed this information and approve this kit for my manual use",
            key=f"read-{kit.package.id}-{extra}-{less}-{demographic}",
        )
        if st.button("Save to my data folder", disabled=not read):
            with saving(ws.session, "Kit saved."):
                path = export_kit(
                    ws, application.id, confirm=kit.package.version, include_optional=extra,
                    leave_out_required=less, include_demographic=demographic,
                )  # fmt: skip
                st.session_state[f"saved-kit-{kit.package.id}"] = str(path)
        if saved := st.session_state.get(f"saved-kit-{kit.package.id}"):
            st.code(saved, language=None)

    confirmed = confirmed_invitation(ws, kit.job, application)
    for number, invitation in enumerate(find_invitations(kit.job.description)):
        st.markdown(f"**The posting may invite applications by email:** {plain(invitation.quote)}")
        if invitation != confirmed:
            if st.button("Yes, it does", key=f"invite-{application.id}-{number}"):
                with saving(ws.session, "Noted for this position only."):
                    confirm_invitation(ws, application.id, invitation.quote)
            continue
        draft = draft_email(ws, application.id)
        with st.expander("Email draft. You send it yourself."):
            st.code(f"To: {draft.to}\nSubject: {draft.subject}\n\n{draft.body}", language=None)
            st.caption(f"Attach: {', '.join(draft.attachments)}")
        if st.button("No, it does not", key=f"uninvite-{application.id}-{number}"):
            with saving(ws.session, "Withdrawn."):
                confirm_invitation(ws, application.id, invitation.quote, confirmed=False)


def approval_section(ws: CandidateWorkspace, application: Application) -> None:
    package = latest_package(ws, application.id)
    if application.state == "authorized":
        job, until = ws.get(Job, application.job_id), approved_until(ws, application)
        ended = approval_problem(ws, application, job, package)
        if problems := [ended] if ended else package_problems(ws, package, job):
            st.warning(
                plain(f"Not approved any more, so it will not be sent: {'; '.join(problems)}")
            )
        elif until:
            st.success(f"You approved this. Valid until {until.astimezone():%Y-%m-%d %H:%M}.")
        if st.button("Withdraw my approval"):
            with saving(ws.session, "Approval withdrawn."):
                withdraw_approval(ws, application.id)
    if package is None or application.id not in {a.id for a in awaiting_approval(ws)}:
        return
    content = content_of(package)
    st.subheader("Approve this application")
    st.write(f"CareerPilot would send version {package.version} to:")
    st.code(content.application_url, language=None)
    st.dataframe(
        [{"Question": a.question, "Answer": a.answer} for a in content.answers], hide_index=True
    )
    if content.documents:
        st.markdown("**Documents**")
    for item in content.documents:
        path = ws.file_of(ws.get(Document, item.document_id))
        if path.is_file():
            st.download_button(
                f"Read {plain(item.filename)}", path.read_bytes(), item.filename,
                key=f"read-{package.id}-{item.document_id}",
            )  # fmt: skip
        else:
            st.error(f"{plain(item.filename)} is missing")
    if content.declarations:
        st.markdown(
            "**You agree to**\n" + "\n".join(f"- {plain(d.text)}" for d in content.declarations)
        )
    st.caption(
        "Valid for one submission within 24 hours. It ends at once if the answers, documents, "
        "destination or your rules change."
    )
    read = st.checkbox("I have read this application", key=f"approve-{package.id}")
    if st.button("Approve this application", type="primary", disabled=not read):
        with saving(ws.session, "Approved. The next run submits it."):
            approve_application(ws, application.id, package.version)


def applications_page(ws: CandidateWorkspace) -> None:
    table = applications_table(ws)
    if table.empty:
        st.info("Nothing here yet. Open Jobs, choose one and click Shortlist.")
        return
    late = {a.id for a in waiting_handoffs(ws)}
    late |= {a.id for a in awaiting_approval(ws)}
    attention = table["Status"].isin(NEEDS_ATTENTION) | table["ID"].isin(late)
    waiting = int(attention.sum())
    a, b, c = st.columns(3)
    a.metric("Applications", len(table))
    b.metric("Submitted", int(table["Submitted"].notna().sum()))
    c.metric("Need your attention", waiting)
    only_waiting = st.toggle(
        "Only show applications that need attention", key=f"waiting-{ws.candidate.id}"
    )
    if only_waiting:
        table = table[attention]
    st.dataframe(
        in_plain_words(table),
        hide_index=True,
        column_config={"Link": st.column_config.LinkColumn(display_text="Open")},
    )
    if table.empty:
        return
    labels = {
        int(r["ID"]): f"{r['Title']} ({r['Employer'] or 'unknown'})" for _, r in table.iterrows()
    }
    chosen = st.selectbox(
        "Application", list(labels), format_func=labels.get, key=f"application-{ws.candidate.id}"
    )
    application = ws.get(Application, chosen)
    st.write(f"Status: **{status_name(application.state)}**")

    supervised = ws.profile.authorization.mode == "supervised"
    # Once approved, the approval itself is shown below, because it can end at any time.
    # After the candidate has taken over or it was sent, the rules for the agent no longer matter.
    relevant = application.state in (
        *("shortlisted", "exception", "authorized", "failed"),
        *("needs_verification", "submission_unknown"),
    )
    if application.decision and relevant and not (supervised and application.state == "authorized"):
        for reason in application.decision["reasons"]:
            st.markdown(f"- {plain(reason)}")
    if application.state == "needs_verification":
        st.info(
            "Everything is filled in and approved except a check that only a person can do. Run "
            f"`careerpilot run {ws.candidate.slug} --attended` to complete it."
        )
    if application.state == "handed_over":
        st.info(
            "You are dealing with this application, so CareerPilot leaves it alone. It does not "
            "count as submitted until you say so."
        )
        if application in waiting_handoffs(ws):
            st.warning("You took this over some days ago. What happened?")
    automatic = ws.profile.authorization.mode != "off"
    waiting_for_rules = automatic and application.state in ("shortlisted", "exception")
    if waiting_for_rules and st.button("May CareerPilot send this?"):
        with saving(ws.session, "The rules have been checked."):
            request_authorization(ws, application.id)

    duplicates = find_duplicates(ws, ws.get(Job, application.job_id), application)
    if application.state in ("shortlisted", "exception"):
        for submission in duplicates.possible:
            st.warning(f"Possible duplicate of: {plain(describe(submission))}")
            if st.button("This is a different position", key=f"distinct-{submission.id}"):
                with saving(ws.session, "Marked as a different position."):
                    confirm_distinct(ws, application.id, submission.id)

    if tried := attempts(ws, application.id):
        with st.expander(f"Attempts ({len(tried)})"):
            st.dataframe(
                [
                    {
                        "Attempt": a.number,
                        "Started": a.started_at.astimezone(),
                        "Finished": a.finished_at and a.finished_at.astimezone(),
                        "Result": readable(a.outcome),
                        "Last step": readable(a.step),
                        "Problem": readable(a.failure),
                        "Detail": a.detail,
                        "Confirmation": a.confirmation,
                    }
                    for a in tried
                ],
                hide_index=True,
            )

        for a in tried:
            name = stored_name(a.context.get("screenshot") or "none")
            picture = ws.documents_dir / "attempts" / name
            if picture.is_file():
                with st.expander(f"Completed form, attempt {a.number}"):
                    st.image(str(picture))

    if package := latest_package(ws, application.id):
        content = content_of(package)
        demographic_ids = {
            fact_id
            for info in content.candidate_information or []
            if info.demographic
            for fact_id in info.fact_ids
        }
        title = f"What CareerPilot prepared, version {package.version}"
        if automatic:
            title += " (approved)" if package.authorized_at else " (not approved)"
        with st.expander(title):
            for item in content.documents:
                st.markdown(f"- **{readable(item.kind)}:** {plain(item.filename)}")
            for answer in content.answers:
                source = (
                    f" · Supporting My Facts IDs: {', '.join(map(str, answer.fact_ids))}"
                    if answer.fact_ids else ""
                )
                value = (
                    "[hidden: review in the application kit]"
                    if (
                        is_demographic(answer.question)
                        or demographic_ids.intersection(answer.fact_ids)
                    )
                    else answer.answer
                )
                st.markdown(
                    f"- **{plain(answer.question)}** {plain(value)}{plain(source)}"
                )
            for declaration in content.declarations:
                word = "Accepted" if package.authorized_at else "Not yet accepted"
                st.markdown(f"- **{word}:** {plain(declaration.text)}")

    if supervised:
        approval_section(ws, application)
    if application.state in DOCUMENTS_MATTER:
        resume_section(ws, ws.get(Job, application.job_id))
        letter_section(ws, ws.get(Job, application.job_id))
    if "handed_over" in (application.state, *next_states(application)):
        show_kit(ws, application)

    options = next_states(application)
    if options:
        st.subheader("Say what happened" if application.state == "handed_over" else "Status")
        labels = {"handed_over": HANDOFF_LABELS, "submission_unknown": UNCERTAIN_LABELS}
        labels = labels.get(application.state, {})
        labels = {"handed_over": "Handed over: I will submit it myself", **labels}
        with st.form(f"move-{application.id}-{application.state}"):
            target = st.selectbox(
                "Change status to",
                options,
                index=None,  # Nothing is preselected, so a stray click records nothing.
                placeholder="Choose what happened",
                format_func=lambda s: labels.get(s, status_name(s)),
            )
            sent_on = st.date_input(
                "Date you sent it, if you did (empty means today)", None, max_value=date.today()
            )
            note = st.text_input("Note or confirmation number")
            if st.form_submit_button("Update status"):
                with saving(ws.session, "Status updated."):
                    if target is None:
                        raise ValueError("Choose what happened first")
                    move(ws, application.id, target, CANDIDATE, note or None, sent_on)
    with st.form(f"details-{application.id}"):
        recruiter = st.text_input("Recruiter", application.recruiter or "")
        interview = st.date_input("Interview", application.interview_on)
        follow_up = st.date_input("Follow up", application.follow_up_on)
        resume = st.text_input("Resume version", application.resume_version or "")
        letter = st.text_input("Cover letter version", application.cover_letter_version or "")
        notes = st.text_area("Notes", application.notes or "")
        if st.form_submit_button("Save details"):
            with saving(ws.session, "Details saved."):
                application.recruiter = recruiter or None
                application.interview_on = interview
                application.follow_up_on = follow_up
                application.resume_version = resume or None
                application.cover_letter_version = letter or None
                application.notes = notes or None
                ws.audit(CANDIDATE, "application.details_updated", application)


def history_page(ws: CandidateWorkspace) -> None:
    st.caption(
        "Everything you have applied to, including outside CareerPilot. CareerPilot never "
        "automatically applies again to a position listed here, whatever its outcome."
    )
    table = history_table(ws)
    if table.empty:
        st.info("No applications recorded yet.")
    else:
        st.dataframe(
            table,
            hide_index=True,
            column_config={"Link": st.column_config.LinkColumn(display_text="Open")},
        )

    st.subheader("Record an application")
    with st.form(f"external-{ws.candidate.id}"):
        left, right = st.columns(2)
        employer = left.text_input("Employer")
        title = right.text_input("Title")
        location = left.text_input("Location")
        requisition = right.text_input("Job or requisition ID")
        url = left.text_input("Link to the job")
        applied_on = right.date_input("Applied on", None, max_value=date.today())
        note = st.text_input("Note")
        if st.form_submit_button("Record"):
            with saving(ws.session, "Application recorded."):
                _, created = record_external(
                    ws,
                    employer=employer,
                    title=title,
                    location=location,
                    url=url,
                    requisition_id=requisition,
                    submitted_on=applied_on,
                    note=note,
                )
                if not created:
                    raise ValueError("This application is already recorded")

    st.subheader("Import a list")
    st.caption(
        "A .csv or .xlsx file with Employer and Title columns, or a Link column. Optional: "
        "Location, Requisition ID, Date applied and Status."
    )
    upload = st.file_uploader("File", type=["csv", "xlsx"], key=f"history-{ws.candidate.id}")
    if upload and st.button("Import"):
        try:
            report = import_history(ws, upload.name, upload.getvalue())
        except ValueError as error:
            ws.session.rollback()
            st.error(str(error))
        else:
            ws.session.commit()
            st.success(f"{report.added} recorded, {report.known} already known.")
            for problem in report.problems:
                st.warning(plain(problem))

    editable = table[(table["Recorded as"] != "agent") & (table["Record"] != "void")]
    if not editable.empty:
        st.subheader("Correct a mistake")
        labels = {
            int(row["ID"]): f"{row['Title'] or row['Link']} ({row['Employer'] or 'unknown'})"
            for _, row in editable.iterrows()
        }
        with st.form(f"void-{ws.candidate.id}"):
            chosen = st.selectbox("Entry", list(labels), format_func=labels.get)
            reason = st.text_input("Why is it wrong?")
            st.caption("The entry stays visible as void and no longer blocks applications.")
            if st.form_submit_button("I never sent this application"):
                with saving(ws.session, "Entry voided."):
                    void_submission(ws, chosen, reason)


def readiness_page(ws: CandidateWorkspace) -> None:
    results = refresh(ws)
    metrics = measure(ws, results)
    record_snapshot(ws, metrics)
    ws.session.commit()
    st.caption(
        "How many suitable applications could be submitted without help. Anything unknown counts "
        "as not ready."
    )
    for row in range(0, len(METRIC_NAMES), 3):
        names = list(METRIC_NAMES.items())[row : row + 3]
        for column, (name, title) in zip(st.columns(3), names, strict=False):
            rate = getattr(metrics, name)
            value = "n/a" if rate.share is None else f"{rate.share:.0%}"
            column.metric(title, value, help=f"{rate.count} of {rate.total}")

    offline = modes.current() is modes.Mode.OFFLINE
    if st.button("Read published questions of eligible jobs", disabled=offline):
        with st.spinner("Reading"), make_client() as client:
            count = read_published_forms(ws, client, 25)
        ws.session.commit()
        st.session_state["flash"] = f"{count} forms read."
        st.rerun()

    if metrics.blockers:
        st.subheader("What is in the way")
        st.dataframe(
            [{"Reason": k, "Applications": v} for k, v in metrics.blockers.items()], hide_index=True
        )
    with st.expander("What each platform lets software do"):
        st.markdown(matrix())
    table = readiness_table(ws, results)
    st.subheader("Applications")
    if table.empty:
        st.info("No eligible applications yet.")
    else:
        st.dataframe(table, hide_index=True)
    if metrics.excluded:
        with st.expander(f"Not counted ({sum(metrics.excluded.values())})"):
            st.dataframe(
                [{"Reason": k, "Jobs": v} for k, v in metrics.excluded.items()], hide_index=True
            )
    history = progress_table(ws)
    if len(history) > 1:
        st.subheader("Progress")
        st.line_chart(history.drop(columns="Label").set_index("At"))
        with st.expander("Measurements"):
            st.dataframe(history, hide_index=True)


def answers_page(ws: CandidateWorkspace) -> None:
    st.caption(
        "Facts and answers CareerPilot may use on application forms. It uses them only when a "
        "question clearly asks for them, and only for jobs where they are true. Demographic "
        "disclosures are never inferred or used for matching/scoring; profile exports omit them, "
        "and application kits exclude them unless you explicitly include them."
    )
    if waiting := pending(ws):
        st.subheader(f"Suggested by AI ({len(waiting)})")
        st.caption("Nothing here is used until you approve it. Approved answers are kept.")
    for row in waiting:
        with st.container(border=True):
            st.markdown(f"**{plain(row.label)}**")
            facts = [f for f in ws.facts("verified") if f.id in row.output["fact_ids"]]
            st.caption(plain("Based on: " + "; ".join(filter(None, map(describe_fact, facts)))))
            if options := row.context.get("options"):
                start = options.index(row.output["answer"])
                text = st.selectbox("Answer", options, start, key=f"ai-text-{row.id}")
            else:
                text = st.text_area("Answer", row.output["answer"], key=f"ai-text-{row.id}")
            yes, no, _ = st.columns([2, 1, 3])
            if yes.button("Approve. This is true", key=f"ai-yes-{row.id}", type="primary"):
                with saving(ws.session, "Answer saved."):
                    approve(ws, row.id, text)
            if no.button("Reject", key=f"ai-no-{row.id}"):
                with saving(ws.session, "Suggestion rejected."):
                    reject(ws, row.id)

    if wanted := open_questions(ws, refresh(ws))[:10]:
        st.subheader("Answer once, use often")
        st.caption("The questions that hold up most applications right now.")
    for number, item in enumerate(wanted):
        with st.form(f"wanted-{ws.candidate.id}-{number}", clear_on_submit=True):
            st.markdown(f"**{plain(item.label)}**")
            st.caption(plain(f"Asked by {', '.join(sorted(item.employers))} ({item.count})"))
            if item.options:
                reply = st.selectbox("Answer", item.options, None)
            else:
                reply = st.text_input("Answer")
            only = st.text_input("Only for jobs in these countries, separated by commas")
            if st.form_submit_button("Save. This answer is true"):
                with saving(ws.session, "Answer saved."):
                    if not (reply or "").strip():
                        raise ValueError("Enter your answer")
                    if needs_country(item.label) and not countries_in(only):
                        raise ValueError("Say in which countries this answer is true")
                    ws.confirm_fact(
                        ApplicationAnswer(
                            question=item.label,
                            answer=reply.strip(),
                            countries=[c.strip() for c in only.split(",") if c.strip()],
                        )
                    )

    known = {f.kind: f.content for f in ws.facts("verified")}
    st.subheader("About you")
    home, record = known.get("residence", {}), known.get("employer_record", {})
    when, pay = known.get("availability", {}), known.get("salary_expectation", {})
    with st.form(f"about-{ws.candidate.id}"):
        a, b, c = st.columns(3)
        city = a.text_input("City", home.get("city") or "")
        state = b.text_input("State or province", home.get("state") or "")
        country = c.text_input("Country", home.get("country") or "")
        street = a.text_input("Street address", home.get("street") or "")
        postal = b.text_input("Postal code", home.get("postal_code") or "")
        notice = c.text_input("Notice period", when.get("notice_period") or "")
        start = a.text_input("Earliest start", when.get("earliest_start") or "")
        amount = b.number_input("Salary to tell employers", 0, value=int(pay.get("amount") or 0))
        currency = c.text_input("Currency", pay.get("currency") or "USD")
        employers = st.text_area(
            "Everyone you have worked for, one per line", "\n".join(record.get("employers") or [])
        )
        complete = st.checkbox(
            "This list is complete, including consulting, contracts and internships",
            bool(record.get("complete")),
        )
        if st.form_submit_button("Save. These statements are true"):
            with saving(ws.session, "Saved."):
                if city.strip() and country.strip():
                    ws.confirm_fact(
                        Residence(
                            city=city.strip(),
                            state=state.strip() or None,
                            country=country.strip(),
                            street=street.strip() or None,
                            postal_code=postal.strip() or None,
                        )
                    )
                elif any(v.strip() for v in (city, state, country, street, postal)):
                    raise ValueError("Give at least the city and the country")
                if notice.strip() or start.strip():
                    ws.confirm_fact(
                        Availability(
                            notice_period=notice.strip() or None,
                            earliest_start=start.strip() or None,
                        )
                    )
                if amount:
                    ws.confirm_fact(SalaryExpectation(amount=amount, currency=currency.strip()))
                names = [e.strip() for e in employers.splitlines() if e.strip()]
                if names or complete:
                    ws.confirm_fact(EmployerRecord(employers=names, complete=complete))

    st.subheader("Work rights")
    for fact in ws.facts("verified"):
        if fact.kind == "work_authorization":
            c = fact.content
            may = "may" if c["authorized"] else "may not"
            need = "needs" if c["needs_sponsorship"] else "does not need"
            st.markdown(f"- **{plain(c['country'])}:** {may} work there, {need} sponsorship")
    with st.form(f"rights-{ws.candidate.id}", clear_on_submit=True):
        a, b, c = st.columns(3)
        place = a.text_input("Country", key=f"rights-country-{ws.candidate.id}")
        may_work = b.checkbox("I may legally work there")
        needs = c.checkbox("I need sponsorship, now or later")
        if st.form_submit_button("Save. This is true"):
            with saving(ws.session, "Saved."):
                if not countries_in(place):
                    raise ValueError("Enter a country by its usual name")
                for old in ws.facts():
                    if old.kind == "work_authorization" and countries_in(
                        old.content["country"]
                    ) == countries_in(place):
                        ws.session.delete(old)
                ws.session.flush()
                ws.confirm_fact(
                    WorkAuthorization(
                        country=place.strip(), authorized=may_work, needs_sponsorship=needs
                    )
                )

    st.subheader("Saved answers")
    for fact in ws.facts("verified"):
        if fact.kind == "answer":
            c = fact.content
            about = c["question"] or f"Any question about: {c.get('topic')}"
            limits = "; ".join([*(c.get("countries") or []), *(c.get("employers") or [])])
            left, right = st.columns([6, 1])
            left.markdown(f"**{plain(about)}** {plain(c['answer'])}")
            if limits:
                left.caption(f"Only for: {plain(limits)}")
            if right.button("Remove", key=f"answer-{fact.id}"):
                with saving(ws.session, "Removed."):
                    ws.set_fact_status(fact.id, "rejected")
    topics = [c.name for c in load_categories() if c.reusable]
    with st.form(f"answer-{ws.candidate.id}", clear_on_submit=True):
        question = st.text_area("Question, exactly as the form asks it")
        topic = st.selectbox("Or a topic, to cover all usual wordings", [None, *topics])
        answer = st.text_input("Your answer")
        others = st.text_input("Other acceptable answers, separated by semicolons")
        countries = st.text_input("Only for jobs in these countries, separated by commas")
        if st.form_submit_button("Save. This answer is true"):
            with saving(ws.session, "Answer saved."):
                if not answer.strip():
                    raise ValueError("Enter your answer")
                if needs_country(question) and not countries_in(countries):
                    raise ValueError("Say in which countries this answer is true")
                ws.confirm_fact(
                    ApplicationAnswer(
                        question=question.strip(),
                        topic=topic,
                        answer=answer.strip(),
                        alternatives=[o.strip() for o in others.split(";") if o.strip()],
                        countries=[c.strip() for c in countries.split(",") if c.strip()],
                    )
                )


def messages_page(ws: CandidateWorkspace) -> None:
    st.caption(
        "Save an email from a recruiter as a file and add it here. CareerPilot suggests what it "
        "means and never changes anything until you accept."
    )
    files = st.file_uploader(
        "Saved emails", type=["eml"], accept_multiple_files=True, key=f"mail-{ws.candidate.id}"
    )
    if files and st.button("Add"):
        with saving(ws.session, "Added."):
            for file in files:
                add_message(ws, file.getvalue())
    jobs = {j.application.id: j for j in ws.jobs() if j.application}
    names = {i: f"{j.title} ({j.company or 'unknown'})" for i, j in jobs.items()}
    pending = messages(ws, "pending")
    for message in pending:
        with st.container(border=True):
            st.markdown(f"**{plain(message.subject or 'No subject')}**")
            st.caption(plain(f"From {message.sender}"))
            st.write(KINDS[message.kind])
            if message.evidence:
                st.markdown(f"> {plain(message.evidence)}")
            with st.expander("Whole message"):
                st.text(message.text)
            known = message.application_id
            options = [known, *(i for i in names if i != known)] if known else [None, *names]
            chosen = st.selectbox(
                "Application", options, key=f"about-{message.id}",
                format_func=lambda i: names.get(i, "Choose the application"),
            )  # fmt: skip
            if known:
                changes = [status_name(c) for c in suggested_changes(ws, message)]
                st.write(f"Suggested status: **{', then '.join(changes) or 'no change'}**")
            if chosen != known and st.button("It is about this one", key=f"assign-{message.id}"):
                with saving(ws.session, "Noted."):
                    assign(ws, message.id, chosen)
            left, right = st.columns(2)
            if left.button("Accept", key=f"accept-{message.id}", disabled=not known):
                with saving(ws.session, "Accepted."):
                    accept(ws, message.id)
            if right.button("Change nothing", key=f"dismiss-{message.id}"):
                with saving(ws.session, "Dismissed."):
                    dismiss(ws, message.id)
    if not pending:
        st.info("No messages are waiting for you.")
    st.subheader("Time to ask for news")
    due = due_follow_ups(ws)
    for application, reason in due:
        with st.expander(f"{names.get(application.id, application.id)}: {reason}"):
            draft = draft_follow_up(ws, application.id)
            st.code(f"To: {draft.to}\nSubject: {draft.subject}\n\n{draft.body}", language=None)
            st.caption("Check the address. You send it yourself.")
            again = st.date_input("Remind me again on", None, key=f"again-{application.id}")
            if st.button("Set the date", key=f"set-{application.id}", disabled=again is None):
                with saving(ws.session, "Reminder set."):
                    set_follow_up(ws, application.id, again)
    if not due:
        st.write("Nothing today.")


def activity_page(ws: CandidateWorkspace) -> None:
    st.subheader("Daily runs")
    runs = ws.query(AuditEvent).where(AuditEvent.action.in_(["daily.started", "daily.finished"]))
    runs = list(ws.session.scalars(runs.order_by(AuditEvent.id.desc()).limit(20)))
    if not runs:
        st.write("None yet.")
    elif runs[0].action == "daily.started":
        st.warning(
            f"The run started {runs[0].at.astimezone():%Y-%m-%d %H:%M} has not finished. "
            "It is still working, or it was interrupted. Starting it again is safe."
        )
    finished = [e for e in runs if e.action == "daily.finished"]
    for number, event in enumerate(finished):
        with st.expander(f"{event.at.astimezone():%Y-%m-%d %H:%M}", expanded=number == 0):
            for line in event.detail.get("summary", ["No summary was kept."]):
                st.markdown(f"- {plain(line)}")
    st.subheader("Everything recorded")
    query = ws.query(AuditEvent).order_by(AuditEvent.id.desc()).limit(500)
    st.dataframe(
        [
            {
                "When": e.at.astimezone(),
                "Who": readable(e.actor),
                "Action": e.action,
                "Item": e.entity,
                "Detail": str(e.detail or ""),
            }
            for e in ws.session.scalars(query)
        ],
        hide_index=True,
    )


def stop_controls(ws: CandidateWorkspace, settings) -> None:
    with st.sidebar:
        if emergency_stop(settings):
            st.error("EMERGENCY STOP: nothing is sent for any candidate.")
            if st.button("Lift the emergency stop"):
                lift_emergency_stop(settings)
                st.rerun()
        elif st.button("Emergency stop", type="primary"):
            stop_everything(settings, "Pressed in the dashboard")
            st.rerun()
        if reason := pause_reason(ws):
            st.warning(f"Paused: {plain(reason)}")
            if st.button("Resume for this candidate"):
                with saving(ws.session, "Automation may continue."):
                    resume(ws)
        elif st.button("Pause this candidate"):
            with saving(ws.session, "Paused. Nothing more is sent for this candidate."):
                pause(ws, "You paused it")


def select_candidate(people: list[Candidate]) -> None:
    """Decide who is selected, before anything about anybody is shown.

    After a deletion nobody is selected, so that nobody's data is edited by mistake.
    """
    state, slugs = st.session_state, [c.slug for c in people]
    opened = state.pop("open_candidate", None)
    options = [*slugs, NEW_CANDIDATE]
    chosen = opened if opened in options else state.get("candidate", options[0])
    present = {(c.id, c.created_at) for c in people}
    if state.get("people", set()) - present:
        # What is kept here is named after the candidate's ID, and the database reuses IDs.
        state.clear()
    state["people"] = present
    if chosen not in options:
        chosen = None if slugs else NEW_CANDIDATE
    # Set, never removed: the browser would go on showing the old name.
    if "candidate" not in state or state["candidate"] != chosen:
        state["candidate"] = chosen


def choose_page(candidates: dict[str, str]) -> None:
    st.header("Choose a candidate")
    st.write("Nobody is selected. Whose job search do you want to open?")
    for slug, name in [*candidates.items(), (NEW_CANDIDATE, "New candidate")]:
        if st.button(plain(name), key=f"choose-{slug}"):
            st.session_state["open_candidate"] = slug
            st.rerun()


def main() -> None:
    st.set_page_config(page_title="CareerPilot", layout="wide")
    settings = load_settings()
    if message := st.session_state.pop("flash", None):
        st.toast(message)
    with database(settings.database_url)() as session:
        people = list_candidates(session)
        candidates = {c.slug: c.name for c in people}
        select_candidate(people)
        with st.sidebar:
            st.title("CareerPilot")
            if modes.current() is modes.Mode.OFFLINE:
                st.info("Offline: nothing outside this computer is contacted.")
            else:
                st.error(f"Mode: {modes.current().upper()}")
            if settings.env != "prod":
                st.warning(f"Environment: {settings.env}")
            slug = st.selectbox(
                "Candidate",
                [*candidates, NEW_CANDIDATE],
                index=None,
                placeholder="Choose a candidate",
                format_func=lambda s: candidates.get(s, "New candidate"),
                key="candidate",
            )
        if slug is None:
            choose_page(candidates)
            return
        if slug == NEW_CANDIDATE:
            st.header("New candidate")
            new_candidate_page(session, settings)
            if not candidates:
                restore_section(settings)
            with st.expander("Advanced: start from a profile text"):
                profile_editor(session, settings, None)
            return
        ws = CandidateWorkspace.open(session, slug, settings)
        stop_controls(ws, settings)
        pages = {
            "Start": lambda: start_page(ws),
            "My resume": lambda: resume_page(ws),
            "Additional information": lambda: additional_page(ws),
            "My facts": lambda: facts_page(ws),
            "My answers": lambda: answers_page(ws),
            "My job search": lambda: preferences_page(ws),
            "Add a job": lambda: add_page(ws, settings, show_job),
            "Jobs": lambda: jobs_page(ws),
            "Applications": lambda: applications_page(ws),
            "Messages": lambda: messages_page(ws),
            "History": lambda: history_page(ws),
            "My data": lambda: data_page(ws, export_from_new_session),
        }
        expert_pages = {
            "Readiness": lambda: readiness_page(ws),
            "Activity": lambda: activity_page(ws),
            "Profile text": lambda: profile_editor(session, settings, ws),
        }
        if (target := st.session_state.pop("go_to", None)) in {**pages, **expert_pages}:
            st.session_state["page"] = target
            if target in expert_pages:
                st.session_state["expert"] = True
        with st.sidebar:
            if st.session_state.get("expert"):
                pages |= expert_pages
            elif st.session_state.get("page") in expert_pages:
                del st.session_state["page"]
            page = st.radio("Page", list(pages), label_visibility="collapsed", key="page")
            st.toggle("Show expert pages", key="expert")
            st.download_button(
                "Export to Excel",
                data=lambda: export_from_new_session(settings, slug),
                file_name=f"{slug}-careerpilot.xlsx",
            )
        st.header(page)
        pages[page]()


def export_from_new_session(settings, slug: str) -> bytes:
    # Runs when clicked, after the page's own session has closed.
    with database(settings.database_url)() as session:
        return export_workbook(CandidateWorkspace.open(session, slug, settings))


main()
