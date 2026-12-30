"""Reviewing, correcting, confirming and adding facts, one small form per kind of fact."""

from __future__ import annotations

from datetime import date

import streamlit as st
from pydantic import TypeAdapter

from careerpilot.answers import load_categories, needs_country
from careerpilot.dashboard.common import lines, plain, readable, saving
from careerpilot.db import Fact
from careerpilot.places import countries_in
from careerpilot.resume import doubts
from careerpilot.schemas import FactContent
from careerpilot.services import evaluate_jobs
from careerpilot.workspace import CandidateWorkspace

_CONTENT = TypeAdapter(FactContent)
KINDS = {
    "contact": "Contact details",
    "experience": "Job",
    "skill": "Skill",
    "education": "Education",
    "certification": "Certificate",
    "professional_development": "Professional development",
    "publication": "Publication",
    "professional_link": "Professional link",
    "professional_membership": "Professional membership",
    "project": "Project",
    "needs_classification": "Needs classification",
    "industry": "Industry you have worked in",
    "accomplishment": "Accomplishment",
    "statement": "Sentence to reuse",
    "residence": "Where you live",
    "work_authorization": "Work rights",
    "employer_record": "Everyone you worked for",
    "availability": "When you can start",
    "salary_expectation": "Salary to tell employers",
    "answer": "Saved answer",
}
# Kept in one place; there can only be one of each, and the Answers page creates them.
_NOT_ADDED_HERE = (
    "contact", "residence", "employer_record", "availability", "salary_expectation",
    "work_authorization", "answer", "accomplishment", "statement",
)  # fmt: skip
_STATUS = {"unverified": "To check", "verified": "Confirmed", "rejected": "Not used"}
_MONTHS = (
    "January February March April May June July August September October November December".split()
)
_LEVELS = {
    "secondary": "High school",
    "associate": "Associate",
    "bachelor": "Bachelor",
    "master": "Master",
    "doctorate": "Doctorate",
}
_CLASSIFY_TO = {
    "Job": "experience",
    "Education": "education",
    "Certificate": "certification",
    "Professional development": "professional_development",
    "Publication": "publication",
    "Professional link": "professional_link",
    "Skill": "skill",
}
_LABELS = {
    "title": "Job title", "company": "Employer", "start": "From", "end": "Until",
    "employment_status": "Employment status",
    "people_managed": "People you led", "domains": "Fields of work",
    "responsibilities": "Responsibilities", "leadership": "Leadership experience",
    "technologies": "Technologies", "methodologies": "Methodologies",
    "highlights": "Accomplishments",
    "years": "Years of experience", "aliases": "Other names", "level": "Degree", "field": "Subject",
    "institution": "School", "links": "Web links", "authorized": "May work there",
    "start_year": "Start year", "completion_year": "Completion year", "end_year": "End year",
    "text": "Your words", "use": "Used in", "needs_sponsorship": "Needs sponsorship",
    "complete": "The list is complete",
    "organization": "Issuing organization",
    "issue_date": "Issue date",
    "expiration_date": "Expiration date",
    "credential_id": "Credential ID",
    "verification_url": "Verification URL",
    "course_title": "Course title",
    "provider": "Provider",
    "completion_date": "Completion date",
    "topics": "Topics",
    "certificate_status": "Certificate status",
    "authors": "Authors",
    "year": "Year",
    "publication_name": "Journal or publisher",
    "citation": "Original citation",
    "volume": "Volume",
    "issue": "Issue",
    "pages": "Pages",
    "doi": "DOI",
    "url": "URL",
    "publication_type": "Publication type",
    "label": "Link type",
    "section": "Section",
    "role": "Role",
    "status": "Status",
    "description": "Description",
    "accomplishments": "Accomplishments",
}  # fmt: skip


