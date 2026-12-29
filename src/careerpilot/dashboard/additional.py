"""Additional information: documents and statements the candidate can draw on."""

from __future__ import annotations

import streamlit as st

from careerpilot.dashboard.common import plain, saving
from careerpilot.db import Document
from careerpilot.resume import UnreadableResume
from careerpilot.supporting import (
    KINDS,
    LETTER,
    add_supporting,
    confirm_accomplishment,
    confirm_statement,
    find_claims,
    remove_supporting,
    supporting_documents,
)
from careerpilot.workspace import CandidateWorkspace

USES = {"letter": "In cover letters", "summary": "In the summary of my resume"}


def _upload(ws: CandidateWorkspace) -> None:
    owner = ws.candidate.id
    st.subheader("Add a document")
    count = st.session_state.get(f"supporting-count-{owner}", 0)
    kind = st.selectbox(
        "What is it?", list(KINDS), format_func=KINDS.get, key=f"supporting-kind-{owner}"
    )
    files = st.file_uploader(
        "Word, PDF or text files", type=["docx", "pdf", "txt", "md"], accept_multiple_files=True,
        key=f"supporting-{owner}-{count}",
    )  # fmt: skip
    if files and st.button("Save these documents", type="primary", key=f"save-supporting-{owner}"):
        with saving(ws.session, "Saved. Now choose which statements are true."):
            for file in files:
                try:
                    add_supporting(ws, kind, file.name, file.getvalue())
                except UnreadableResume as error:
                    raise ValueError(f"{file.name}: {error}") from error
            st.session_state[f"supporting-count-{owner}"] = count + 1


def _claims(ws: CandidateWorkspace, document: Document) -> None:
    try:
        claims = find_claims(ws, document)
    except (UnreadableResume, OSError) as error:
        st.error(str(error))
        return
    if not claims:
        st.write("Nothing new was found in this document.")
        return
    letter = document.kind == LETTER
    st.write(
        "Tick only sentences that are true and fit any employer. Leave out names and anything "
        "about one particular job."
        if letter
        else "Tick what is true. Correct the words if necessary. Nothing else is used."
    )
    with st.form(f"claims-{ws.candidate.id}-{document.id}"):
        chosen = []
        for number, claim in enumerate(claims):
            key = f"{ws.candidate.id}-{document.id}-{number}-{hash(claim.text)}"
            tick, words = st.columns([1, 9])
            use = tick.checkbox("True", key=f"claim-{key}")
            text = words.text_area(
                claim.company or "Statement", claim.text, height=80, key=f"text-{key}"
            )
            if use:
                chosen.append((text, claim.company))
        if st.form_submit_button("Save what I ticked. It is true", type="primary"):
            with saving(ws.session, f"{len(chosen)} saved."):
                if not chosen:
                    raise ValueError("Tick at least one statement")
                for text, company in chosen:
                    if letter:
                        confirm_statement(ws, text, "letter", document)
                    else:
                        confirm_accomplishment(ws, text, company, document)


def _documents(ws: CandidateWorkspace) -> None:
    documents = supporting_documents(ws)
    st.subheader(f"Your documents ({len(documents)})")
    if not documents:
        st.write("None yet.")
    for document in documents:
        with st.expander(f"{plain(document.filename)} · {KINDS[document.kind]}"):
            path = ws.file_of(document)
            left, right = st.columns(2)
            if path.is_file():
                left.download_button(
                    "Read it", path.read_bytes(), document.filename, key=f"read-doc-{document.id}"
                )
            if right.button("Remove this document", key=f"remove-doc-{document.id}"):
                with saving(ws.session, "Removed. Statements you confirmed are kept."):
                    remove_supporting(ws, document.id)
            if path.is_file():
                _claims(ws, document)


def _statements(ws: CandidateWorkspace) -> None:
    facts = [f for f in ws.facts("verified") if f.kind in ("accomplishment", "statement")]
    st.subheader(f"Statements you confirmed ({len(facts)})")
    for fact in facts:
        c = fact.content
        use = USES[c["use"]] if fact.kind == "statement" else c["company"] or "Accomplishment"
        left, right = st.columns([8, 1])
        left.markdown(f"- {plain(c['text'])} ({plain(use)})")
        if right.button("Remove", key=f"remove-statement-{fact.id}"):
            with saving(ws.session, "This is no longer used."):
                ws.set_fact_status(fact.id, "rejected")
    with st.expander("Write a statement yourself"):
        with st.form(f"statement-{ws.candidate.id}", clear_on_submit=True):
            what = st.selectbox(
                "What is it for?", ["result", *USES],
                format_func=lambda u: USES.get(u, "Something I achieved"),
            )  # fmt: skip
            text = st.text_area("Your words", height=100)
            company = st.text_input("Employer, if it belongs to one")
            if st.form_submit_button("Save. This is true", type="primary"):
                with saving(ws.session, "Saved."):
                    if what == "result":
                        confirm_accomplishment(ws, text, company)
                    else:
                        confirm_statement(ws, text, what)


def additional_page(ws: CandidateWorkspace) -> None:
    st.write(
        "Longer resumes, lists of accomplishments, earlier cover letters and other evidence. They "
        "are never sent and never replace your resume. CareerPilot only uses statements that you "
        "confirm here."
    )
    _upload(ws)
    _documents(ws)
    _statements(ws)
