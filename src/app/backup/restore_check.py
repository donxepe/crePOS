"""Verification of a restored copy before service resumes (FR-006, contracts/backup-state.md §5).

`PRAGMA integrity_check`, row-count comparison against `state.json`'s recorded
`source_row_counts`, and recomputation of INV-1 (balance == Σ movements) from the
movement rows. Exits non-zero with an actionable reason on mismatch, telling the
operator to restore the previous copy rather than serve.

`check_restored_copy(copy_path, backup_dir)` resolves the reference from a
sibling `state.json` beside the copy, then from the configured backup
directory, and finds the manifest entry recorded for that copy — the check
never guesses a reference from filenames. A corrupt state file raises
`StateError` (corrupt is not missing, and nothing is guessed); a missing
reference everywhere is the `no-reference` refusal, never a guessed pass.

Check order: integrity, then every table's row count against the recorded
`source_row_counts`, then INV-1 — every `ingredient_stock` balance equal to
the sum of its `stock_movement.quantity_signed` rows. Every failure exits
non-zero with a distinct reason code and names the previous good copy (the
older verified manifest entry) to restore instead of serving the failed one.
"""

import contextlib
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from app.backup import connection
from app.backup.snapshot import read_row_counts
from app.backup.state import STATE_FILENAME, BackupState, VerifiedCopy, load_state

NO_REFERENCE = "no-reference"
INTEGRITY_FAILED = "integrity-failed"
ROW_COUNT_MISMATCH = "row-count-mismatch"
STOCK_MISMATCH = "stock-mismatch"

# Distinct non-zero exit codes so `backup-verify` callers can tell the
# refusals apart; the contract only pins "non-zero" (spec: restore check).
EXIT_OK = 0
EXIT_INTEGRITY_FAILED = 1
EXIT_NO_REFERENCE = 2
EXIT_ROW_COUNT_MISMATCH = 3
EXIT_STOCK_MISMATCH = 4

_EXIT_CODES = {
    NO_REFERENCE: EXIT_NO_REFERENCE,
    INTEGRITY_FAILED: EXIT_INTEGRITY_FAILED,
    ROW_COUNT_MISMATCH: EXIT_ROW_COUNT_MISMATCH,
    STOCK_MISMATCH: EXIT_STOCK_MISMATCH,
}

# INV-1 (001/data-model.md): the materialized balance is exactly the sum of
# the signed movement ledger. One query recomputes it from the movement rows
# alone — no stored total is trusted.
_INV1_QUERY = """
    SELECT i.name, s.quantity, COALESCE(SUM(m.quantity_signed), 0)
    FROM ingredient_stock s
    JOIN ingredient i ON i.id = s.ingredient_id
    LEFT JOIN stock_movement m ON m.ingredient_id = s.ingredient_id
    GROUP BY s.ingredient_id, i.name, s.quantity
    HAVING s.quantity <> COALESCE(SUM(m.quantity_signed), 0)
    ORDER BY s.ingredient_id
"""


@dataclass(frozen=True)
class RestoreCheckResult:
    """The verdict on one restored copy: `reason` is None only when `ok`."""

    ok: bool
    exit_code: int
    reason: str | None
    message: str


