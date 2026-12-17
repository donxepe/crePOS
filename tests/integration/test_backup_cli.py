"""Integration coverage for the backup CLI commands (database-backup task 5.5).

Pins the `crepos` boundary the restore runbook and the lost-database recovery
path use (design §"CLI and restore check"; spec "Operator commands use the
same cycle and checks" — the commands exercise the same cycle, status record,
and restore-check behavior as the scheduler and HTTP status API, not a second
implementation path):

- The help text advertises `backup-now`, `backup-status`, and `backup-verify`,
  and the parser accepts all three: `backup-verify` takes the file positional
  and refuses to parse without it, `backup-now` keeps the shared `--db`.
- `backup-now` records exactly what a scheduled occurrence records: the same
  good result as a direct `run_cycle` over the same fixture kitchen — one
  verified copy in the manifest, `last_good_backup` advanced, and one good run
  in the append-only `runs.jsonl` — and exits with the cycle's own success
  code.
- `backup-status` reads the state records without opening the database (the
  design's recovery path that works when `kitchen.db` is lost): the database
  layer is poisoned and the absent database file is proven still absent after
  the command runs.
- `backup-verify <file>` returns the restore check's own exit codes: `EXIT_OK`
  for a valid recorded copy, `EXIT_INTEGRITY_FAILED` for a truncated one,
  `EXIT_ROW_COUNT_MISMATCH` and `EXIT_STOCK_MISMATCH` for mutated copies, and
  `EXIT_NO_REFERENCE` for a file with no recorded reference anywhere.

These tests are RED against the current code: `app.cli` has no `backup-*`
subcommand yet (task 5.6 implements them), so every command below is rejected
by the parser before any recording happens. Recorded times come from the real
clock; every assertion is shape/ordering, so the suite stays deterministic.
"""

import contextlib
import sqlite3
from pathlib import Path

import pytest

from app.backup.config import BackupConfig
from app.backup.cycle import EXIT_GOOD, run_cycle
from app.backup.restore_check import (
    EXIT_INTEGRITY_FAILED,
    EXIT_NO_REFERENCE,
    EXIT_OK,
    EXIT_ROW_COUNT_MISMATCH,
    EXIT_STOCK_MISMATCH,
    check_restored_copy,
)
from app.backup.state import load_runs, load_state
from app.cli import build_parser, main, seed_demo


@pytest.fixture()
def kitchen(db_path: Path) -> Path:
    """The fixture kitchen: the quickstart demo seed over the throwaway
    database, so every application table exists and the seeded stock
    reconciles with its movement history from the first row (INV-1)."""
    seed_demo(db_path)
    return db_path


@pytest.fixture()
def backup_dir(tmp_path: Path) -> Path:
    """An empty backup directory for this test's copies and state files."""
    path = tmp_path / "backups"
    path.mkdir()
    return path


def _record_one_cycle(kitchen: Path, directory: Path) -> Path:
    """Record one real cycle over `kitchen` into `directory` and return the
    verified copy the manifest names — the recorded reference every
    restore-check case starts from."""
    directory.mkdir(parents=True, exist_ok=True)
    config = BackupConfig.from_env({"CREPOS_BACKUP_DIR": str(directory)})
    assert config is not None
    result = run_cycle(config, kitchen)
    assert result.outcome == "good", f"the fixture cycle must record a good copy: {result}"
    state = load_state(directory)
    assert state is not None and state.last_good_backup is not None
    recorded = state.last_good_backup.path
    copy_path = Path(recorded) if Path(recorded).is_absolute() else directory / recorded
    assert copy_path.exists()
    return copy_path


# --- help and parser ---------------------------------------------------------------------------


def test_the_help_advertises_the_three_backup_commands():
    help_text = build_parser().format_help()
    for command in ("backup-now", "backup-status", "backup-verify"):
        assert command in help_text, f"the CLI help must advertise the shipped {command}"