def _shown(key: str, value: object) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if key in ("start", "end"):
        return f"{_MONTHS[int(value[5:7]) - 1]} {value[:4]}"
    if key == "level":
        return _LEVELS.get(value, value)
    if isinstance(value, float):
        return f"{value:,g}"
    return "; ".join(map(str, value)) if isinstance(value, list) else str(value)


def describe_values(values: dict | tuple) -> list[tuple[str, ...]]:
    """Details in plain words: (label, value), or (label, before, after) for changes."""

    def shown(key, value):
        if key == "end" and value is None:
            return "today"
        return "nothing" if value in (None, [], "") else _shown(key, value)

    def label(key):
        return _LABELS.get(key, readable(key))

    if isinstance(values, tuple):
        return [(label(k), shown(k, a), shown(k, b)) for k, a, b in values]
    skipped = ("kind", "title", "name")
    return [
        (label(k), _shown(k, v))
        for k, v in values.items()
        if k not in skipped and v not in (None, [], "")
    ]


def headline(content: dict) -> str:
    kind = content["kind"]
    if kind == "answer":
        return content["question"] or f"Any question about: {content['topic']}"
    return (
        content.get("title") or content.get("name") or content.get("course_title")
        or content.get("country") or KINDS[kind]
    )


def _month(columns, label: str, value: str | None) -> str:
    month = columns[0].selectbox(
        f"{label}: month", range(1, 13), int(value[5:7]) - 1 if value else 0,
        format_func=lambda m: _MONTHS[m - 1],
    )  # fmt: skip
    year = columns[1].number_input(
        f"{label}: year", 1950, date.today().year + 1, int(value[:4]) if value else 2020
    )
    return f"{year}-{month:02d}"


