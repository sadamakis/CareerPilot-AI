"""Stopping automation: for everyone at once, or for one candidate.

  * Emergency stop: a file named STOP in the data folder. It works for every candidate and every
    running program, even if the database is busy. Creating the file by hand has the same effect.
  * Pause: belongs to one candidate. The candidate can set it, and CareerPilot sets it itself
    after an uncertain outcome or several failures in a row. Only the candidate can lift it.

Both are checked again in the last step before sending. A request that has already left cannot be
called back.
"""

from __future__ import annotations

import os
from pathlib import Path

from careerpilot.db import ApplicationAttempt, AuditEvent
from careerpilot.settings import Settings
from careerpilot.workspace import CandidateWorkspace

MAX_FAILURES = 3
_PAUSED = "automation.paused"
_RESUMED = "automation.resumed"
# Not failures: a person is needed, or somebody pressed stop.
NOT_FAILURES = ("captcha", "stopped")


# --- Everyone ---------------------------------------------------------------------------


def stop_file(settings: Settings) -> Path:
    return settings.data_dir / "STOP"


def stop_everything(settings: Settings, reason: str = "") -> None:
    stop_file(settings).write_text(reason.strip(), encoding="utf-8")


def lift_emergency_stop(settings: Settings) -> bool:
    """Returns whether there was one."""
    try:
        stop_file(settings).unlink()
    except FileNotFoundError:
        return False
    return True


def emergency_stop(settings: Settings) -> str | None:
    try:
        os.stat(stop_file(settings))
    except FileNotFoundError:
        return None
    except OSError:
        pass  # If it cannot be checked, assume that it is there.
    return "The emergency stop is on, for all candidates"


# --- One candidate ----------------------------------------------------------------------


def _last_change(ws: CandidateWorkspace) -> AuditEvent | None:
    return ws.session.scalar(
        ws.query(AuditEvent)
        .where(AuditEvent.action.in_([_PAUSED, _RESUMED]))
        .order_by(AuditEvent.id.desc())
        .limit(1)
    )


def pause(ws: CandidateWorkspace, reason: str, actor: str = "candidate") -> None:
    ws.audit(actor, _PAUSED, detail={"reason": reason})
    ws.session.flush()


def resume(ws: CandidateWorkspace) -> None:
    """Only for the candidate's own action, never for the agent."""
    ws.audit("candidate", _RESUMED)
    ws.session.flush()


def pause_reason(ws: CandidateWorkspace) -> str | None:
    event = _last_change(ws)
    return event.detail["reason"] if event and event.action == _PAUSED else None


def stop_problem(ws: CandidateWorkspace) -> str | None:
    """Why nothing may be sent at the moment, or None."""
    if everyone := emergency_stop(ws.settings):
        return everyone
    reason = pause_reason(ws)
    return f"Automation is paused: {reason}" if reason is not None else None


def _failures_in_a_row(ws: CandidateWorkspace) -> int:
    """Since the last success, or since the candidate last resumed."""
    query = ws.query(ApplicationAttempt).where(ApplicationAttempt.outcome != "running")
    last = _last_change(ws)
    if last is not None:
        query = query.where(ApplicationAttempt.finished_at > last.at)
    count = 0
    for attempt in ws.session.scalars(
        query.order_by(ApplicationAttempt.finished_at.desc(), ApplicationAttempt.id.desc())
    ):
        if attempt.outcome == "submitted":
            break
        count += attempt.outcome == "failed" and attempt.failure not in NOT_FAILURES
    return count


def pause_if_needed(ws: CandidateWorkspace, outcome: str) -> None:
    """Called when an attempt has ended, in the same transaction."""
    if pause_reason(ws) is not None:
        return
    if outcome == "unknown":
        pause(ws, "It is uncertain whether the last application arrived", "agent")
    elif outcome == "failed" and _failures_in_a_row(ws) >= MAX_FAILURES:
        pause(ws, f"{MAX_FAILURES} applications in a row failed", "agent")
