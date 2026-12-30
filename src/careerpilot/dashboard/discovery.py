"""Candidate controls for explicit job discovery."""

from __future__ import annotations

import streamlit as st
from sqlalchemy.exc import SQLAlchemyError

from careerpilot import modes
from careerpilot.daily import AlreadyRunning
from careerpilot.dashboard.common import plain, saving
from careerpilot.discovery import EvaluationSummary, _permitted, discover_now, last_discovery
from careerpilot.schemas import CandidateProfile, DiscoveryEmployer
from careerpilot.sites import site_rule
from careerpilot.workspace import CandidateWorkspace


def show_evaluation_failures(summary: EvaluationSummary) -> None:
    for failure in summary.failures:
        st.warning(f"Job ID {failure.job_id}: {failure.category} error.")
    if summary.audit_error:
        st.error(summary.audit_error)


def _employers(ws: CandidateWorkspace) -> None:
    employers = ws.profile.discovery.employers
    with st.expander("Configure employers"):
        st.caption(
            "Add a public Greenhouse board or Lever site. Adding an employer makes no request. "
            "Enable it only when you are authorized to search it."
        )
        options = ["Add an employer", *[
            f"{e.name} ({e.provider}: {e.identifier})" for e in employers
        ]]
        choice = st.selectbox("Employer to edit", options, key=f"discovery-edit-{ws.candidate.id}")
        index = options.index(choice) - 1
        existing = employers[index] if index >= 0 else None
        providers = ["greenhouse", "lever", "lever-eu"]
        with st.form(f"discovery-employer-{ws.candidate.id}-{index}"):
            name = st.text_input("Employer name", existing.name if existing else "")
            provider = st.selectbox(
                "Platform", providers, index=providers.index(existing.provider) if existing else 0
            )
            identifier = st.text_input(
                "Board or site identifier", existing.identifier if existing else ""
            )
            enabled = st.checkbox(
                "Enabled for discovery", value=existing.enabled if existing else False
            )
            if st.form_submit_button("Save employer"):
                with saving(ws.session, "Employer settings saved."):
                    employer = DiscoveryEmployer(
                        name=name, provider=provider, identifier=identifier.strip(), enabled=enabled
                    )
                    changed = list(employers)
                    if existing:
                        changed[index] = employer
                    else:
                        changed.append(employer)
                    data = ws.profile.model_dump(mode="json")
                    data["discovery"]["employers"] = [e.model_dump(mode="json") for e in changed]
                    ws.candidate.profile = CandidateProfile.model_validate(data).model_dump(
                        mode="json"
                    )
                    ws.audit("candidate", "discovery.employer_saved")


