"""Execution modes: OFFLINE is the default, covers the whole process, and no candidate can lift it."""

import os
import socket
import subprocess
import sys
from datetime import date

import pytest

from careerpilot import modes
from careerpilot.automation.runner import SITES, Site, _launch, _open_page
from careerpilot.cli import main
from careerpilot.modes import Mode, ModeError, is_local, read_mode, submission_problem
from careerpilot.policy import FormReport, decide
from careerpilot.schemas import EvaluationResult
from careerpilot.sites import SIMULATED, platforms
from careerpilot.sources.http import make_client
from careerpilot.workflow import request_authorization

NAMED = {"CAREERPILOT_MODE_AUTHORIZED_BY": "Someone, ticket 1"}

# Each line would contact something outside. 192.0.2.1 and .invalid are reserved and lead nowhere.
ATTEMPTS = """
import careerpilot, asyncio, socket, httpx, urllib.request
A = ("192.0.2.1", 80)
attempts = {
    "tcp": lambda: socket.socket().connect(A),
    "tcp without errors": lambda: socket.socket().connect_ex(A),
    "udp": lambda: socket.socket(type=socket.SOCK_DGRAM).sendto(b"x", A),
    "udp connect": lambda: socket.socket(type=socket.SOCK_DGRAM).connect(A),
    "name lookup": lambda: socket.getaddrinfo("careerpilot.invalid", 80),
    "old name lookup": lambda: socket.gethostbyname("careerpilot.invalid"),
    "reverse lookup": lambda: socket.gethostbyaddr("127.0.0.2"),
    "address name": lambda: socket.getnameinfo(("127.0.0.2", 80), 0),
    "httpx": lambda: httpx.get("http://careerpilot.invalid", trust_env=False),
    "urllib": lambda: urllib.request.urlopen("http://192.0.2.1", timeout=1),
    "asyncio": lambda: asyncio.run(asyncio.open_connection(*A)),
    "asyncio by name": lambda: asyncio.run(asyncio.open_connection("careerpilot.invalid", 80)),
}
for name, attempt in attempts.items():
    try:
        attempt()
        print("REACHED", name)
    except Exception as error:
        text = str(error) + str(error.__cause__) + str(getattr(error, "reason", ""))
        print("refused" if "OFFLINE" in text else "OTHER " + text, name)
server = socket.create_server(("127.0.0.1", 0))
socket.create_connection(server.getsockname()).close()
print("local works")
"""


def python(code, **variables):
    """Run in a new process, without the protection the tests add themselves."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("CAREERPILOT_MODE")}
    return subprocess.run(
        [sys.executable, "-c", code],
        env=env | variables,
        capture_output=True,
        text=True,
        timeout=60,
    )


# --- The lock ---


def test_a_new_process_can_only_reach_this_computer():
    result = python(ATTEMPTS)
    lines = result.stdout.splitlines()
    assert result.returncode == 0, result.stderr
    assert lines[-1] == "local works"
    assert len(lines) == 13
    assert [line for line in lines[:-1] if not line.startswith("refused")] == []


@pytest.mark.parametrize(
    "variables",
    [
        {},
        {"CAREERPILOT_MODE": "offline"},
        {"CAREERPILOT_MODE": "testing"},  # Nobody named as having authorized it.
        {"CAREERPILOT_MODE": "production"},
        {"CAREERPILOT_MODE": "production", "CAREERPILOT_MODE_AUTHORIZED_BY": "  "},
        {"CAREERPILOT_MODE": "anything else", **NAMED},
    ],
)
def test_anything_unclear_stays_locked(variables):
    code = "import careerpilot, socket\nsocket.socket().connect(('192.0.2.1', 80))"
    result = python(code, **variables)
    assert result.returncode == 1 and "ModeError" in result.stderr


def test_the_lock_cannot_be_lifted_while_running():
    code = """
