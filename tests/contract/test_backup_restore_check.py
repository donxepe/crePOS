"""Contract coverage for the restore check (database-backup task 3.5).

Pins the contract of `app.backup.restore_check` — the module task 3.6
implements and `backup-verify` routes to (design §"CLI and restore check";
frozen contracts/backup-state.md §5 as corrected by this change; spec
"Restore is verified before service resumes") — over a fixture kitchen with
two verified copies recorded in the sibling `state.json`:

- `check_restored_copy(copy_path, backup_dir)` resolves the reference from
  the sibling `state.json`, then the configured backup directory, and returns
  a `RestoreCheckResult(ok, exit_code, reason, message)`.
- A valid restored copy passes: `PRAGMA integrity_check` ok, every table's
  row count equal to the reference recorded for that copy
  (`source_row_counts`), and the INV-1 stock reconciliation invariant
  recomputed from the movement rows — every `ingredient_stock` balance equals
  the sum of its `stock_movement.quantity_signed` rows — so `ok`, exit code
  0, and a message reporting the copy ready to serve.
- A truncated copy fails `PRAGMA integrity_check`: `integrity-failed`.
- A row-count mismatch against the recorded source counts:
  `row-count-mismatch`, naming the table.
- A stock reconciliation mismatch (balance != movement sum):
  `stock-mismatch`, naming the ingredient.
- Every failure exits non-zero with an actionable message that directs the
  operator to the previous good copy (the older verified manifest entry) to
  restore instead of serving the failed one.
- No reference state beside the copy nor in the configured backup directory:
  `no-reference` with an actionable message — never a guessed pass.

These tests are RED against the current code: `app.backup.restore_check` is
a docstring-only stub, so none of the names above exist yet (task 3.6
implements them).
"""

import contextlib
import hashlib
import sqlite3
from pathlib import Path

import pytest

from app.backup.restore_check import RestoreCheckResult, check_restored_copy
from app.backup.snapshot import take_snapshot
from app.backup.state import BackupState, GoodBackup, VerifiedCopy, write_state
from app.cli import seed_demo

OLDER_CREATED = "2026-11-16T03:00:12Z"
NEWER_CREATED = "2026-11-17T03:00:12Z"
NEXT_DUE = "2026-11-18T03:00:00Z"
RETENTION = {"daily": 7, "weekly": 4, "monthly": 12}


@pytest.fixture()
def kitchen(db_path: Path) -> Path:
    """The fixture kitchen: the quickstart demo seed over the throwaway
    database, so every application table exists and the seeded stock
    reconciles with its movement history from the first row (INV-1)."""
    seed_demo(db_path)
    return db_path


@pytest.fixture()
def backup_dir(tmp_path: Path) -> Path:
    """An empty backup directory for this test's copies and state file."""
    path = tmp_path / "backups"
    path.mkdir()
    return path


def _recorded_copy(
    kitchen: Path, backup_dir: Path, name: str, created_at: str
) -> VerifiedCopy:
    """One verified copy: a real online snapshot renamed to its final name,
    with the manifest entry the cycle records for it — path, created time,
    size, SHA-256, and the `source_row_counts` the restore check compares
    against."""
    snapshot = take_snapshot(kitchen, backup_dir)
    final = backup_dir / name
    snapshot.partial_path.rename(final)
    return VerifiedCopy(
        path=str(final),
        created_at=created_at,
        size_bytes=final.stat().st_size,
        sha256=hashlib.sha256(final.read_bytes()).hexdigest(),
        source_row_counts=snapshot.source_row_counts,
    )


@pytest.fixture()
def copies(
    kitchen: Path, backup_dir: Path
) -> tuple[VerifiedCopy, VerifiedCopy]:
    """Two verified copies recorded in the sibling `state.json`: the older
    previous good copy and the newer copy under test (the recorded last good
    backup), so a failure has an unambiguous previous good copy to name."""
    older = _recorded_copy(kitchen, backup_dir, "kitchen-20261116T030012Z.db", OLDER_CREATED)
    newer = _recorded_copy(kitchen, backup_dir, "kitchen-20261117T030012Z.db", NEWER_CREATED)
    write_state(
        backup_dir,
        BackupState(
            schema_version=1,
            cadence="daily",
            next_due=NEXT_DUE,
            last_good_backup=GoodBackup(
                path=newer.path,
                created_at=newer.created_at,
                sha256=newer.sha256,
                size_bytes=newer.size_bytes,
            ),
            last_run=None,
            offsite=None,
            retention_counts=RETENTION,
            verified_copies=[older, newer],
        ),
    )
    return older, newer