def check_restored_copy(copy_path: Path, backup_dir: Path) -> RestoreCheckResult:
    """Verify a restored copy against the reference recorded for it.

    The reference is the manifest entry whose recorded path (or filename)
    matches the copy, resolved from a sibling `state.json` first and then
    from `backup_dir`. Integrity, row counts, and INV-1 must all hold for
    `ok=True` and exit code 0; any failure names the previous good copy to
    restore instead. A corrupt state file raises `StateError` — corrupt is
    not missing, and this check never guesses."""
    state = _resolve_state(copy_path, backup_dir)
    if state is None:
        return RestoreCheckResult(
            False,
            EXIT_NO_REFERENCE,
            NO_REFERENCE,
            f"No recorded reference for {copy_path.name}: no state.json beside the copy "
            f"({copy_path.parent / STATE_FILENAME}) and none in the backup directory "
            f"({backup_dir / STATE_FILENAME}). The restore check never guesses a pass; "
            "record the copy in state.json (or run the check from a directory that "
            "carries its recorded reference) before serving.",
        )
    entry = _find_entry(state.verified_copies, copy_path)
    if entry is None:
        return RestoreCheckResult(
            False,
            EXIT_NO_REFERENCE,
            NO_REFERENCE,
            f"{copy_path.name} has no verified-copy entry in the resolved state record, "
            "so there is no recorded reference to compare it against: the restore "
            "check never guesses a pass for an unrecorded copy.",
        )
    previous = _previous_good_copy(state.verified_copies, entry)

    if not _integrity_ok(copy_path):
        return _failure(
            INTEGRITY_FAILED,
            f"{copy_path.name} failed PRAGMA integrity_check: the file is truncated or "
            "corrupt and cannot be served.",
            previous,
        )
    try:
        copy_counts = read_row_counts(copy_path)
    except sqlite3.Error as exc:
        return _failure(
            ROW_COUNT_MISMATCH,
            f"{copy_path.name} cannot be read for the row-count comparison: {exc}",
            previous,
        )
    mismatch = _first_row_count_mismatch(entry.source_row_counts, copy_counts)
    if mismatch is not None:
        table, recorded, found = mismatch
        return _failure(
            ROW_COUNT_MISMATCH,
            f"{copy_path.name} disagrees with its recorded reference: table {table} has "
            f"{found} rows, the reference recorded {recorded}.",
            previous,
        )
    mismatched = _inv1_violations(copy_path)
    if mismatched:
        name, balance, movement_sum = mismatched
        return _failure(
            STOCK_MISMATCH,
            f"{copy_path.name} violates INV-1 for ingredient {name}: balance {balance} "
            f"does not equal the movement sum {movement_sum}.",
            previous,
        )
    return RestoreCheckResult(
        True,
        EXIT_OK,
        None,
        f"{copy_path.name} passed integrity, row-count, and stock reconciliation "
        "checks against its recorded reference: ready to serve.",
    )


def _resolve_state(copy_path: Path, backup_dir: Path) -> BackupState | None:
    """The reference record: sibling `state.json` beside the copy first, then
    the configured backup directory. `None` only when neither exists."""
    state = load_state(copy_path.parent)
    if state is not None:
        return state
    return load_state(backup_dir)


def _find_entry(
    copies: list[VerifiedCopy], copy_path: Path
) -> VerifiedCopy | None:
    """The manifest entry recorded for this copy: exact path match first,
    then filename, so a moved copy still resolves to its own reference."""
    for entry in copies:
        if Path(entry.path) == copy_path:
            return entry
    for entry in copies:
        if Path(entry.path).name == copy_path.name:
            return entry
    return None


def _previous_good_copy(
    copies: list[VerifiedCopy], entry: VerifiedCopy
) -> VerifiedCopy | None:
    """The newest verified copy older than `entry` — the previous good copy
    the failure message directs the operator to restore."""
    earlier = [c for c in copies if c.created_at < entry.created_at]
    if not earlier:
        return None
    return max(earlier, key=lambda c: c.created_at)


def _integrity_ok(copy_path: Path) -> bool:
    """True only when `PRAGMA integrity_check` returns exactly `ok`; a copy
    that cannot be opened or read at all (truncated, missing, malformed)
    fails here rather than passing on its header alone."""
    try:
        with contextlib.closing(
            connection.open_read_connection(copy_path)
        ) as conn:
            return conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    except sqlite3.Error:
        return False


def _first_row_count_mismatch(
    recorded: dict[str, int], found: dict[str, int]
) -> tuple[str, int, int] | None:
    """The first (sorted) table whose count disagrees with the reference,
    or None when every table matches exactly."""
    for table in sorted(set(recorded) | set(found)):
        if recorded.get(table) != found.get(table):
            return table, recorded.get(table, -1), found.get(table, -1)
    return None


def _inv1_violations(copy_path: Path) -> tuple[str, int, int] | None:
    """The first ingredient whose `ingredient_stock` balance does not equal
    the sum of its `stock_movement.quantity_signed` rows, or None when INV-1
    holds for every ingredient."""
    with contextlib.closing(
        connection.open_read_connection(copy_path)
    ) as conn:
        row = conn.execute(_INV1_QUERY).fetchone()
    if row is None:
        return None
    name, balance, movement_sum = row
    return name, balance, movement_sum


def _failure(
    reason: str, detail: str, previous: VerifiedCopy | None
) -> RestoreCheckResult:
    """A non-zero refusal: the detail plus the actionable direction to the
    previous good copy, or the honest note that none is recorded."""
    if previous is not None:
        detail = f"{detail} Restore the previous good copy instead of serving: {previous.path}."
    else:
        detail = (
            f"{detail} No earlier verified copy is recorded, so there is no "
            "previous good copy to restore; resolve the damage before serving."
        )
    return RestoreCheckResult(False, _EXIT_CODES[reason], reason, detail)
