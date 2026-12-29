"""Documents for one job: suggestions, the finished version on paper, and the approval."""

from __future__ import annotations

from collections.abc import Iterable

import streamlit as st

from careerpilot.dashboard.common import plain, saving
from careerpilot.db import Document, Job, JobDocument
from careerpilot.docx_text import UnsupportedDocument, read_paragraphs
from careerpilot.job_documents import (
    FALLBACK,
    add_own_pdf,
    approval_problems,
    approve_version,
    has_protected_changes,
    make_resume,
    original_resume,
    recommend_for,
    recommendation_fingerprint,
    show_on_paper,
    suggest_for,
    without_replaced,
)
from careerpilot.letters import (
    check_letter,
    earlier_style,
    letter_for,
    make_letter,
    results_for,
    standard_letter,
)
from careerpilot.rendering import RenderingUnavailable, word_installed
from careerpilot.resume import UnreadableResume
from careerpilot.supporting import LETTER, supporting_documents
from careerpilot.tailoring import Change, own_change
from careerpilot.versions import (
    NAMES,
    approved_version,
    chosen_resume,
    version_problem,
    versions,
    withdraw_version,
)
from careerpilot.workspace import CandidateWorkspace, digest


def _marked(before: str, after: str) -> tuple[str, str]:
    """Both texts, with the words that differ standing out."""
    from difflib import SequenceMatcher

    old, new = before.split(), after.split()
    left, right = [], []
    for action, a, b, c, d in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        gone, come = plain(" ".join(old[a:b])), plain(" ".join(new[c:d]))
        if action == "equal":
            left.append(gone)
            right.append(come)
            continue
        if gone:
            left.append(f":red[~~{gone}~~]")
        if come:
            right.append(f":green[**{come}**]")
    return " ".join(left), " ".join(right)


def show_change(before: str, after: str) -> None:
    left, right = st.columns(2)
    old, new = _marked(before, after)
    left.caption("Original")
    left.markdown(old)
    right.caption("Proposed")
    right.markdown(new)


# --- The finished document --------------------------------------------------------------


def _read(ws: CandidateWorkspace, document_id: int | None, label: str, key: str, place=st) -> None:
    if document_id is None:
        return
    document = ws.get(Document, document_id)
    path = ws.file_of(document)
    if path.is_file():
        place.download_button(label, path.read_bytes(), document.filename, key=key)


def _paper(ws: CandidateWorkspace, row: JobDocument) -> None:
    """How the PDF is made."""
    key = f"{ws.candidate.id}-{row.id}"
    st.write(
        "Now look at the finished document. CareerPilot checks its pages, its text and its layout."
    )
    if word_installed():
        st.caption(
            "This opens a copy in Word on this computer, without a window. It takes about 20 "
            "seconds. Word itself may contact Microsoft, as it does whenever you use it."
        )
        if st.button("Show the finished document", type="primary", key=f"paper-{key}"):
            with st.spinner("Word is making the PDF"):
                try:
                    show_on_paper(ws, row.id)
                except (RenderingUnavailable, ValueError) as error:
                    ws.session.rollback()
                    st.error(f"{error}. It cannot be approved without a PDF. {FALLBACK}")
                else:
                    ws.session.commit()
                    st.rerun()
    else:
        st.info("Word is not installed here. You can make the PDF with another program.")
    with st.expander("Make the PDF myself"):
        st.write("Open the file in your own program, save it as PDF, and add the PDF here.")
        _read(ws, row.document_id, "Get the finished document", f"get-{key}")
        pdf = st.file_uploader("PDF of the finished document", type=["pdf"], key=f"pdf-{key}")
        original = None
        if row.base_document_id is not None:
            _read(ws, row.base_document_id, "Get my original", f"get-original-{key}")
            original = st.file_uploader(
                "PDF of my original, made the same way", type=["pdf"], key=f"pdf-original-{key}"
            )
        ready = pdf is not None and (row.base_document_id is None or original is not None)
        if st.button("Check the PDF", disabled=not ready, key=f"check-pdf-{key}"):
            with saving(ws.session, "The PDF has been checked."):
                add_own_pdf(
                    ws, row.id, pdf.getvalue(), original.getvalue() if original else None
                )  # fmt: skip