def _fields(kind: str, now: dict) -> dict:
    """The inputs for one kind of fact, filled with what is known. Returns what was entered."""

    def text(label, key, place=st, **options):
        return (place.text_input(label, str(now.get(key) or ""), **options) or "").strip() or None

    def listing(label, key, **options):
        return lines(st.text_area(f"{label}, one per line", "\n".join(now.get(key) or [])))

    left, right = st.columns(2)
    match kind:
        case "experience":
            values = {"title": text("Job title", "title", left)}
            values["company"] = text("Employer", "company", right)
            values["employment_status"] = text(
                "Employment status, if known (for example, full-time or contract)",
                "employment_status",
            )
            values["start"] = _month((left, right), "Started", now.get("start"))
            present = st.checkbox("I still work here", now.get("end") is None)
            left, right = st.columns(2)
            end = _month((left, right), "Ended", now.get("end"))
            values["end"] = None if present else end
            values["people_managed"] = st.number_input(
                "How many people did you lead? 0 if none", 0, None, now.get("people_managed"),
                placeholder="Not stated",
            )  # fmt: skip
            values["domains"] = listing("Fields of work, for example analytics", "domains")
            values["responsibilities"] = listing("Responsibilities", "responsibilities")
            values["leadership"] = listing("Leadership experience", "leadership")
            values["technologies"] = listing("Technologies used", "technologies")
            values["methodologies"] = listing("Methods and methodologies", "methodologies")
            values["highlights"] = listing("Accomplishments and results", "highlights")
            return values
        case "skill":
            return {
                "name": text("Skill", "name", left),
                "years": right.number_input(
                    "Years of experience", 0.0, 80.0, now.get("years"), 1.0, "%g",
                    placeholder="Not stated",
                ),
                "aliases": listing("Other names for it", "aliases"),
            }  # fmt: skip
        case "education":
            levels = list(_LEVELS)
            return {
                "level": left.selectbox(
                    "Degree", levels, levels.index(now.get("level", "bachelor")),
                    format_func=_LEVELS.get,
                ),
                "field": text("Subject", "field", right),
                "institution": text("School", "institution"),
                "start_year": text("Start year", "start_year"),
                "completion_year": text("Completion year", "completion_year"),
            }  # fmt: skip
        case "certification":
            return {
                "name": text("Credential name", "name"),
                "aliases": listing("Other names for it", "aliases"),
                "organization": text("Issuing organization", "organization"),
                "issue_date": text("Issue date", "issue_date"),
                "expiration_date": text("Expiration date", "expiration_date"),
                "credential_id": text("Credential ID", "credential_id"),
                "verification_url": text("Verification URL", "verification_url"),
            }
        case "professional_development":
            return {
                "course_title": text("Course title", "course_title"),
                "provider": text("Provider", "provider"),
                "completion_year": text("Completion year", "completion_year"),
                "completion_date": text("Completion date", "completion_date"),
                "topics": listing("Topics, one per line", "topics"),
                "certificate_status": text("Certificate status", "certificate_status"),
            }
        case "publication":
            return {
                "title": text("Title", "title"),
                "citation": text("Original citation", "citation"),
                "authors": listing("Authors, one per line", "authors"),
                "year": text("Year", "year"),
                "publication_name": text("Journal, conference or publisher", "publication_name"),
                "volume": text("Volume", "volume"),
                "issue": text("Issue", "issue"),
                "pages": text("Page range", "pages"),
                "doi": text("DOI", "doi"),
                "url": text("URL", "url"),
                "publication_type": text("Publication type", "publication_type") or "article",
            }
        case "professional_link":
            return {
                "label": text("Link type", "label"),
                "url": text("URL", "url"),
            }
        case "professional_membership":
            return {
                "name": text("Association or membership", "name"),
                "role": text("Your role", "role"),
                "start_year": text("Start year", "start_year"),
                "end_year": text("End year", "end_year"),
                "status": text("Status", "status"),
            }
        case "project":
            return {
                "name": text("Project name", "name"),
                "role": text("Your role", "role"),
                "start_year": text("Start year", "start_year"),
                "end_year": text("End year", "end_year"),
                "description": st.text_area(
                    "What the project involved", now.get("description") or ""
                ),
                "technologies": listing("Technologies and methods", "technologies"),
                "accomplishments": listing("What the project achieved", "accomplishments"),
                "url": text("Project URL", "url"),
            }
        case "needs_classification":
            return {
                "text": text("Text", "text"),
                "section": text("Section", "section"),
            }
        case "industry":
            return {
                "name": text("Name", "name"),
                "aliases": listing("Other names for it", "aliases"),
            }
        case "accomplishment":
            return {
                "text": text("What you achieved", "text"),
                "company": text("Employer, if it belongs to one", "company"),
            }
        case "statement":
            uses = ["letter", "summary"]
            return {
                "text": text("Your sentence", "text"),
                "use": st.selectbox("Used in", uses, uses.index(now.get("use", "letter"))),
            }
        case "contact":
            return {
                "name": text("Name", "name", left),
                "email": text("Email", "email", right),
                "phone": text("Phone", "phone", left),
                "location": text("Place", "location", right),
                "links": listing("Web links", "links"),
            }
        case "residence":
            return {
                "city": text("City", "city", left),
                "state": text("State or province", "state", right),
                "country": text("Country", "country", left),
                "postal_code": text("Postal code", "postal_code", right),
                "street": text("Street address", "street"),
            }
        case "work_authorization":
            return {
                "country": text("Country", "country"),
                "authorized": st.checkbox("I may legally work there", now.get("authorized", False)),
                "needs_sponsorship": st.checkbox(
                    "I need sponsorship, now or later", now.get("needs_sponsorship", False)
                ),
            }
        case "employer_record":
            return {
                "employers": listing("Everyone you have worked for", "employers"),
                "complete": st.checkbox("This list is complete", now.get("complete", False)),
            }
        case "availability":
            return {
                "notice_period": text("Notice period", "notice_period", left),
                "earliest_start": text("Earliest start", "earliest_start", right),
            }
        case "salary_expectation":
            periods = ["year", "month", "day", "hour"]
            return {
                "amount": left.number_input("Amount", 0.0, None, now.get("amount"), 1000.0, "%.0f"),
                "currency": text("Currency", "currency", right) or "USD",
                "period": st.selectbox("Per", periods, periods.index(now.get("period", "year"))),
            }
        case "answer":
            topics = [None, *(c.name for c in load_categories() if c.reusable)]
            if now.get("topic") not in topics:
                topics.append(now["topic"])
            values = {
                "question": text("Question, exactly as the form asks it", "question") or "",
                "topic": st.selectbox(
                    "Or a topic, to cover all usual wordings",
                    topics,
                    topics.index(now.get("topic")),
                ),
                "answer": text("Your answer", "answer"),
                "alternatives": listing("Other acceptable answers", "alternatives"),
                "countries": listing("Only for jobs in these countries", "countries"),
                "employers": listing("Only for these employers", "employers"),
            }
            return values
    raise ValueError(f"Unknown kind of fact: {kind}")