def test_the_parser_accepts_the_three_backup_commands():
    parser = build_parser()
    # `--db` is the shared database selector for every command (cli.py
    # docstring); `backup-now` needs it to know which kitchen to copy.
    assert parser.parse_args(["backup-now", "--db", "kitchen.db"]).command == "backup-now"
    assert parser.parse_args(["backup-status"]).command == "backup-status"
    assert parser.parse_args(["backup-verify", "kitchen-2026.db"]).command == "backup-verify"
    # `backup-verify <file>`: the file positional is required, never guessed.
    with pytest.raises(SystemExit):
        parser.parse_args(["backup-verify"])


# --- backup-now: the same cycle path, the same recorded result ----------------------------------


def test_backup_now_records_the_same_result_as_a_scheduled_cycle(
    kitchen: Path, backup_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Spec: a manual run records the same kind of result as a scheduled run —
    the cycle writes a run record and state exactly as a scheduled occurrence
    does. `backup-now` is the same `run_cycle` path, so its artifacts match a
    direct cycle over the same fixture kitchen."""
    scheduled_dir = tmp_path / "scheduled"
    scheduled_dir.mkdir()
    scheduled_config = BackupConfig.from_env({"CREPOS_BACKUP_DIR": str(scheduled_dir)})
    assert scheduled_config is not None
    scheduled = run_cycle(scheduled_config, kitchen)
    assert scheduled.outcome == "good"
    scheduled_runs = load_runs(scheduled_dir)
    assert len(scheduled_runs) == 1

    monkeypatch.setenv("CREPOS_BACKUP_DIR", str(backup_dir))
    exit_code = main(["backup-now", "--db", str(kitchen)])
    assert exit_code == EXIT_GOOD, "a good cycle exits with the cycle's own success code"

    state = load_state(backup_dir)
    assert state is not None
    assert state.schema_version == 1
    assert state.cadence == "daily"
    assert len(state.verified_copies) == 1
    good = state.last_good_backup
    assert good is not None
    recorded = Path(good.path) if Path(good.path).is_absolute() else backup_dir / good.path
    assert recorded.exists() and recorded.suffix == ".db"
    # Same ISO-8601 `Z` format on both sides: lexicographic order is
    # chronological, and the next due moved past the copy's creation.
    assert state.next_due > good.created_at

    runs = load_runs(backup_dir)
    assert len(runs) == 1
    manual = runs[0]
    scheduled_run = scheduled_runs[0]
    # The recorded result has the same shape and outcome as the scheduled one.
    assert manual.outcome == scheduled_run.outcome == "good"
    assert manual.reason is None and scheduled_run.reason is None
    assert manual.offsite_status == scheduled_run.offsite_status  # local-only: nothing mirrored
    assert manual.copy_path and manual.copy_path.endswith(".db")
    assert manual.run_id and manual.planned_at and manual.duration_ms >= 0


# --- backup-status: state without the database ---------------------------------------------------


def test_backup_status_reads_state_without_opening_the_database(
    kitchen: Path, backup_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """Design: the recovery path that works without `kitchen.db` is
    `crepos backup-status`, which reads the records beside the copies. The
    database layer is poisoned and the lost database is proven still lost:
    the command must never open (or create) it."""

    def _no_database(*args, **kwargs):
        raise AssertionError("backup-status must not open the database")

    import app.db

    monkeypatch.setattr(app.db, "build_engine", _no_database)
    monkeypatch.setattr(app.db, "session_factory", _no_database)

    # A real cycle records a fresh good copy, so the derived status is `healthy`.
    config = BackupConfig.from_env({"CREPOS_BACKUP_DIR": str(backup_dir)})
    assert config is not None
    assert run_cycle(config, kitchen).outcome == "good"
    monkeypatch.setenv("CREPOS_BACKUP_DIR", str(backup_dir))

    # The lost-database scenario: no `kitchen.db` exists at all.
    lost_db = kitchen.parent / "lost-kitchen.db"
    assert not lost_db.exists()

    exit_code = main(["backup-status", "--db", str(lost_db)])

    assert exit_code == 0
    assert not lost_db.exists(), "backup-status must not open or create the database"
    output = capsys.readouterr()
    assert "healthy" in output.out + output.err, (
        f"the derived status must reach the operator: {output.out!r}{output.err!r}"
    )


# --- backup-verify: the restore check's exit codes ------------------------------------------------


def test_backup_verify_passes_a_valid_recorded_copy_with_exit_ok(
    kitchen: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    good_dir = tmp_path / "good"
    good_copy = _record_one_cycle(kitchen, good_dir)
    monkeypatch.setenv("CREPOS_BACKUP_DIR", str(good_dir))

    assert check_restored_copy(good_copy, good_dir).exit_code == EXIT_OK
    assert main(["backup-verify", str(good_copy)]) == EXIT_OK


def test_backup_verify_fails_a_truncated_copy_with_the_integrity_exit_code(
    kitchen: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    truncated_dir = tmp_path / "truncated"
    truncated = _record_one_cycle(kitchen, truncated_dir)
    # Truncate mid-file: the header survives, the pages do not, so
    # PRAGMA integrity_check cannot return ok.
    truncated.write_bytes(truncated.read_bytes()[:512])
    monkeypatch.setenv("CREPOS_BACKUP_DIR", str(truncated_dir))

    assert check_restored_copy(truncated, truncated_dir).exit_code == EXIT_INTEGRITY_FAILED
    assert main(["backup-verify", str(truncated)]) == EXIT_INTEGRITY_FAILED


def test_backup_verify_fails_a_row_count_mismatch_with_its_exit_code(
    kitchen: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mismatch_dir = tmp_path / "rowcount"
    mismatched = _record_one_cycle(kitchen, mismatch_dir)
    # Remove one committed row from the copy: `ingredient_price` is not part
    # of the stock reconciliation, so this fails the row-count comparison
    # against the recorded reference on its own.
    with contextlib.closing(sqlite3.connect(mismatched)) as conn:
        conn.execute("DELETE FROM ingredient_price WHERE id = (SELECT MIN(id) FROM ingredient_price)")
        conn.commit()
    monkeypatch.setenv("CREPOS_BACKUP_DIR", str(mismatch_dir))

    assert check_restored_copy(mismatched, mismatch_dir).exit_code == EXIT_ROW_COUNT_MISMATCH
    assert main(["backup-verify", str(mismatched)]) == EXIT_ROW_COUNT_MISMATCH


def test_backup_verify_fails_a_stock_mismatch_with_its_exit_code(
    kitchen: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stock_dir = tmp_path / "stock"
    mutated = _record_one_cycle(kitchen, stock_dir)
    # Move a balance without booking a movement: the INV-1 invariant
    # (balance == Σ quantity_signed) no longer holds in the restored copy.
    with contextlib.closing(sqlite3.connect(mutated)) as conn:
        ingredient_id = conn.execute(
            "SELECT ingredient_id FROM ingredient_stock ORDER BY ingredient_id LIMIT 1"
        ).fetchone()[0]
        conn.execute(
            "UPDATE ingredient_stock SET quantity = quantity + 1 WHERE ingredient_id = ?",
            (ingredient_id,),
        )
        conn.commit()
    monkeypatch.setenv("CREPOS_BACKUP_DIR", str(stock_dir))

    assert check_restored_copy(mutated, stock_dir).exit_code == EXIT_STOCK_MISMATCH
    assert main(["backup-verify", str(mutated)]) == EXIT_STOCK_MISMATCH


def test_backup_verify_fails_an_unrecorded_file_with_the_no_reference_exit_code(
    kitchen: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A file no state record names: no sibling `state.json`, none in the
    # configured backup directory — the check never guesses a pass.
    orphan_dir = tmp_path / "orphan"
    orphan_dir.mkdir()
    stray = orphan_dir / "kitchen-stray.db"
    stray.write_bytes(kitchen.read_bytes())
    monkeypatch.setenv("CREPOS_BACKUP_DIR", str(orphan_dir))

    assert check_restored_copy(stray, orphan_dir).exit_code == EXIT_NO_REFERENCE
    assert main(["backup-verify", str(stray)]) == EXIT_NO_REFERENCE