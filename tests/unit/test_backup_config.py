"""Unit tests for the backup startup configuration (database-backup task 2.1).

Pins the environment contract of `app.backup.config.BackupConfig` (design
§Configuration and precedence; spec "Backup configuration fails fast at
startup"). The API these tests fix, which task 2.2 must implement:

- `BackupConfig.from_env(env)` reads a `Mapping[str, str]` and returns
  `BackupConfig | None`.
- `CREPOS_BACKUP_DIR` unset (or empty) -> `None`: backups disabled, even when
  `CREPOS_BACKUP_CADENCE` / `CREPOS_OFFSITE` are present.
- Set, it is validated: a missing or unwritable directory raises `ValueError`
  naming `CREPOS_BACKUP_DIR` and the fix.
- `CREPOS_BACKUP_CADENCE` defaults to `daily`, accepts `hourly`, and anything
  else is refused naming `CREPOS_BACKUP_CADENCE` and both accepted values.
- `CREPOS_OFFSITE` is optional (`offsite_destination` is `None` when unset);
  a configured destination requires `rsync` on `PATH`, else startup fails
  naming `CREPOS_OFFSITE`. Remote reachability is runtime status, not a
  startup check.

These tests are RED against the current code: `BackupConfig` does not exist
yet (task 2.2 implements it). App-startup validation of `CREPOS_BACKUP_DIR`
stays covered by the existing `tests/integration/test_app_shell.py` tests
(`test_an_unusable_backup_dir_fails_startup_naming_the_variable` and
`test_an_unwritable_backup_dir_fails_startup_naming_the_variable`), which
task 2.2 must keep passing; this file covers the config-module-level parsing
those startup paths call into.
"""

import os
from pathlib import Path

import pytest

from app.backup.config import BackupConfig


@pytest.fixture()
def backup_dir(tmp_path: Path) -> Path:
    """A usable, writable backup directory for this test."""
    path = tmp_path / "backups"
    path.mkdir()
    return path


def _base_env(backup_dir: Path, **overrides: str) -> dict[str, str]:
    """An env mapping for backup parsing, anchored at one backup directory."""
    return {"CREPOS_BACKUP_DIR": str(backup_dir), **overrides}


# --- disabled vs configured ----------------------------------------------------


def test_an_unset_backup_dir_disables_backups_even_with_other_variables():
    """Design: an unset directory leaves backups disabled even if the other
    variables are present — a half-configured environment must not start a
    cycle, and the present cadence/offsite values must not be validated."""
    env = {"CREPOS_BACKUP_CADENCE": "hourly", "CREPOS_OFFSITE": "/srv/offsite"}
    assert BackupConfig.from_env(env) is None
    env["CREPOS_BACKUP_DIR"] = ""  # set but empty is unset
    assert BackupConfig.from_env(env) is None


# --- directory validation -------------------------------------------------------


def test_a_missing_backup_dir_fails_startup_naming_the_variable(tmp_path):
    env = _base_env(tmp_path / "missing-backups")
    with pytest.raises(ValueError, match="CREPOS_BACKUP_DIR"):
        BackupConfig.from_env(env)


@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root can write to any directory, so the check is untestable as root",
)
def test_an_unwritable_backup_dir_fails_startup_naming_the_variable(tmp_path):
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    backup_dir.chmod(0o500)  # readable and traversable, not writable
    env = _base_env(backup_dir)
    with pytest.raises(ValueError, match="CREPOS_BACKUP_DIR"):
        BackupConfig.from_env(env)


# --- cadence ---------------------------------------------------------------------


def test_cadence_defaults_to_daily_and_offsite_is_optional(backup_dir):
    config = BackupConfig.from_env(_base_env(backup_dir))
    assert config is not None
    assert config.backup_dir == backup_dir
    assert config.cadence == "daily"
    assert config.offsite_destination is None


def test_cadence_accepts_hourly(backup_dir):
    config = BackupConfig.from_env(_base_env(backup_dir, CREPOS_BACKUP_CADENCE="hourly"))
    assert config is not None
    assert config.cadence == "hourly"


@pytest.mark.parametrize("value", ["weekly", "twice-daily", "3", "nonsense"])
def test_an_invalid_cadence_is_refused_naming_the_accepted_values(backup_dir, value):
    env = _base_env(backup_dir, CREPOS_BACKUP_CADENCE=value)
    with pytest.raises(ValueError, match="CREPOS_BACKUP_CADENCE") as excinfo:
        BackupConfig.from_env(env)
    message = str(excinfo.value)
    assert "daily" in message and "hourly" in message, (
        f"the refusal must name the accepted values: {message!r}"
    )


# --- offsite ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "destination",
    ["/srv/offsite/crepos", "backup@tailnet:/var/backups/crepos/"],
)
def test_a_configured_offsite_without_rsync_fails_startup(backup_dir, tmp_path, destination, monkeypatch):
    """A destination is optional, but once configured the cycle needs `rsync`:
    its absence is a startup failure naming the variable, not a runtime one."""
    empty_bin = tmp_path / "no-bin"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))
    env = _base_env(backup_dir, CREPOS_OFFSITE=destination)
    with pytest.raises(ValueError, match="CREPOS_OFFSITE") as excinfo:
        BackupConfig.from_env(env)
    assert "rsync" in str(excinfo.value), f"the refusal must name rsync: {excinfo.value!r}"


def test_a_configured_offsite_with_rsync_available_is_kept(backup_dir, tmp_path, monkeypatch):
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    rsync = fake_bin / "rsync"
    rsync.write_text("#!/bin/sh\nexit 0\n")
    rsync.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}")
    destination = "backup@tailnet:/var/backups/crepos/"
    config = BackupConfig.from_env(_base_env(backup_dir, CREPOS_OFFSITE=destination))
    assert config is not None
    assert config.offsite_destination == destination