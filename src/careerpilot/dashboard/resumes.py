"""Creating a profile, and everything about the candidate's own resume file."""

from __future__ import annotations

import streamlit as st

from careerpilot.dashboard.common import plain, saving
from careerpilot.dashboard.facts import KINDS, describe_values, headline
from careerpilot.dashboard.tailoring import newest_draft, show_draft, version_list
from careerpilot.job_documents import make_general_resume
from careerpilot.resume import UnreadableResume, draft_profile, make_slug, read_resume
from careerpilot.resume_update import Change, apply, compare
from careerpilot.schemas import Contact, ProfileFile, Tailoring
from careerpilot.services import evaluate_jobs, save_settings
from careerpilot.versions import (
    approved_version,
    choose_resume,
    chosen_resume,
    uploaded_resumes,
)
from careerpilot.workspace import PLACEHOLDER, CandidateWorkspace, list_candidates

_TYPES = ["docx", "pdf", "txt", "md"]


def _read(upload) -> ProfileFile | None:
    try:
        return draft_profile(read_resume(upload.name, upload.getvalue()))
    except UnreadableResume as error:
        st.error(f"{error}. Word files (.docx) work best.")
        return None


def _found(draft: ProfileFile) -> str:
    counts = [
        (len(draft.experience), "job", "jobs"),
        (len(draft.education), "degree", "degrees"),
        (len(draft.certifications), "certification", "certifications"),
        (len(draft.professional_development), "course", "courses"),
        (len(draft.publications), "publication", "publications"),
        (len(draft.professional_links), "professional link", "professional links"),
        (len(draft.skills), "skill", "skills"),
    ]
    return ", ".join(f"{n} {one if n == 1 else many}" for n, one, many in counts)


def new_candidate_page(session, settings) -> None:
    st.write(
        "Upload a resume, and CareerPilot makes a first draft of the profile. You check everything "
        "afterwards. Nothing leaves this computer."
    )
    upload = st.file_uploader("Your resume, as a Word or PDF file", type=_TYPES, key="new-resume")
    draft = _read(upload) if upload else None
    if draft:
        st.success(f"Found in your resume: {_found(draft)}.")
    known = draft or ProfileFile(slug="candidate", name="")
    with st.form(f"new-{upload.file_id if upload else 'empty'}"):
        name = st.text_input("Your name", "" if PLACEHOLDER in known.name else known.name)
        email = st.text_input("Your email", known.contact.email or "")
        phone = st.text_input("Your phone number", known.contact.phone or "")
        if not upload:
            st.caption("You can also start without a resume and enter everything yourself.")
        if not st.form_submit_button("Create my profile", type="primary"):
            return
    with saving(session, "Your profile is ready. Next, check your facts."):
        if not name.strip():
            raise ValueError("Enter your name")
        contact = Contact(
            email=email.strip() or None, phone=phone.strip() or None,
            location=known.contact.location, links=known.contact.links,
        )  # fmt: skip
        slug = make_slug(name, {c.slug for c in list_candidates(session)})
        data = known.model_copy(update={"slug": slug, "name": name.strip(), "contact": contact})
        ws = CandidateWorkspace.import_profile(session, data, settings)
        if upload and draft:
            choose_resume(ws, ws.add_document("resume", upload.name, upload.getvalue()))
        st.session_state["open_candidate"] = slug


def _describe(change: Change) -> None:
    st.markdown(f"**{plain(headline(change.content.model_dump(mode='json')))}**")
    if change.action == "changed":
        for label, now, then in describe_values(change.fields):
            st.caption(plain(f"{label}: {now} → {then}"))
    else:
        for label, value in describe_values(change.content.model_dump(mode="json")):
            st.caption(plain(f"{label}: {value}"))
    for doubt in change.doubts:
        st.warning(f"{doubt}. It will wait for you on the page My facts.")


_QUESTIONS = {
    "new": ("Only in the new resume", "Add it"),
    "changed": ("Different in the new resume", "Use the new version"),
    "missing": ("Not in the new resume", "Remove it from my facts"),
}


def _comparison(ws: CandidateWorkspace, upload) -> None:
    draft = _read(upload)
    if draft is None:
        return
    result = compare(ws, draft)
    st.subheader("What is different?")
    st.write(
        f"{result.same} facts are the same. Nothing changes until you save, and what you confirmed "
        "or typed in yourself is kept unless you choose otherwise."
    )
    if result.refused:
        st.caption(f"{result.refused} entries are left out because you corrected or refused them.")
    if not result.changes:
        st.success("There is nothing to decide.")
        return
    chosen = []
    with st.form(f"compare-{ws.candidate.id}-{upload.file_id}"):
        for action, (title, question) in _QUESTIONS.items():
            changes = [c for c in result.changes if c.action == action]
            if not changes:
                continue
            st.markdown(f"##### {title} ({len(changes)})")
            for change in changes:
                with st.container(border=True):
                    st.caption(KINDS[change.content.kind])
                    _describe(change)
                    # New facts are what the upload is for. Anything known stays by default.
                    if st.checkbox(
                        question, action == "new", key=f"{ws.candidate.id}-{change.key}"
                    ):
                        chosen.append(change)
        if not st.form_submit_button("Save my choices. What I added is true", type="primary"):
            return
    with saving(ws.session, "Your choices are saved. Jobs have been scored again."):
        apply(ws, chosen, upload.name)
        evaluate_jobs(ws)


