"""What this installation of CareerPilot may do, whatever a candidate prefers.

    OFFLINE     Only this computer. Only simulated applications. The default.
    TESTING     Approved outside services may be read. Nothing is ever submitted.
    PRODUCTION  Real applications, where every other rule allows them.

The mode is fixed when the program starts and belongs to the installation, not to a candidate. A
candidate's rules can only restrict it further.

OFFLINE is enforced for the whole process, not only where our own code remembers to ask: Python
refuses every connection and name lookup before it is made, including those of libraries.
"""

from __future__ import annotations

import ipaddress
import os
import sys
from collections.abc import Iterable
from enum import StrEnum


class Mode(StrEnum):
    OFFLINE = "offline"
    TESTING = "testing"
    PRODUCTION = "production"


class ModeError(PermissionError):
    """Refused by the execution mode. Nothing was sent."""


VARIABLE = "CAREERPILOT_MODE"
# Leaving OFFLINE takes a second, deliberate step: a note of who authorized it.
AUTHORIZATION = "CAREERPILOT_MODE_AUTHORIZED_BY"


def read_mode(environment: dict[str, str]) -> tuple[Mode, str | None]:
    """The mode, and what is wrong with the settings. Anything unclear means OFFLINE."""
    text = environment.get(VARIABLE, "").strip().lower()
    if not text:
        return Mode.OFFLINE, None
    try:
        mode = Mode(text)
    except ValueError:
        return Mode.OFFLINE, f"{VARIABLE} must be one of {', '.join(Mode)}"
    if mode is not Mode.OFFLINE and not environment.get(AUTHORIZATION, "").strip():
        return Mode.OFFLINE, f"{mode.upper()} also needs {AUTHORIZATION}, naming who authorized it"
    return mode, None


_MODE, PROBLEM = read_mode(dict(os.environ))


def current() -> Mode:
    return _MODE


def is_local(host: object) -> bool:
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if host is None or host in ("", "localhost"):
        return True
    try:
        return ipaddress.ip_address(str(host).strip("[]").partition("%")[0]).is_loopback
    except ValueError:
        return False


def require_network(purpose: str) -> None:
    """Explain early and clearly, instead of failing on the first connection."""
    if current() is Mode.OFFLINE:
        raise ModeError(f"CareerPilot is OFFLINE, so {purpose} is not available")


def require_hosts(hosts: Iterable[str]) -> None:
    outside = sorted(h for h in hosts if not is_local(h))
    if outside:
        require_network(f"contacting {', '.join(outside)}")


def submission_problem(mode: Mode, *, simulated: bool) -> str | None:
    """Why this mode does not allow submitting, or None if it does."""
    if mode is Mode.OFFLINE and not simulated:
        return "CareerPilot is OFFLINE: only simulated applications can be submitted"
    if mode is Mode.TESTING:
        return "CareerPilot is in TESTING mode: nothing can be submitted"
    if mode is Mode.PRODUCTION and simulated:
        return "Simulated applications are not mixed with real ones in PRODUCTION mode"
    return None


# --- Enforcement ------------------------------------------------------------------------


def _refuse(host: object) -> None:
    raise ModeError(f"CareerPilot is OFFLINE and refused to contact {host}")


def _check_address(address: object) -> None:
    # Other address families, such as local pipes, are not tuples.
    if isinstance(address, tuple) and not is_local(address[0]):
        _refuse(address[0])


def _hook(event: str, args: tuple) -> None:
    if not event.startswith("socket."):
        return
    if event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
        _check_address(args[1])
    elif event in ("socket.getaddrinfo", "socket.gethostbyname"):
        if not is_local(args[0]):
            _refuse(args[0])
    elif event in ("socket.gethostbyaddr", "socket.getnameinfo"):
        # Asking for the name of an address can reach a name server even for our own address.
        _refuse(args[0])


_enforced = False


def enforce() -> None:
    """Lock the process to this computer if OFFLINE. It cannot be undone while it runs."""
    global _enforced
    if _enforced or _MODE is not Mode.OFFLINE:
        return
    _enforced = True
    sys.addaudithook(_hook)
    if sys.platform == "win32":
        # asyncio connects through another Windows interface that the hook does not see.
        from asyncio import windows_events

        original = windows_events.IocpProactor.connect

        def connect(self, connection, address):
            _check_address(address)
            return original(self, connection, address)

        windows_events.IocpProactor.connect = connect
