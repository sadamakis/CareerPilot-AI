"""The two files to double-click. The download itself cannot be tested without the internet."""

import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from careerpilot.db import known_revisions, open_database

ROOT = Path(__file__).parents[1]
windows = pytest.mark.skipif(sys.platform != "win32", reason="Windows files")


def double_click(name, folder, data, path=None):
    environment = os.environ | {"LOCALAPPDATA": str(data), "PIP_NO_INDEX": "1"}
    if path is not None:
        environment["PATH"] = path
    return subprocess.run(
        [os.environ["COMSPEC"], "/d", "/c", str(folder / name)],
        env=environment, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300,
    )  # fmt: skip


@windows
def test_starting_before_installing_explains_what_to_do(tmp_path):
    result = double_click("Start CareerPilot.cmd", ROOT, tmp_path)
    assert result.returncode == 1 and "Install CareerPilot" in result.stdout


@windows
def test_a_missing_python_is_explained(tmp_path):
    system = str(Path(os.environ["SYSTEMROOT"]) / "System32")
    result = double_click("Install CareerPilot.cmd", ROOT, tmp_path, path=system)
    assert result.returncode == 1 and "Python 3.12 or later was not found" in result.stdout
    assert not (tmp_path / "CareerPilot").exists()


@windows
def test_starting_inside_a_zip_file_is_explained(tmp_path):
    shutil.copy(ROOT / "Install CareerPilot.cmd", tmp_path)
    result = double_click("Install CareerPilot.cmd", tmp_path, tmp_path / "data")
    assert result.returncode == 1 and "Extract All" in result.stdout


def test_the_files_change_no_settings_and_bypass_nothing():
    for name in ("Install CareerPilot.cmd", "Start CareerPilot.cmd"):
        content = (ROOT / name).read_bytes()
        assert content.count(b"\n") == content.count(b"\r\n")
        text = content.decode("ascii").lower()
        for word in ("executionpolicy", "powershell", "reg add", "setx", "runas", "trusted-host",
                     "careerpilot_mode", "netsh"):  # fmt: skip
            assert word not in text


# --- Updating the data ---


def old_database(path, revision):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    engine = create_engine(f"sqlite:///{path.as_posix()}")
    config = Config()
    config.set_main_option("script_location", "careerpilot:migrations")
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, revision)
    engine.dispose()


def revision_of(path):
    connection = sqlite3.connect(path)
    try:
        return connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    finally:
        connection.close()


def test_an_update_keeps_the_previous_data(tmp_path):
    path = tmp_path / "careerpilot.db"
    first = sorted(known_revisions())[0]
    old_database(path, first)
    for _ in range(2):  # The second time there is nothing to do.
        open_database(f"sqlite:///{path.as_posix()}").kw["bind"].dispose()
    [copy] = tmp_path.glob("*-before-update-*.db")
    assert revision_of(copy) == first != revision_of(path)


def test_an_older_program_does_not_touch_newer_data(tmp_path):
    path = tmp_path / "careerpilot.db"
    open_database(f"sqlite:///{path.as_posix()}").kw["bind"].dispose()
    connection = sqlite3.connect(path)
    connection.execute("UPDATE alembic_version SET version_num='9999'")
    connection.commit()
    connection.close()
    before = path.read_bytes()
    with pytest.raises(ValueError, match="newer CareerPilot"):
        open_database(f"sqlite:///{path.as_posix()}")
    assert path.read_bytes() == before
