"""Unit tests for the backup state codec (database-backup task 2.3).

Pins the on-disk contract of `app.backup.state` (design §"State is a
versioned file beside the copies"; frozen contracts/backup-state.md §2–§3,
with this change's manifest correction). The API these tests fix, which
task 2.4 must implement:

- `state.json` schema v1 carries `schema_version`, `cadence`, `next_due`,
  `last_good_backup`, `last_run`, `offsite`, `retention_counts`, and the
  verified-copy manifest `verified_copies` — each entry keeps path, created
  time, size, SHA-256, and `source_row_counts` for every application table
  — and round-trips losslessly through `write_state` / `load_state`.
- Writes are atomic replacements (temp file + `fsync` + `os.replace()`): a
  successful write fully replaces the prior record, and an interrupted
  write leaves the previous complete `state.json` intact and readable.
- `runs.jsonl` is append-only: `append_run` adds exactly one JSON line and
  never rewrites existing lines; `load_runs` reads records oldest-first.
- Unknown `schema_version` is refused on load (`UnknownSchemaError`) and
  never overwritten on write; a corrupt file is refused, never guessed at.
- `check_last_good` reports the recorded last-good backup usable only when
  the file exists with the recorded size and hash; a missing file, a size
  mismatch, a hash mismatch, and an absent record are all refused.

These tests are RED against the current code: `app.backup.state` is a
docstring-only stub, so none of the names above exist yet (task 2.4
implements them).
"""

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest

from app.backup.state import (
    BackupState,
    GoodBackup,
    OffsiteRecord,
    RunRecord,
    StateError,
    UnknownSchemaError,
    VerifiedCopy,
    append_run,
    check_last_good,
    load_runs,
    load_state,
    write_state,
)

CREATED_AT = "2026-11-16T03:00:12Z"
NEXT_DUE = "2026-11-17T03:00:00Z"
RETENTION = {"daily": 7, "weekly": 4, "monthly": 12}


@pytest.fixture()
def backup_dir(tmp_path: Path) -> Path:
    """An empty backup directory for this test's state files."""
    path = tmp_path / "backups"
    path.mkdir()
    return path


def _good(path: str = "/backups/crepos/kitchen-20261116T030012Z.db") -> GoodBackup:
    return GoodBackup(path=path, created_at=CREATED_AT, sha256="a" * 64, size_bytes=1024)


def _run(
    outcome: str = "good", reason: str | None = None, run_id: str = "run-1", copy_path: str | None = None
) -> RunRecord:
    return RunRecord(
        run_id=run_id,
        planned_at="2026-11-16T03:00:00Z",
        outcome=outcome,
        reason=reason,
        duration_ms=141,
        offsite_status=None,
        copy_path=copy_path,
    )


def _offsite() -> OffsiteRecord:
    return OffsiteRecord(
        status="current",
        last_sync_at="2026-11-16T03:00:31Z",
        destination="other-box@other.tailnet:/var/backups/crepos/",
        mirrored_sha256=["a" * 64],
    )


def _manifest() -> VerifiedCopy:
    return VerifiedCopy(
        path="/backups/crepos/kitchen-20261116T030012Z.db",
        created_at=CREATED_AT,
        size_bytes=1024,
        sha256="a" * 64,
        source_row_counts={"ingredient": 3, "order": 12, "sale": 5},
    )


def _state(**overrides) -> BackupState:
    state = BackupState(
        schema_version=1,
        cadence="daily",
        next_due=NEXT_DUE,
        last_good_backup=_good(),
        last_run=_run(),
        offsite=_offsite(),
        retention_counts=dict(RETENTION),
        verified_copies=[_manifest()],
    )
    return replace(state, **overrides)


# --- schema and round-trip --------------------------------------------------------


def test_state_roundtrips_the_full_v1_schema(backup_dir):
    """Design: `state.json` carries the versioned schema fields plus the
    verified-copy manifest; every field survives write -> load unchanged,
    and the file itself keeps the exact documented shape."""
    state = _state()
    write_state(backup_dir, state)
    assert load_state(backup_dir) == state

    raw = json.loads((backup_dir / "state.json").read_text(encoding="utf-8"))
    assert set(raw) == {
        "schema_version",
        "cadence",
        "next_due",
        "last_good_backup",
        "last_run",
        "offsite",
        "retention_counts",
        "verified_copies",
    }
    assert raw["schema_version"] == 1
    assert raw["cadence"] == "daily"
    assert raw["next_due"] == NEXT_DUE
    assert raw["last_good_backup"] == {
        "path": "/backups/crepos/kitchen-20261116T030012Z.db",
        "created_at": CREATED_AT,
        "sha256": "a" * 64,
        "size_bytes": 1024,
    }
    assert set(raw["last_run"]) == {
        "run_id",
        "planned_at",
        "outcome",
        "reason",
        "duration_ms",
        "offsite_status",
        "copy_path",
    }
    assert set(raw["offsite"]) == {"status", "last_sync_at", "destination", "mirrored_sha256"}
    assert raw["retention_counts"] == RETENTION
    assert set(raw["verified_copies"][0]) == {"path", "created_at", "size_bytes", "sha256", "source_row_counts"}
    assert raw["verified_copies"][0]["source_row_counts"] == {"ingredient": 3, "order": 12, "sale": 5}


