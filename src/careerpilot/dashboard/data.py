"""The candidate's own data: saving, checking and restoring backups, and deleting everything."""

from __future__ import annotations

import streamlit as st

from careerpilot.backup import (
    WARNING,
    BackupError,
    Manifest,
    check_backup,
    create_backup,
    restore_backup,
    save_backup,
)
from careerpilot.dashboard.common import plain, saving
from careerpilot.history import submissions
from careerpilot.workspace import CandidateWorkspace

_FICTIONAL = "This is fictional data for trying out CareerPilot. No real person's data is in it"


def _describe(manifest: Manifest) -> str:
    names = plain(", ".join(manifest.candidates.values()))
    counts = manifest.counts
    return (
        f"Made on {manifest.created.astimezone():%Y-%m-%d at %H:%M} for {names}: "
        f"{counts['facts']} facts, {counts['jobs']} jobs, {counts['applications']} applications, "
        f"{counts['submissions']} entries of history and {counts['documents']} documents."
    )


def _backup(ws: CandidateWorkspace) -> None:
    owner = ws.candidate.id
    st.subheader("Make a backup")
    st.write(
        "A backup is one file with everything about you: facts, wishes, jobs, applications, "
        "history and documents. It can be restored on another computer."
    )
    st.warning(WARNING)
    agreed = st.checkbox(_FICTIONAL, key=f"fictional-{owner}")
    made = f"backup-made-{owner}"
    if st.button("Make a backup now", disabled=not agreed, key=f"backup-{owner}"):
        try:
            with st.spinner("Saving and checking"):
                data, manifest = create_backup(
                    ws.settings, fictional_data=True, only=ws.candidate.slug
                )
                path = save_backup(ws.settings, data, manifest)
        except (BackupError, OSError) as error:
            st.error(str(error))
        else:
            st.session_state[made] = (path, _describe(manifest))
    # Kept on the page, because the next click would otherwise hide where the file is.
    path, description = st.session_state.get(made, (None, ""))
    if path and path.is_file():
        st.success(f"Saved and checked. {description}")
        st.code(str(path), language=None)
        st.write("If this computer breaks, that file is lost as well. Keep a copy elsewhere:")
        st.download_button("Save a copy", path.read_bytes(), path.name, key=f"copy-{owner}")
    with st.expander("Check a backup file"):
        file = st.file_uploader("Backup file", type=["zip"], key=f"check-backup-{owner}")
        if file:
            try:
                manifest = check_backup(ws.settings, file.getvalue())
            except BackupError as error:
                st.error(str(error))
            else:
                st.success(f"This backup can be restored. {_describe(manifest)}")


def restore_section(settings) -> None:
    """Only offered while CareerPilot is empty, so nothing can be overwritten."""
    with st.expander("I have a backup and want to restore it"):
        file = st.file_uploader("Backup file", type=["zip"], key="restore")
        if not file:
            return
        try:
            manifest = check_backup(settings, file.getvalue())
        except BackupError as error:
            st.error(str(error))
            return
        st.success(f"This backup can be restored. {_describe(manifest)}")
        st.write(
            "CareerPilot does not know what you did after that day. Afterwards, record every "
            "application you have sent since then on the page History."
        )
        if st.button("Restore it", type="primary"):
            try:
                restore_backup(settings, file.getvalue())
            except (BackupError, OSError) as error:
                st.error(str(error))
                return
            st.session_state["open_candidate"] = next(iter(manifest.candidates))
            st.session_state["flash"] = "Everything has been restored."
            st.rerun()


def _delete(ws: CandidateWorkspace, export) -> None:
    slug = ws.candidate.slug
    entries = len(submissions(ws, include_void=True))
    st.subheader("Delete everything about me")
    with st.expander("Delete this candidate"):
        st.error(
            f"This permanently erases the profile, documents, jobs and **{entries} entries of "
            "application history**. Without that history, CareerPilot can no longer prevent "
            "duplicate applications. This cannot be undone. Backups, and copies made "
            "before an update of CareerPilot, are not deleted."
        )
        st.download_button(
            "Export history and applications first",
            data=lambda: export(ws.settings, slug),
            file_name=f"{slug}-careerpilot.xlsx",
            key=f"export-first-{ws.candidate.id}",
        )
        with st.form(f"delete-{ws.candidate.id}"):
            typed = st.text_input(f"Type {slug} to confirm")
            if st.form_submit_button("Delete permanently"):
                with saving(ws.session, "Candidate erased."):
                    ws.delete_candidate(confirm=typed)


def data_page(ws: CandidateWorkspace, export) -> None:
    _backup(ws)
    _delete(ws, export)
