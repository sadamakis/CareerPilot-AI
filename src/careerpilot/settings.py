"""Runtime settings: where data lives, which environment is active, and secrets."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import keyring
from platformdirs import user_data_path

from careerpilot import modes

ENVIRONMENTS = ("prod", "dev")
KNOWN_SECRETS = ("adzuna_app_id", "adzuna_app_key", "ai_api_key")


@dataclass(frozen=True)
class Settings:
    env: str
    data_dir: Path
    database_url: str

    @property
    def documents_dir(self) -> Path:
        return self.data_dir / "documents"

    @property
    def exports_dir(self) -> Path:
        return self.data_dir / "exports"


def load_settings(env: str | None = None) -> Settings:
    env = (env or os.environ.get("CAREERPILOT_ENV", "prod")).lower()
    if env not in ENVIRONMENTS:
        raise ValueError(f"CAREERPILOT_ENV must be one of {ENVIRONMENTS}, got {env!r}")
    if modes.PROBLEM:
        raise ValueError(modes.PROBLEM)
    root = os.environ.get("CAREERPILOT_DATA_DIR")
    base = Path(root) if root else user_data_path("CareerPilot", appauthor=False)
    data_dir = base / env
    data_dir.mkdir(parents=True, exist_ok=True)
    default_url = f"sqlite:///{(data_dir / 'careerpilot.db').as_posix()}"
    return Settings(env, data_dir, os.environ.get("CAREERPILOT_DATABASE_URL", default_url))


def _service(env: str) -> str:
    return f"CareerPilot/{env}"


def get_secret(settings: Settings, name: str) -> str | None:
    """Environment variables win (for servers/CI); otherwise use the OS credential store."""
    return os.environ.get(f"CAREERPILOT_{name.upper()}") or keyring.get_password(
        _service(settings.env), name
    )


def set_secret(settings: Settings, name: str, value: str) -> None:
    if name not in KNOWN_SECRETS:
        raise ValueError(f"Unknown secret {name!r}; expected one of {KNOWN_SECRETS}")
    keyring.set_password(_service(settings.env), name, value)