import careerpilot, socket
from careerpilot import modes
modes._MODE = modes.Mode.PRODUCTION; modes._enforced = False; modes.enforce()
socket.socket().connect(('192.0.2.1', 80))
"""
    assert "ModeError" in python(code).stderr


def test_leaving_offline_takes_two_steps():
    assert read_mode({}) == (Mode.OFFLINE, None)
    mode, problem = read_mode({"CAREERPILOT_MODE": "testing"})
    assert mode is Mode.OFFLINE and "AUTHORIZED_BY" in problem
    assert read_mode({"CAREERPILOT_MODE": "Testing", **NAMED}) == (Mode.TESTING, None)
    assert read_mode({"CAREERPILOT_MODE": "x", **NAMED})[0] is Mode.OFFLINE


def test_a_wrong_setting_is_reported(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(modes, "PROBLEM", "TESTING also needs a name")
    assert main(["candidates"]) == 2
    assert "also needs" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("host", "local"),
    [
        ("127.0.0.1", True), ("127.0.0.2", True), ("::1", True), ("[::1]", True), ("localhost", True),
        (None, True), (b"127.0.0.1", True), ("0.0.0.0", False), ("10.0.0.1", False),
        ("localhost.example.com", False), ("127.0.0.1.example.com", False), ("2130706433", False),
        ("intranet", False),
    ],
)  # fmt: skip
def test_what_counts_as_this_computer(host, local):
    assert is_local(host) == local


# --- Every integration ---


def test_every_integration_explains_that_it_is_offline(monkeypatch, tmp_path, capsys, example):
    with pytest.raises(ModeError, match="OFFLINE"):
        make_client()
    outside = Site("x", frozenset({"jobs.example.com"}), "c", "r")
    with pytest.raises(ModeError, match="jobs.example.com"), _open_page(outside, 1000):
        pass
    with pytest.raises(ModeError):
        _launch(None, hosts=frozenset({"127.0.0.1", "files.example.com"}))
    assert all(is_local(h) for s in SITES.values() for h in s.hosts | s.upload_hosts)


def test_commands_offline(ws, settings, monkeypatch, capsys):
    monkeypatch.setenv("CAREERPILOT_ENV", "dev")
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(settings.data_dir.parent))
    monkeypatch.setenv("CAREERPILOT_DATABASE_URL", settings.database_url)
    for command in (["discover"], ["assess", "--boards", "x"], ["readiness", "--read-forms", "1"]):
        assert main([command[0], "alex-example", *command[1:]]) == 2
        assert "CareerPilot is OFFLINE" in capsys.readouterr().err
    # A link can still be saved; it is just not read.
    assert main(["add", "alex-example", "https://boards.greenhouse.io/acme/jobs/5"]) == 0
    assert "only the link was saved" in capsys.readouterr().out


# --- What may be submitted ---


@pytest.mark.parametrize(
    ("mode", "simulated", "allowed"),
    [
        (Mode.OFFLINE, True, True),
        (Mode.OFFLINE, False, False),
        (Mode.TESTING, True, False),
        (Mode.TESTING, False, False),
        (Mode.PRODUCTION, True, False),
        (Mode.PRODUCTION, False, True),
    ],
)
def test_submitting_by_mode(mode, simulated, allowed):
    assert (submission_problem(mode, simulated=simulated) is None) == allowed


def test_a_candidate_cannot_override_the_mode(ws, authorize, application, prepared, monkeypatch):
    """Everything else allows it, and the candidate wants it."""
    prepared(application)
    monkeypatch.setattr(modes, "current", lambda: Mode.TESTING)
    decision = request_authorization(ws, application.id)
    assert [p.category for p in decision.problems] == ["mode"]
    monkeypatch.undo()


def test_a_real_platform_stays_closed_offline_even_with_permission(ws, authorize, application):
    """Everything else allows it, or is judged separately."""
    authorize(allowed_platforms=["greenhouse"])
    decision = decide(
        ws.profile.authorization,
        EvaluationResult.model_validate(application.job.evaluation.result),
        platform="greenhouse", employer="acme", package_problems=[], form=FormReport(),
        form_inspected=True, submitted_today=0, duplicates=[], employer_limits=[],
        today=date.today(),
    )  # fmt: skip
    assert "mode" in {p.category for p in decision.problems}


def test_only_known_pretend_platforms_count_as_simulated():
    assert SIMULATED == {"testsite"} and platforms().keys() >= SIMULATED
    assert socket.gethostname()  # Knowing our own name is not a lookup.