def test_a_missing_state_file_loads_as_none(backup_dir):
    """No state yet is not a codec error: the scheduler initializes state on
    first start; `load_state` simply reports `None`."""
    assert load_state(backup_dir) is None


def test_a_corrupt_state_file_is_refused_not_guessed(backup_dir):
    (backup_dir / "state.json").write_text("{ not json", encoding="utf-8")
    with pytest.raises(StateError):
        load_state(backup_dir)


def test_an_unknown_schema_version_is_refused_on_load(backup_dir):
    (backup_dir / "state.json").write_text(json.dumps({"schema_version": 2}), encoding="utf-8")
    assert issubclass(UnknownSchemaError, StateError)
    with pytest.raises(UnknownSchemaError):
        load_state(backup_dir)


def test_an_unknown_schema_version_is_never_overwritten(backup_dir):
    """Design: unknown `schema_version` is never overwritten or guessed at —
    overwriting could hide history. The write is refused and the file stays
    byte-identical, still unreadable to the codec."""
    path = backup_dir / "state.json"
    path.write_text(json.dumps({"schema_version": 2, "marker": "history"}), encoding="utf-8")
    before = path.read_text(encoding="utf-8")
    with pytest.raises(UnknownSchemaError):
        write_state(backup_dir, _state())
    assert path.read_text(encoding="utf-8") == before
    with pytest.raises(UnknownSchemaError):
        load_state(backup_dir)


# --- atomic replacement -------------------------------------------------------------


def test_a_successful_write_replaces_the_prior_record(backup_dir):
    write_state(backup_dir, _state(cadence="daily"))
    write_state(backup_dir, _state(cadence="hourly", next_due="2026-11-17T04:00:00Z"))
    state = load_state(backup_dir)
    assert state is not None
    assert state.cadence == "hourly"
    assert state.next_due == "2026-11-17T04:00:00Z"


def test_an_interrupted_write_preserves_the_prior_state(backup_dir, monkeypatch):
    """Spec: an interrupted state write leaves the prior record intact. The
    atomic step is `os.replace` (design); making it fail must surface as an
    error — not be swallowed — and the previous complete state.json must
    still load unchanged."""

    def interrupted_replace(*args, **kwargs):
        raise OSError("simulated crash mid-replace")

    write_state(backup_dir, _state(cadence="daily"))
    monkeypatch.setattr("os.replace", interrupted_replace)
    with pytest.raises(OSError):
        write_state(backup_dir, _state(cadence="hourly"))
    state = load_state(backup_dir)
    assert state is not None
    assert state.cadence == "daily"


# --- append-only run log --------------------------------------------------------------


def test_runs_jsonl_is_append_only(backup_dir):
    """Contract: one JSON object per line, append-only — existing lines are
    never rewritten, and records read back oldest-first."""
    runs_path = backup_dir / "runs.jsonl"
    first = _run(run_id="run-1", copy_path="/backups/crepos/kitchen-1.db")
    second = _run(run_id="run-2", outcome="failed", reason="verification-failed")
    append_run(backup_dir, first)
    bytes_after_first = runs_path.read_bytes()
    append_run(backup_dir, second)
    assert runs_path.read_bytes().startswith(bytes_after_first)

    lines = runs_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0])["run_id"] == "run-1"
    assert load_runs(backup_dir) == [first, second]


def test_load_runs_on_a_missing_file_is_empty(backup_dir):
    assert load_runs(backup_dir) == []


# --- last-good file usability -----------------------------------------------------------


def _recorded_copy(backup_dir: Path, content: bytes) -> tuple[Path, GoodBackup]:
    """A real copy file on disk plus the state entry recorded for it."""
    path = backup_dir / "kitchen-20261116T030012Z.db"
    path.write_bytes(content)
    good = GoodBackup(
        path=str(path),
        created_at=CREATED_AT,
        sha256=hashlib.sha256(content).hexdigest(),
        size_bytes=len(content),
    )
    return path, good


def test_check_last_good_accepts_an_intact_file(backup_dir):
    _path, good = _recorded_copy(backup_dir, b"kitchen-snapshot")
    check = check_last_good(backup_dir, _state(last_good_backup=good))
    assert check.usable is True
    assert check.reason is None


def test_check_last_good_refuses_a_missing_file(backup_dir):
    _path, good = _recorded_copy(backup_dir, b"kitchen-snapshot")
    Path(good.path).unlink()
    check = check_last_good(backup_dir, _state(last_good_backup=good))
    assert check.usable is False
    assert check.reason == "missing"


def test_check_last_good_refuses_a_size_mismatch(backup_dir):
    path, good = _recorded_copy(backup_dir, b"kitchen-snapshot")
    path.write_bytes(b"short")  # the recorded size no longer matches the file
    check = check_last_good(backup_dir, _state(last_good_backup=good))
    assert check.usable is False
    assert check.reason == "size-mismatch"


def test_check_last_good_refuses_a_hash_mismatch(backup_dir):
    path, good = _recorded_copy(backup_dir, b"kitchen-snapshot")
    path.write_bytes(b"X" * len(b"kitchen-snapshot"))  # same size, different content
    check = check_last_good(backup_dir, _state(last_good_backup=good))
    assert check.usable is False
    assert check.reason == "hash-mismatch"


def test_check_last_good_refuses_an_absent_record(backup_dir):
    check = check_last_good(backup_dir, _state(last_good_backup=None))
    assert check.usable is False
    assert check.reason == "absent"