"""Creating a profile, and everything about the candidate's own resume file."""

from __future__ import annotations

import streamlit as st

from careerpilot.automation.documents import choose_resume, chosen_resume, uploaded_resumes
from careerpilot.dashboard.common import plain, saving
from careerpilot.dashboard.facts import KINDS, describe_values, headline
from careerpilot.resume import UnreadableResume, draft_profile, make_slug, read_resume
from careerpilot.resume_update import Change, apply, compare
from careerpilot.schemas import Contact, ProfileFile
from careerpilot.services import evaluate_jobs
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
        st.write("CareerPilot writes a simple resume from your confirmed facts.")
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

    st.subheader("Upload a new resume")
    upload = st.file_uploader(
        "Word or PDF file",
        type=_TYPES,
        key=f"resume-{ws.candidate.id}",
        label_visibility="collapsed",
    )
    if not upload:
        return
    st.write("These are two separate decisions. You can do one of them, or both.")
    left, right = st.columns(2)
    if left.button("Send this file from now on", key=f"use-{ws.candidate.id}"):
        with saving(
            ws.session, "Your next applications will use this file. Your facts are unchanged."
        ):
            choose_resume(ws, ws.add_document("resume", upload.name, upload.getvalue()))
    comparing = f"comparing-{ws.candidate.id}"
    if right.button("Compare it with my facts", key=f"compare-button-{ws.candidate.id}"):
        st.session_state[comparing] = upload.file_id
    if st.session_state.get(comparing) == upload.file_id:
        _comparison(ws, upload)
