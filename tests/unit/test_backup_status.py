"""Unit tests for the derived backup status (database-backup task 2.3).

Pins `app.backup.status.derive_status(config, now)` (design §"Status
derivation and surfaces"; frozen contracts/backup-api.md). One service
reads the state files beside the copies — never `kitchen.db`, and it takes
no SQLAlchemy session — and derives the single status object the API,
dashboard, and `backup-status` CLI all use, so they cannot disagree.

The seven states and the precedence pinned here:

- `not-configured` — no backup directory configured.
- `unreadable-state` — state file missing, corrupt, or unknown schema.
- `failed` / `missed` — the last run's outcome, with its recorded reason
  as the flag; the outcome outranks every later rule.
- `no-backup-yet` — no usable verified copy: no record, or a recorded
  last-good whose file is missing, size-mismatched, or hash-mismatched
  (never a stale path).
- `behind` — age beyond the persisted cadence (strictly greater), or a
  configured offsite that is not `current`; an unreachable offsite flags
  `offsite-unreachable`.
- `healthy` — local current, plus offsite current when configured; the
  persisted `cadence` in state.json is authoritative for age, not the
  environment.

These tests are RED against the current code: `app.backup.status` does not
exist yet (task 2.4 implements it).
"""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.backup.config import BackupConfig
from app.backup.status import BackupStatus, derive_status

NOW = datetime(2026, 11, 17, 3, 0, 0, tzinfo=UTC)


def _iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


@pytest.fixture()
def backup_dir(tmp_path: Path) -> Path:
    """An empty backup directory for this test's state files."""
    path = tmp_path / "backups"
    path.mkdir()
    return path


@pytest.fixture()
def config(backup_dir: Path) -> BackupConfig:
    """A configured kitchen anchored at this test's backup directory."""
    configured = BackupConfig.from_env({"CREPOS_BACKUP_DIR": str(backup_dir)})
    assert configured is not None
    return configured


def _write_state(backup_dir: Path, state: dict) -> None:
    (backup_dir / "state.json").write_text(json.dumps(state), encoding="utf-8")


def _state(**overrides) -> dict:
    state = {
        "schema_version": 1,
        "cadence": "daily",
        "next_due": _iso(NOW + timedelta(hours=1)),
        "last_good_backup": None,
        "last_run": None,
        "offsite": None,
        "retention_counts": {"daily": 7, "weekly": 4, "monthly": 12},
        "verified_copies": [],
    }
    state.update(overrides)
    return state


def _good_copy(backup_dir: Path, age: timedelta = timedelta(hours=1), content: bytes = b"kitchen-snapshot") -> dict:
    """A real copy file on disk plus the last-good entry recorded for it."""
    path = backup_dir / "kitchen-20261116T020000Z.db"
    path.write_bytes(content)
    return {
        "path": str(path),
        "created_at": _iso(NOW - age),
        "sha256": hashlib.sha256(content).hexdigest(),
        "size_bytes": len(content),
    }


def _run(outcome: str, reason: str | None = None, age: timedelta = timedelta(hours=1)) -> dict:
    return {
        "run_id": "run-1",
        "planned_at": _iso(NOW - age),
        "outcome": outcome,
        "reason": reason,
        "duration_ms": 141,
        "offsite_status": None,
        "copy_path": None,
    }


def _offsite(status: str) -> dict:
    return {
        "status": status,
        "last_sync_at": _iso(NOW - timedelta(minutes=30)),
        "destination": "/srv/offsite/crepos",
        "mirrored_sha256": [],
    }


# --- not-configured --------------------------------------------------------------------


def test_disabled_backups_report_not_configured():
    """Spec: disabled backups are a state, not an error — and the derivation
    needs no state file at all."""
    status = derive_status(None, NOW)
    assert isinstance(status, BackupStatus)
    assert status.state == "not-configured"
    assert status.last_good_backup is None
    assert status.flag is None
    assert status.protection is None


# --- unreadable-state -------------------------------------------------------------------


@pytest.mark.parametrize("raw", [None, "{ not json", json.dumps({"schema_version": 2})])
def test_an_unreadable_state_is_never_reported_as_anything_else(backup_dir, config, raw):
    """Spec: state file missing, unreadable, or unknown schema =>
    `unreadable-state` (HTTP 503 at the API layer); never a guessed
    healthy."""
    if raw is not None:
        (backup_dir / "state.json").write_text(raw, encoding="utf-8")
    status = derive_status(config, NOW)
    assert status.state == "unreadable-state"


# --- no-backup-yet ------------------------------------------------------------------------


def test_a_configured_install_with_no_copy_is_no_backup_yet(backup_dir, config):
    """Spec: a fresh configured install is a legitimate state, not an error:
    configured, state initialized, but no verified copy recorded."""
    _write_state(backup_dir, _state())
    status = derive_status(config, NOW)
    assert status.state == "no-backup-yet"
    assert status.last_good_backup is None
    assert status.protection.local_current is False
    assert status.protection.fully_protected is False


@pytest.mark.parametrize("corruption", ["missing", "size", "hash"])
def test_a_recorded_last_good_with_an_unusable_file_is_no_backup_yet(backup_dir, config, corruption):
    """Design: `last_good_backup` is only usable while the file exists with
    the recorded size and hash; a missing, size-mismatched, or
    hash-mismatched copy leaves no usable copy — never a stale path."""
    good = _good_copy(backup_dir)
    path = Path(good["path"])
    if corruption == "missing":
        path.unlink()
    elif corruption == "size":
        path.write_bytes(b"truncated")
    else:
        path.write_bytes(b"X" * good["size_bytes"])  # same size, different content
    _write_state(
        backup_dir,
        _state(last_good_backup=good, last_run=_run("good"), verified_copies=[good]),
    )
    status = derive_status(config, NOW)
    assert status.state == "no-backup-yet"
    assert status.last_good_backup is None