def _content(kind: str, values: dict) -> FactContent:
    required = (
        "title",
        "company",
        "name",
        "institution",
        "city",
        "country",
        "answer",
        "amount",
        "text",
    )
    for key in required:
        if key == "company" and kind == "accomplishment":
            continue
        if key in values and not values[key]:
            raise ValueError(f"Fill in: {_LABELS.get(key, readable(key))}")
    if kind == "work_authorization" and not countries_in(values["country"]):
        raise ValueError("Enter a country by its usual name")
    if kind == "answer" and needs_country(values["question"]):
        if not countries_in(", ".join(values["countries"])):
            raise ValueError("Say in which countries this answer is true")
    year_fields = {
        "education": ("start_year", "completion_year"),
        "professional_membership": ("start_year", "end_year"),
        "project": ("start_year", "end_year"),
        "professional_development": ("completion_year",),
        "publication": ("year",),
    }.get(kind, ())
    for key in year_fields:
        if values.get(key):
            try:
                values[key] = int(values[key])
            except ValueError as error:
                raise ValueError(f"{_LABELS.get(key, readable(key))} must be a four-digit year") \
                    from error
        elif key in values:
            values[key] = None
    if kind == "project" and not (values.get("description") or values.get("accomplishments")):
        raise ValueError("Add a project description or at least one accomplishment")
    return _CONTENT.validate_python({"kind": kind, **values})


def _card(ws: CandidateWorkspace, fact: Fact) -> None:
    content, editing = fact.content, f"correcting-{ws.candidate.id}"
    with st.container(border=True):
        st.markdown(f"**{plain(headline(content))}** · {KINDS[fact.kind]}")
        st.caption(f"My Facts ID: {fact.id}")
        if st.session_state.get(editing) == fact.id:
            with st.form(f"correct-{fact.id}"):
                values = _fields(fact.kind, content)
                save, cancel, _ = st.columns([2, 1, 3])
                if cancel.form_submit_button("Cancel"):
                    del st.session_state[editing]
                    st.rerun()
                if save.form_submit_button("Save. This is true", type="primary"):
                    with saving(ws.session, "Corrected. Jobs have been scored again."):
                        ws.correct_fact(fact.id, _content(fact.kind, values))
                        evaluate_jobs(ws)
                        del st.session_state[editing]
            return
        for key, value in content.items():
            if key != "kind" and value not in (None, [], "", headline(content)):
                st.caption(plain(f"{_LABELS.get(key, readable(key))}: {_shown(key, value)}"))
        if fact.kind == "needs_classification":
            kind_label = st.selectbox(
                "Change category",
                list(_CLASSIFY_TO),
                key=f"change-category-{fact.id}",
            )
            if st.button("Use this category", key=f"classify-{fact.id}"):
                kind = _CLASSIFY_TO[kind_label]
                text = content["text"]
                by_kind = {
                    "skill": {"kind": "skill", "name": text},
                    "certification": {"kind": "certification", "name": text},
                    "professional_development": {
                        "kind": "professional_development",
                        "course_title": text,
                    },
                    "publication": {"kind": "publication", "title": text, "year": None},
                    "professional_link": {
                        "kind": "professional_link",
                        "label": "Professional website",
                        "url": text,
                    },
                }
                if kind not in by_kind:
                    st.warning("Education and jobs need a separate correction form.")
                else:
                    with saving(ws.session, "Category changed. Jobs have been scored again."):
                        ws.reclassify_fact(fact.id, _CONTENT.validate_python(by_kind[kind]))
                        evaluate_jobs(ws)
        if fact.status == "unverified":
            for doubt in doubts(_CONTENT.validate_python(content)):
                st.warning(doubt)
        confirm, correct, reject, _ = st.columns([2, 2, 2, 5])
        if fact.status != "verified" and confirm.button("Confirm", key=f"yes-{fact.id}"):
            with saving(ws.session, "Confirmed."):
                ws.set_fact_status(fact.id, "verified")
                evaluate_jobs(ws)
        if fact.status != "rejected":
            if correct.button("Correct", key=f"correct-button-{fact.id}"):
                st.session_state[editing] = fact.id
                st.rerun()
            if reject.button("Not true", key=f"no-{fact.id}"):
                with saving(ws.session, "This is no longer used."):
                    ws.set_fact_status(fact.id, "rejected")
                    evaluate_jobs(ws)