def discovery_controls(ws: CandidateWorkspace) -> None:
    st.subheader("Discover jobs")
    st.caption(
        "Broad discovery searches your target titles across employers. "
        "Your preferences are checked before new jobs are assessed."
    )
    countries = {"Not configured": None, "United States": "us", "United Kingdom": "gb",
                 "Canada": "ca", "Australia": "au"}
    current = ws.profile.discovery.broad_country
    with st.form(f"discovery-broad-{ws.candidate.id}"):
        choice = st.selectbox(
            "Broad-search country", list(countries),
            index=next(i for i, value in enumerate(countries.values()) if value == current),
        )
        if st.form_submit_button("Save broad discovery"):
            with saving(ws.session, "Broad discovery settings saved."):
                data = ws.profile.model_dump(mode="json")
                data["discovery"]["broad_country"] = countries[choice]
                ws.candidate.profile = CandidateProfile.model_validate(data).model_dump(mode="json")
                ws.audit("candidate", "discovery.broad_settings_saved")
    adzuna_authorized = site_rule("adzuna").discover.status == "authorized"
    if not adzuna_authorized:
        st.info("Adzuna broad discovery is unavailable: provider access has not been authorized.")
    else:
        st.caption("Adzuna requires credentials and at least one target title or keyword.")
    _employers(ws)
    with st.expander("Automatic evaluation"):
        config = ws.profile.discovery
        with st.form(f"discovery-evaluation-{ws.candidate.id}"):
            automatic = st.checkbox(
                "Automatically evaluate newly discovered jobs",
                value=config.automatic_evaluation,
            )
            limit = st.number_input(
                "Maximum jobs to evaluate per discovery", min_value=1, max_value=25,
                value=config.evaluation_limit, step=1,
            )
            if st.form_submit_button("Save evaluation settings"):
                with saving(ws.session, "Evaluation settings saved."):
                    data = ws.profile.model_dump(mode="json")
                    data["discovery"]["automatic_evaluation"] = automatic
                    data["discovery"]["evaluation_limit"] = limit
                    ws.candidate.profile = CandidateProfile.model_validate(data).model_dump(
                        mode="json"
                    )
                    ws.audit("candidate", "discovery.evaluation_settings_saved")
    employers = [e for e in ws.profile.discovery.employers if e.enabled]
    authorized_source = bool(current and adzuna_authorized) or any(
        _permitted(employer) for employer in employers
    )
    offline = modes.current() is modes.Mode.OFFLINE
    if offline:
        st.info("CareerPilot is offline. Job discovery cannot contact sources.")
    if not authorized_source:
        st.info("Job discovery is unavailable: no configured discovery source is authorized.")
    if not employers and not current:
        st.caption("Choose a broad-search country or optionally configure employers.")
    if last := last_discovery(ws):
        st.caption(f"Last discovery attempt: {last.at.astimezone():%Y-%m-%d %H:%M:%S}")
    if st.button(
        "Discover jobs now", disabled=offline or not authorized_source,
        key=f"discover-now-{ws.candidate.id}",
    ):
        st.session_state.pop(f"discovery-result-{ws.candidate.id}", None)
        try:
            with st.spinner("Checking configured sources"):
                st.session_state[f"discovery-result-{ws.candidate.id}"] = discover_now(ws)
        except (modes.ModeError, AlreadyRunning, ValueError) as error:
            st.error(str(error))
        except SQLAlchemyError:
            ws.session.rollback()
            st.error(
                "Discovery encountered a database error. Earlier employers may already have been "
                "saved. Check your jobs and the database before retrying."
            )
    if result := st.session_state.get(f"discovery-result-{ws.candidate.id}"):
        st.write(
            f"Sources attempted: {len(result.employers)} · "
            f"Postings retrieved: {sum(r.retrieved for r in result.employers)} · "
            f"Excluded: {sum(r.excluded for r in result.employers)} · "
            f"New: {sum(r.saved for r in result.employers)} · "
            f"Existing preserved: {sum(r.skipped + r.updated for r in result.employers)} · "
            f"Needs verification: {sum(r.needs_verification for r in result.employers)} · "
            f"Invalid postings: {sum(r.invalid for r in result.employers)} · "
            f"Metadata updated: {sum(r.updated for r in result.employers)} · "
            f"Failed: {sum(r.error is not None for r in result.employers)}"
        )
        if result.audit_error:
            st.error(result.audit_error)
        if result.evaluation:
            assessment = result.evaluation
            st.write(
                f"Automatically evaluated: {assessment.evaluated} · "
                f"Waiting for evaluation: {assessment.waiting} · "
                f"Incomplete descriptions: {assessment.incomplete} · "
                f"Unable to evaluate: {assessment.failed}"
            )
            if assessment.disabled:
                st.info("Automatic evaluation is disabled. Use Evaluate remaining jobs when ready.")
            if assessment.error:
                st.error(assessment.error)
            show_evaluation_failures(assessment)
        for report in result.employers:
            if report.error:
                st.error(plain(f"{report.name} ({report.provider}): {report.error}"))
            if report.invalid:
                st.warning(plain(
                    f"{report.name} ({report.provider}): "
                    f"{report.invalid} invalid posting(s) skipped."
                ))