# --- healthy ----------------------------------------------------------------------------------


def test_a_fresh_good_backup_with_current_offsite_is_healthy(backup_dir, config):
    good = _good_copy(backup_dir)
    _write_state(
        backup_dir,
        _state(
            last_good_backup=good,
            last_run=_run("good"),
            offsite=_offsite("current"),
            verified_copies=[good],
        ),
    )
    status = derive_status(config, NOW)
    assert status.state == "healthy"
    assert status.cadence == "daily"
    assert status.next_due == _iso(NOW + timedelta(hours=1))
    assert status.last_good_backup is not None
    assert status.last_good_backup.created_at == _iso(NOW - timedelta(hours=1))
    assert abs(status.last_good_backup.age_hours - 1.0) < 0.01
    assert status.last_good_backup.size_bytes == len(b"kitchen-snapshot")
    assert status.protection.local_current is True
    assert status.protection.fully_protected is True
    assert status.protection.offsite is not None
    assert status.protection.offsite.status == "current"


def test_a_fresh_good_backup_without_offsite_is_healthy_but_not_fully_protected(backup_dir, config):
    """Spec: no destination means local backups can be current but the
    report never claims full protection."""
    good = _good_copy(backup_dir)
    _write_state(backup_dir, _state(last_good_backup=good, last_run=_run("good"), verified_copies=[good]))
    status = derive_status(config, NOW)
    assert status.state == "healthy"
    assert status.protection.local_current is True
    assert status.protection.fully_protected is False


# --- behind -----------------------------------------------------------------------------------


def test_age_beyond_the_cadence_window_is_behind(backup_dir, config):
    good = _good_copy(backup_dir, age=timedelta(hours=25))
    _write_state(
        backup_dir,
        _state(last_good_backup=good, last_run=_run("good", age=timedelta(hours=25)), verified_copies=[good]),
    )
    status = derive_status(config, NOW)
    assert status.state == "behind"
    assert status.protection.local_current is False


def test_age_exactly_at_the_cadence_window_is_not_behind(backup_dir, config):
    """`behind` is strictly older than the cadence: exactly 24h on a daily
    cadence is still current."""
    good = _good_copy(backup_dir, age=timedelta(hours=24))
    _write_state(
        backup_dir,
        _state(last_good_backup=good, last_run=_run("good", age=timedelta(hours=24)), verified_copies=[good]),
    )
    assert derive_status(config, NOW).state == "healthy"


def test_an_unreachable_offsite_is_behind_with_the_recorded_reason(backup_dir, config):
    """Design: offsite lag/unreachability is `behind`, and the flag carries
    the recorded reason; a local good copy is never demoted by it."""
    good = _good_copy(backup_dir)
    _write_state(
        backup_dir,
        _state(last_good_backup=good, last_run=_run("good"), offsite=_offsite("unreachable"), verified_copies=[good]),
    )
    status = derive_status(config, NOW)
    assert status.state == "behind"
    assert status.flag is not None
    assert status.flag.reason == "offsite-unreachable"
    assert status.protection.local_current is True
    assert status.protection.fully_protected is False


# --- failed and missed -------------------------------------------------------------------------


def test_a_failed_last_run_is_failed_with_its_reason(backup_dir, config):
    """Spec: a failed cycle records the failure and leaves `last_good_backup`
    unchanged — the status still shows the good copy, flagged failed."""
    good = _good_copy(backup_dir)
    failed = _run("failed", reason="verification-failed")
    _write_state(backup_dir, _state(last_good_backup=good, last_run=failed, verified_copies=[good]))
    status = derive_status(config, NOW)
    assert status.state == "failed"
    assert status.flag is not None
    assert status.flag.reason == "verification-failed"
    assert status.flag.since == failed["planned_at"]
    assert status.last_good_backup is not None
    assert status.protection.local_current is True


def test_a_missed_last_run_is_missed_with_the_recorded_reason(backup_dir, config):
    good = _good_copy(backup_dir)
    missed = _run("missed", reason="app-not-running")
    _write_state(backup_dir, _state(last_good_backup=good, last_run=missed, verified_copies=[good]))
    status = derive_status(config, NOW)
    assert status.state == "missed"
    assert status.flag is not None
    assert status.flag.reason == "app-not-running"
    assert status.flag.since == missed["planned_at"]


def test_a_failed_run_without_any_good_copy_is_failed_not_no_backup_yet(backup_dir, config):
    """The last run's outcome outranks the absence of a copy: an install
    whose only run failed is flagged failed with the reason, not silently
    reported as a fresh install."""
    _write_state(backup_dir, _state(last_run=_run("failed", reason="snapshot-error")))
    status = derive_status(config, NOW)
    assert status.state == "failed"
    assert status.flag is not None
    assert status.flag.reason == "snapshot-error"
    assert status.last_good_backup is None


# --- persisted cadence authority ------------------------------------------------------------------


def test_the_persisted_cadence_is_authoritative_for_age(backup_dir, config):
    """Design: once state.json exists its cadence wins over the environment;
    two hours old is behind on hourly, where daily would be healthy."""
    good = _good_copy(backup_dir, age=timedelta(hours=2))
    _write_state(
        backup_dir,
        _state(
            cadence="hourly",
            last_good_backup=good,
            last_run=_run("good", age=timedelta(hours=2)),
            verified_copies=[good],
        ),
    )
    assert derive_status(config, NOW).state == "behind"