def _add(ws: CandidateWorkspace) -> None:
    kinds = [k for k in KINDS if k not in _NOT_ADDED_HERE]
    with st.expander("Add something that is missing"):
        kind = st.selectbox(
            "What do you want to add?", kinds, format_func=KINDS.get, key=f"add-{ws.candidate.id}"
        )
        with st.form(f"add-{ws.candidate.id}-{kind}", clear_on_submit=True):
            values = _fields(kind, {})
            if st.form_submit_button("Add. This is true", type="primary"):
                with saving(ws.session, "Added. Jobs have been scored again."):
                    content = _content(kind, values)
                    if kind == "skill" and "," in (values.get("name") or ""):
                        names = [p.strip() for p in values["name"].split(",") if p.strip()]
                        st.info(f"I found {len(names)} skills. Each will be reviewed separately.")
                        for name in names:
                            ws.confirm_fact(
                                _CONTENT.validate_python({"kind": "skill", "name": name}),
                                "facts-page",
                            )
                    else:
                        ws.confirm_fact(content, "facts-page")
                    evaluate_jobs(ws)
    st.caption(
        "Address, work rights, salary and saved answers are on the page My answers. "
        "Accomplishments from other documents are on the page Additional information."
    )


def facts_page(ws: CandidateWorkspace) -> None:
    st.caption(
        "CareerPilot only uses what you have confirmed. If you change something, applications that "
        "were prepared with the old version have to be prepared again."
    )
    counts = {s: len(ws.facts(s)) for s in _STATUS}
    status = st.segmented_control(
        "Show", list(_STATUS), default="unverified" if counts["unverified"] else "verified",
        format_func=lambda s: f"{_STATUS[s]} ({counts[s]})", key=f"facts-{ws.candidate.id}",
    )  # fmt: skip
    facts = ws.facts(status) if status else ws.facts()
    if not facts:
        st.info("Nothing here.")
    if status == "unverified" and len(facts) > 1:
        read = st.checkbox("I have read everything below", key=f"read-all-{ws.candidate.id}")
        if st.button(f"Confirm all {len(facts)}", disabled=not read):
            with saving(ws.session, "Everything is confirmed."):
                for fact in facts:
                    ws.set_fact_status(fact.id, "verified")
                evaluate_jobs(ws)
    order = list(KINDS)
    for fact in sorted(facts, key=lambda f: order.index(f.kind)):
        _card(ws, fact)
    _add(ws)
