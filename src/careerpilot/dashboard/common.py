"""Small helpers shared by the pages.

Streamlit keeps what was typed or uploaded as long as an input looks the same. So every form, and
every input outside a form, needs a key with the candidate's ID; see `test_dashboard_isolation.py`.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager

import streamlit as st
from pydantic import ValidationError


def readable(text: str | None) -> str:
    return (text or "").replace("_", " ").capitalize()


# The stored names are for the program and the log.
_STATUS = {
    "new": "New",
    "needs description": "Description missing",
    "exception": "Needs you",
    "authorized": "Approved, not sent yet",
    "applying": "Being sent",
    "submitting": "Being sent",
    "needs_verification": "Needs a check by you",
    "failed": "Did not work",
    "submission_unknown": "Not sure it arrived",
    "handed_over": "You are applying",
}


def status_name(state: str) -> str:
    return _STATUS.get(state, readable(state))


def open_page(name: str) -> None:
    """Go to another page of the dashboard."""
    st.session_state["go_to"] = name
    st.rerun()


def plain(text: str) -> str:
    """Escape employer-supplied text so it cannot inject Markdown links or images."""
    # Web addresses become links even if they are escaped. An invisible character prevents it.
    text = re.sub(r"(?<=:)(?=//)|(?<=www)(?=\.)", "\u2060", text, flags=re.I)
    for character in "\\`*_[]<>#$~|:!":
        text = text.replace(character, "\\" + character)
    return text


@contextmanager
def saving(ws_session, message: str) -> Iterator[None]:
    """Commit and refresh the page, or show the problem and change nothing."""
    try:
        yield
    except ValidationError as error:
        ws_session.rollback()
        for issue in error.errors():
            unknown = issue["type"] == "extra_forbidden"
            text = "CareerPilot does not know this setting. Check its spelling and indentation"
            st.error(f"{'.'.join(map(str, issue['loc']))}: {text if unknown else issue['msg']}")
        return
    except (ValueError, LookupError) as error:
        ws_session.rollback()
        st.error(str(error))
        return
    ws_session.commit()
    st.session_state["flash"] = message
    st.rerun()


def lines(text: str) -> list[str]:
    """The entries of a list that is typed one per line."""
    return list(dict.fromkeys(line.strip() for line in text.splitlines() if line.strip()))
