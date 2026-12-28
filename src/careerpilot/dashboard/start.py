"""The first page: one clear next step, and what needs attention."""

from __future__ import annotations

import streamlit as st

from careerpilot.dashboard.common import open_page, plain, saving
from careerpilot.onboarding import first_steps, nothing_applied_before, tasks
from careerpilot.workspace import CandidateWorkspace


def _setup(ws: CandidateWorkspace, steps) -> None:
    done = sum(s.done for s in steps)
    st.progress(done / len(steps), f"{done} of {len(steps)} steps done")
    upcoming = next(s for s in steps if not s.done)
    with st.container(border=True):
        st.caption("Your next step")
        st.subheader(upcoming.title)
        st.write(upcoming.hint)
        left, right, _ = st.columns([2, 4, 3])
        if left.button("Go there", type="primary", key=f"next-{ws.candidate.id}"):
            open_page(upcoming.page)
        if upcoming.page == "History" and right.button("I have not applied anywhere yet"):
            with saving(ws.session, "Noted."):
                nothing_applied_before(ws)
    st.markdown("**All steps**")
    for number, step in enumerate(steps, start=1):
        mark = ":green[Done]" if step.done else ":gray[To do]"
        name, link = st.columns([6, 1])
        name.markdown(f"{number}. {step.title} · {mark}")
        if link.button("Open", key=f"step-{ws.candidate.id}-{number}", type="tertiary"):
            open_page(step.page)


def start_page(ws: CandidateWorkspace) -> None:
    steps, waiting = first_steps(ws), tasks(ws)
    first_time = not all(s.done for s in steps)
    if first_time:
        name = plain(ws.candidate.name.split()[0])
        st.write(f"Welcome, {name}. These steps lead to your first application.")
        _setup(ws, steps)
        # The steps already say so.
        waiting = [t for t in waiting if t.page not in ("My facts", "Jobs")]
    if waiting or not first_time:
        st.subheader("What needs you today")
    for number, task in enumerate(waiting):
        text, link = st.columns([6, 1])
        text.markdown(f"- {task.text}")
        if link.button("Open", key=f"task-{ws.candidate.id}-{number}"):
            open_page(task.page)
    if not first_time:
        if not waiting:
            st.success("Nothing is waiting for you.")
        if st.button("Add a job", type="primary", key=f"add-another-{ws.candidate.id}"):
            open_page("Add a job")