def _approval(ws: CandidateWorkspace, row: JobDocument) -> None:
    key, name = f"{ws.candidate.id}-{row.id}", NAMES[row.kind]
    pages = row.result["pages"]
    text = f"{pages} page{'s' if pages > 1 else ''}"
    if before := row.result.get("original_pages"):
        text += f"; your original has {before}"
    left, middle, right = st.columns(3)
    _read(ws, row.rendering_id, "Read the PDF", f"read-pdf-{key}", left)
    _read(ws, row.document_id, "Read the Word file", f"read-docx-{key}", middle)
    _read(ws, row.base_rendering_id, "Read my original", f"read-base-{key}", right)
    if problems := approval_problems(ws, row):
        st.error(plain(f"It cannot be used: {'; '.join(problems)}. {FALLBACK}"))
        return
    st.success(f"Checked: {text}. Nothing else has changed." if before else f"Checked: {text}.")
    protected = [c for c in row.details.get("changes", ()) if c["protected"]]
    separate = True
    if protected:
        st.warning("You changed a protected statement. Look at it once more.")
        for change in protected:
            show_change(change["before"], change["after"])
        for item in row.details.get("altered", ()):
            st.error(plain(f"A figure is different: {item}"))
        separate = st.checkbox(
            "Yes, I want to change this protected statement, and the new wording is true",
            key=f"protected-{key}",
        )
    read = st.checkbox(
        f"I have read this {name}. Everything in it is true, and I want to use it for this job",
        key=f"read-version-{key}",
    )
    if st.button(
        f"Approve this {name}", type="primary", disabled=not (read and separate),
        key=f"approve-version-{key}",
    ):  # fmt: skip
        with saving(ws.session, "Approved for this job only."):
            approve_version(ws, row.id, protected_too=has_protected_changes(row))


def show_draft(ws: CandidateWorkspace, row: JobDocument) -> None:
    """A version that is not approved yet."""
    with st.container(border=True):
        st.markdown(f"**Version {row.version}, not approved yet**")
        if "changed" in row.details:
            changed, total = row.details["changed"], row.details["total"]
            st.write(
                f"{changed} of {total} words are different ({100 * changed / total:.1f}%). "
                f"Your limit is {ws.profile.tailoring.maximum_change:g}%."
            )
        if row.result is None:
            _paper(ws, row)
        else:
            _approval(ws, row)
        if st.button("Discard this version", key=f"discard-{ws.candidate.id}-{row.id}"):
            with saving(ws.session, "Discarded."):
                withdraw_version(ws, row.id)


def show_status(ws: CandidateWorkspace, job: Job, kind: str, otherwise: str) -> None:
    """What is used for this job now, and why."""
    current = approved_version(ws, job, kind)
    approved = [v for v in versions(ws, job, kind) if v.approved_at and v.ended_at is None]
    if current:
        left, middle, right = st.columns([5, 2, 2])
        left.success(
            f"Version {current.version} is used for this job. You approved it on "
            f"{current.approved_at.astimezone():%Y-%m-%d %H:%M}."
        )
        _read(ws, current.rendering_id, "Read it", f"read-used-{current.id}", middle)
        label = "Use my original" if kind == "resume" else "Do not use it"
        if right.button(label, key=f"withdraw-{current.id}"):
            with saving(ws.session, f"{label}: done."):
                withdraw_version(ws, current.id)
        return
    if approved:
        st.warning(plain(f"{version_problem(ws, approved[0])}. The approval has ended."))
    st.write(otherwise)


def newest_draft(ws: CandidateWorkspace, job: Job | None, kind: str) -> JobDocument | None:
    row = next(iter(versions(ws, job, kind)), None)
    return row if row and row.approved_at is None and row.ended_at is None else None


# --- Suggestions for the resume ---------------------------------------------------------


def _tick_all(keys: Iterable[str]) -> None:
    for key in keys:
        st.session_state[key] = True