def test_valid_restored_copy_passes_and_reports_ready(
    copies: tuple[VerifiedCopy, VerifiedCopy], backup_dir: Path
) -> None:
    _, newer = copies

    result = check_restored_copy(Path(newer.path), backup_dir)

    assert isinstance(result, RestoreCheckResult)
    assert result.ok is True
    assert result.exit_code == 0
    assert result.reason is None
    # The spec's passing scenario: the check reports the copy ready to serve.
    assert "ready" in result.message.lower()


def test_truncated_copy_fails_integrity_and_names_previous_good_copy(
    copies: tuple[VerifiedCopy, VerifiedCopy], backup_dir: Path
) -> None:
    older, newer = copies
    copy_path = Path(newer.path)
    # Truncate mid-file: the header survives, the pages do not, so
    # PRAGMA integrity_check cannot return ok.
    copy_path.write_bytes(copy_path.read_bytes()[:512])

    result = check_restored_copy(copy_path, backup_dir)

    assert result.ok is False
    assert result.exit_code != 0
    assert result.reason == "integrity-failed"
    # The failure directs the operator to the previous good copy.
    assert older.path in result.message


def test_row_count_mismatch_against_recorded_source_counts(
    copies: tuple[VerifiedCopy, VerifiedCopy], backup_dir: Path
) -> None:
    older, newer = copies
    copy_path = Path(newer.path)
    # Remove one committed row from the copy: `ingredient_price` is not part
    # of the stock reconciliation, so this fails the row-count comparison
    # against the recorded reference on its own.
    with contextlib.closing(sqlite3.connect(copy_path)) as conn:
        conn.execute(
            "DELETE FROM ingredient_price"
            " WHERE id = (SELECT MIN(id) FROM ingredient_price)"
        )
        conn.commit()

    result = check_restored_copy(copy_path, backup_dir)

    assert result.ok is False
    assert result.exit_code != 0
    assert result.reason == "row-count-mismatch"
    # The reason names the table that disagrees with the reference.
    assert "ingredient_price" in result.message
    assert older.path in result.message


def test_stock_reconciliation_mismatch_refuses(
    copies: tuple[VerifiedCopy, VerifiedCopy], backup_dir: Path
) -> None:
    older, newer = copies
    copy_path = Path(newer.path)
    # Move a balance without booking a movement: the INV-1 invariant
    # (balance == Σ quantity_signed) no longer holds in the restored copy.
    with contextlib.closing(sqlite3.connect(copy_path)) as conn:
        ingredient_id = conn.execute(
            "SELECT ingredient_id FROM ingredient_stock ORDER BY ingredient_id LIMIT 1"
        ).fetchone()[0]
        conn.execute(
            "UPDATE ingredient_stock SET quantity = quantity + 1"
            " WHERE ingredient_id = ?",
            (ingredient_id,),
        )
        conn.commit()
        name = conn.execute(
            "SELECT name FROM ingredient WHERE id = ?", (ingredient_id,)
        ).fetchone()[0]

    result = check_restored_copy(copy_path, backup_dir)

    assert result.ok is False
    assert result.exit_code != 0
    assert result.reason == "stock-mismatch"
    # The reason names the ingredient whose balance and ledger disagree.
    assert name in result.message
    assert older.path in result.message


def test_missing_reference_state_fails_actionably(
    kitchen: Path, backup_dir: Path
) -> None:
    # A copy with no sibling `state.json` and no state in the configured
    # backup directory: the check has no recorded reference to compare
    # against and must refuse, never guess a pass.
    snapshot = take_snapshot(kitchen, backup_dir)
    copy_path = backup_dir / "kitchen-20261118T030012Z.db"
    snapshot.partial_path.rename(copy_path)

    result = check_restored_copy(copy_path, backup_dir)

    assert result.ok is False
    assert result.exit_code != 0
    assert result.reason == "no-reference"
    # Actionable: the message says what is missing and where.
    assert result.message
    assert "state" in result.message.lower()