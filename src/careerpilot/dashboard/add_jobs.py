"""Adding jobs: one form for one job, and quicker ways for many."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import nullcontext

import streamlit as st

from careerpilot import modes
from careerpilot.dashboard.common import plain, saving
from careerpilot.db import Job
from careerpilot.services import add_job, add_links, discover
from careerpilot.settings import get_secret
from careerpilot.sources.feeds import configured_sources
from careerpilot.sources.http import make_client
from careerpilot.sources.links import links_from_email, links_from_text
from careerpilot.workspace import CandidateWorkspace


def _one_job(ws: CandidateWorkspace, show_job: Callable[[CandidateWorkspace, Job], None]) -> None:
    added, count = f"added-{ws.candidate.id}", f"added-count-{ws.candidate.id}"
    # A new key empties the form, but only after it was saved.
    with st.form(f"job-{ws.candidate.id}-{st.session_state.get(count, 0)}"):
        url = st.text_input("Link to the job", placeholder="https://...")
        left, right = st.columns(2)
        title = left.text_input("Job title")
        company = right.text_input("Employer")
        location = st.text_input("Place, as the posting says it")
        description = st.text_area(
            "The whole job description", height=300,
            help="Copy everything, including requirements and pay. The rest cannot be scored.",
        )  # fmt: skip
        if st.form_submit_button("Save and show the score", type="primary"):
            with saving(ws.session, "Saved."):
                job, new = add_job(
                    ws, url=url, title=title, company=company, location=location,
                    description=description,
                )  # fmt: skip
                st.session_state[added] = (job.id, new)
                st.session_state[count] = st.session_state.get(count, 0) + 1
    if shown := st.session_state.get(added):
        job = ws.session.scalar(ws.query(Job).where(Job.id == shown[0]))
        if job is None:
            return
        st.divider()
        if not shown[1]:
            st.info("You already had this job. It now has the description you entered.")
        show_job(ws, job)


def _many_jobs(ws: CandidateWorkspace, offline: bool) -> None:
    with st.form(f"links-{ws.candidate.id}", clear_on_submit=True):
        text = st.text_area("Job links, one per line")
        files = st.file_uploader("Saved emails", type=["eml"], accept_multiple_files=True)
        submitted = st.form_submit_button("Add")
    st.caption(
        "Only the links are saved, because CareerPilot is offline. Add the descriptions on the "
        "Jobs page."
        if offline
        else "Links to LinkedIn, Indeed and Glassdoor are saved without being opened, because "
        "those sites prohibit automated access."
    )
    if submitted:
        links = links_from_text(text)
        for file in files or []:
            links |= links_from_email(file.getvalue())
        if not links:
            st.warning("No job links found.")
            return
        with st.spinner("Reading links"), nullcontext() if offline else make_client() as client:
            for job, reason in add_links(ws, links, client):
                message = plain(f"{job.title} ({job.company or 'employer unknown'})")
                # Not as one expression: Streamlit would print its value on the page.
                if reason:
                    st.warning(f"{message}: {plain(reason)}")
                else:
                    st.success(message)


def _search(ws: CandidateWorkspace, settings, offline: bool) -> None:
    discovery = ws.profile.discovery
    names = [*discovery.greenhouse_boards, *discovery.lever_sites, *discovery.lever_eu_sites]
    names += [f"Adzuna: {s.what}" for s in discovery.adzuna_searches]
    if offline:
        st.write("Not available: CareerPilot is offline and does not contact job websites.")
    st.write(", ".join(names) or "No job sources are set up.")
    if st.button("Search now", disabled=offline or not names, key=f"search-now-{ws.candidate.id}"):
        try:
            with st.spinner("Searching"), make_client() as client:
                sources = configured_sources(discovery, client, lambda n: get_secret(settings, n))
                reports = discover(ws, sources)
        except ValueError as error:
            st.error(str(error))
        else:
            for r in reports:
                text = f"{r.label}: {r.found} found, {r.kept} relevant, {r.new} new"
                if r.error:
                    st.error(f"{text}. {r.error}")
                else:
                    st.success(text)


def add_page(ws: CandidateWorkspace, settings, show_job) -> None:
    offline = modes.current() is modes.Mode.OFFLINE
    st.write("Open the job in your browser and copy its details here. You see at once how it fits.")
    _one_job(ws, show_job)
    st.divider()
    with st.expander("Several links at once, or job-alert emails"):
        _many_jobs(ws, offline)
    with st.expander("Search job websites"):
        _search(ws, settings, offline)