def _own_changes(ws: CandidateWorkspace, job: Job) -> list[Change]:
    """The candidate's own wording. Kept on the page until a version is made."""
    base, original = original_resume(ws)
    # With the file in its name: a change belongs to the resume it was made for.
    store = f"own-{ws.candidate.id}-{job.id}-{base.sha256[:12]}"
    kept = [Change.model_validate(c) for c in st.session_state.get(store, [])]
    for number, change in enumerate(kept):
        with st.container(border=True):
            st.markdown("**Your own change**")
            show_change(change.before, change.after)
            if change.protected:
                st.warning("This statement is protected. You will be asked about it separately.")
            if st.button("Take it back", key=f"undo-{store}-{number}"):
                del st.session_state[store][number]
                st.rerun()
    with st.expander("Change something myself"):
        parts = {p.key: p.text for p in read_paragraphs(original) if p.simple}
        chosen = st.selectbox(
            "Which statement?", list(parts), format_func=lambda k: parts[k][:110], index=None,
            placeholder="Choose a statement", key=f"which-{store}",
        )  # fmt: skip
        if chosen:
            text = st.text_area("New wording", parts[chosen], key=f"wording-{store}-{chosen}")
            if st.button("Add my change", key=f"add-{store}"):
                try:
                    change = own_change(original, chosen, text, ws.facts("verified"))
                except ValueError as error:
                    st.error(str(error))
                else:
                    others = [c for c in kept if c.paragraph != chosen]
                    st.session_state[store] = [c.model_dump(mode="json") for c in (*others, change)]
                    st.rerun()
    return kept


def _suggestions(ws: CandidateWorkspace, job: Job) -> None:
    proposal = suggest_for(ws, job)
    accepted: list[Change] = []
    if not proposal.changes:
        st.info(plain(f"{proposal.reason.rstrip('.')}. {FALLBACK}"))
    keys = {c.id: f"use-{ws.candidate.id}-{job.id}-{c.id}" for c in proposal.changes}
    for change in proposal.changes:
        with st.container(border=True):
            st.write(plain(change.reason))
            show_change(change.before, change.after)
            if st.checkbox("Use this change", key=keys[change.id]):
                accepted.append(change)
    if proposal.too_many:
        st.caption(f"{proposal.too_many} more would exceed your limit, so they are not shown.")
    if len(keys) > 1:
        st.button(
            "Accept all of these", on_click=_tick_all, args=(list(keys.values()),),
            key=f"all-{ws.candidate.id}-{job.id}",
        )  # fmt: skip
    editable = ws.profile.tailoring.level >= 2 and _can_be_adapted(ws)
    accepted += _own_changes(ws, job) if editable else []
    if len(kept := without_replaced(accepted)) < len(accepted):
        st.warning(
            "You reworded a statement yourself, so the suggestions for the same statement are not "
            "used. Include them in your own wording if you want them."
        )
    accepted = kept
    if (proposal.changes or editable) and st.button(
        "Make this version", type="primary", disabled=not accepted,
        key=f"make-{ws.candidate.id}-{job.id}",
    ):  # fmt: skip
        with saving(ws.session, "Ready. Now look at the finished document."):
            make_resume(ws, job, accepted)


def _can_be_adapted(ws: CandidateWorkspace) -> bool:
    try:
        _, original = original_resume(ws)
        read_paragraphs(original)
    except (UnsupportedDocument, ValueError):
        return False
    return True


def resume_section(ws: CandidateWorkspace, job: Job) -> None:
    st.subheader("Resume recommendation")
    own = chosen_resume(ws)
    if ws.profile.resume_strategy == "original":
        show_status(
            ws, job, "resume",
            plain(f"Use original resume: {own.filename}") if own
            else "You have not uploaded a resume. See the page My resume.",
        )  # fmt: skip
        if own:
            st.caption("Your original-resume strategy does not initiate or select tailoring.")
        return

    show_status(
        ws, job, "resume",
        plain(f"Original available: {own.filename}") if own
        else "You have not uploaded a resume. See the page My resume.",
    )  # fmt: skip
    if own is None:
        return
    draft = newest_draft(ws, job, "resume")
    if draft:
        st.warning("Review required. This tailored resume is pending approval.")
        show_draft(ws, draft)
    cache = st.session_state.setdefault("resume-recommendations", {})
    key = recommendation_fingerprint(ws, job)
    recommendation = cache.get(key)
    if recommendation is None:
        recommendation = recommend_for(ws, job)
        cache[key] = recommendation
    st.markdown("### Résumé recommendation")
    if recommendation.outcome == "tailoring":
        st.success("Tailoring recommended")
        st.write("A small, evidence-supported change could make relevant experience easier to see.")
        st.write(recommendation.reason)
        st.caption(
            f"At most {recommendation.changed_percent:.1f}% of the words would change "
            f"against the original. Your limit is {ws.profile.tailoring.maximum_change:g}%."
        )
        with st.expander("Review suggested changes"):
            _suggestions(ws, job)
        if st.button("Use original resume", key=f"use-original-{ws.candidate.id}-{job.id}"):
            with saving(ws.session, "The original resume is used for future preparation."):
                current = approved_version(ws, job, "resume")
                if current:
                    withdraw_version(ws, current.id)
    elif recommendation.outcome == "unsafe":
        st.warning("Original résumé recommended because tailoring is unsafe")
        st.write(recommendation.reason)
    else:
        st.success("Use original resume")
        st.write(recommendation.reason)