LEVELS = {
    0: "Original: never change my resume",
    1: "Minimal: small changes to the summary and skills (recommended)",
    2: "Moderate: also add confirmed skills and make my own changes",
}


def tailoring_settings(ws: CandidateWorkspace) -> None:
    now = ws.profile.tailoring
    st.subheader("Application resume strategy")
    st.write("Choose how CareerPilot selects a resume for future application packages.")
    strategies = {
        "original": "Always use my original resume",
        "decide": "Let CareerPilot decide",
    }
    strategy = st.radio(
        "Application resume strategy",
        ["original", "decide"],
        index=0 if ws.profile.resume_strategy == "original" else 1,
        format_func=strategies.get,
        key=f"resume-strategy-{ws.candidate.id}",
    )
    if strategy == "original":
        st.info(
            "Use my primary resume unchanged for every job application. "
            "CareerPilot will not evaluate or tailor it."
        )
    else:
        st.write(
            "CareerPilot evaluates each job and recommends the original or a small, confirmed "
            "tailoring. A tailored resume is never used until you approve it."
        )
    with st.form(f"tailoring-{ws.candidate.id}"):
        if strategy == "decide":
            level = st.radio(
                "How much may change?",
                list(LEVELS),
                now.level,
                format_func=LEVELS.get,
            )
            st.caption("Extensive rewriting is not available: it would need a language model.")
            left, right = st.columns(2)
            change = left.number_input(
                "At most this share of the words (%)", 0.0, 100.0, now.maximum_change, 1.0, "%g",
                help=(
                    "A limit, not a goal. Added, removed and replaced words count, "
                    "moved words twice."
                ),
            )  # fmt: skip
            pages = right.selectbox(
                "Longest resume", [None, *range(1, 6)],
                (
                    [None, *range(1, 6)].index(now.maximum_pages)
                    if (now.maximum_pages or 0) < 6
                    else 0
                ),
                format_func=lambda n: "As long as my original" if n is None
                else f"{n} page{'s' if n > 1 else ''}",
            )  # fmt: skip
        else:
            level, change, pages = now.level, now.maximum_change, now.maximum_pages
        if st.form_submit_button("Save my resume strategy"):
            with saving(ws.session, "Saved."):
                rules = Tailoring(level=level, maximum_change=change, maximum_pages=pages)
                save_settings(
                    ws,
                    ws.profile.model_copy(
                        update={
                            "tailoring": rules,
                            "resume_strategy": strategy,
                        }
                    ),
                )


def _general_resume(ws: CandidateWorkspace) -> None:
    st.write(
        "Upload your own resume below. Without one, CareerPilot can write a simple one from your "
        "confirmed facts. It is used after you have read and approved it."
    )
    if current := approved_version(ws, None, "resume"):
        st.success(f"Version {current.version} is used. You approved it.")
    if draft := newest_draft(ws, None, "resume"):
        show_draft(ws, draft)
    if st.button("Write a simple resume from my facts", key=f"general-{ws.candidate.id}"):
        with saving(ws.session, "Ready. Now look at the finished document."):
            make_general_resume(ws)


def resume_page(ws: CandidateWorkspace) -> None:
    current, others = chosen_resume(ws), uploaded_resumes(ws)
    st.subheader("The resume that goes into your applications")
    if current:
        st.write(plain(current.filename))
        path = ws.file_of(current)
        if path.is_file():
            st.download_button("Read it", path.read_bytes(), current.filename, key="read-resume")
        else:
            st.error("This file is missing. Upload it again.")
    else:
        _general_resume(ws)
    options = {d.id: d for d in others}
    if options:
        with st.form(f"choose-{ws.candidate.id}"):
            choice = st.selectbox(
                "Use another one", [*options, None],
                [*options, None].index(current.id if current else None),
                format_func=lambda i: (
                    f"{options[i].filename}, added {options[i].created_at.astimezone():%Y-%m-%d}"
                    if i else "Let CareerPilot write it from my facts"
                ),
            )  # fmt: skip
            if st.form_submit_button("Use this one"):
                with saving(ws.session, "Your next applications will use it."):
                    choose_resume(ws, options.get(choice))

    tailoring_settings(ws)
    version_list(ws)

    st.subheader("Upload a new resume")
    upload = st.file_uploader(
        "Word or PDF file",
        type=_TYPES,
        key=f"resume-{ws.candidate.id}",
        label_visibility="collapsed",
    )
    if not upload:
        return
    action = st.radio(
        "What should happen with this replacement?",
        ["Replace résumé only", "Re-extract and review", "Start a fresh extraction review"],
        index=0,
        key=f"replacement-{ws.candidate.id}-{upload.file_id}",
    )
    left, right = st.columns(2)
    if left.button("Send this file from now on", key=f"use-{ws.candidate.id}"):
        with saving(
            ws.session, "Your next applications will use this file. Your facts are unchanged."
        ):
            choose_resume(ws, ws.add_document("resume", upload.name, upload.getvalue()))
            if action == "Start a fresh extraction review":
                ws.start_fresh_extraction(upload.name)
            elif action == "Re-extract and review":
                st.session_state[f"comparing-{ws.candidate.id}"] = upload.file_id
    comparing = f"comparing-{ws.candidate.id}"
    if action == "Re-extract and review" and right.button(
        "Compare it with my facts", key=f"compare-button-{ws.candidate.id}"
    ):
        st.session_state[comparing] = upload.file_id
    if st.session_state.get(comparing) == upload.file_id:
        _comparison(ws, upload)