# --- Cover letter -----------------------------------------------------------------------


def _write_letter(ws: CandidateWorkspace, job: Job) -> None:
    owner, facts = f"{ws.candidate.id}-{job.id}", ws.facts("verified")
    earlier = {d.id: d for d in supporting_documents(ws) if d.kind == LETTER}
    kinds = {"job": "Written for this job", "short": "The short standard letter"}
    left, right = st.columns(2)
    kind = left.radio("Which letter?", list(kinds), format_func=kinds.get, key=f"kind-{owner}")
    style = right.selectbox(
        "Use the style of an earlier letter", [None, *earlier], key=f"style-{owner}",
        format_func=lambda i: earlier[i].filename if i else "No, the usual style",
        help="Only the greeting, the ending and the length are taken, never its content.",
    )  # fmt: skip
    if kind == "short":
        draft = standard_letter(job, facts)
    else:
        try:
            chosen_style = earlier_style(ws, earlier.get(style))
        except (UnreadableResume, OSError) as error:
            st.error(str(error))
            return
        known = [r.text for r in results_for(job, facts)]
        suggested = [r.text for r in results_for(job, facts) if r.why][: chosen_style.results]
        chosen = st.multiselect(
            "Results to mention, word for word", known, suggested, key=f"results-{owner}",
            help="Those that share words with the posting are chosen first. Pick what fits best.",
        )  # fmt: skip
        draft = letter_for(job, facts, chosen_style, chosen)
    for reason in draft.reasons:
        st.caption(plain(reason))
    # A new draft gives a new box; otherwise the candidate's changes stay.
    text = st.text_area(
        "Your letter. You can change everything.", draft.text, height=420,
        key=f"letter-{owner}-{digest(draft.text)[:12]}",
    )  # fmt: skip
    checked = check_letter(text, job, facts)
    for warning in checked.warnings:
        st.warning(plain(warning))
    if checked.problems:
        st.error(
            plain(
                f"This cannot be used: {'; '.join(checked.problems)}. Correct it, or confirm it "
                "first on the page Additional information."
            )
        )
    if st.button(
        "Make this letter", type="primary", disabled=bool(checked.problems),
        key=f"make-letter-{owner}",
    ):  # fmt: skip
        with saving(ws.session, "Ready. Now look at the finished letter."):
            make_letter(ws, job, text)


def letter_section(ws: CandidateWorkspace, job: Job) -> None:
    st.subheader("Cover letter for this job")
    show_status(
        ws, job, "cover_letter",
        "No letter is used. If the employer requires one, the application waits for your approval.",
    )  # fmt: skip
    if draft := newest_draft(ws, job, "cover_letter"):
        show_draft(ws, draft)
    with st.expander("Write a cover letter"):
        _write_letter(ws, job)


# --- History ----------------------------------------------------------------------------


def version_list(ws: CandidateWorkspace) -> None:
    """Every version ever made, for all jobs."""
    jobs = {j.id: j for j in ws.jobs()}
    rows = list(ws.session.scalars(ws.query(JobDocument).order_by(JobDocument.id.desc())))
    st.subheader(f"Versions for single jobs ({len(rows)})")
    if not rows:
        st.write("None yet. Open an application to adapt your resume to that job.")
        return

    def state(row):
        if row.ended_at:
            return "Not used any more" if row.approved_at else "Discarded"
        if row.approved_at is None:
            return "Not approved"
        return version_problem(ws, row) or "In use"

    st.dataframe(
        [
            {
                "Job": f"{jobs[r.job_id].title} ({jobs[r.job_id].company or 'unknown'})"
                if r.job_id in jobs else "All jobs",
                "Document": NAMES[r.kind].capitalize(),
                "Version": r.version,
                "Made on": r.created_at.astimezone(),
                "Words changed": f"{100 * r.details['changed'] / r.details['total']:.1f}%"
                if "changed" in r.details else None,
                "Pages": (r.result or {}).get("pages"),
                "Status": state(r),
            }
            for r in rows
        ],
        hide_index=True,
    )  # fmt: skip
