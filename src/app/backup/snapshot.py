"""Online consistent snapshot of kitchen.db (research R2, R4; design
§"Snapshot and verification"; spec "Backups do not block kitchen writes").

`take_snapshot` captures the source row counts before the copy, then streams
the database into one fresh `kitchen-<UTC compact timestamp>.partial` file
through a dedicated read-only source connection and
`sqlite3.Connection.backup` — stdlib, page-by-page, peak RSS bounded and
independent of database size, and never a write lock on the source, so the
kitchen keeps serving writes while the copy runs. `source_counts_stable`
re-reads the source after the copy: a committed write between the before/after
reads means the copy is no longer a consistent snapshot, so the partial is
refused and deleted rather than risking a false good copy.

Row counts cover every application table — all `sqlite_master` tables outside
the `sqlite_%` internals — not only the four the frozen 002 named. The rename
from `.partial` to the final `.db` name belongs to the cycle and happens only
after verification passes; nothing in this module renames the copy.
"""

import contextlib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.backup import connection


@dataclass(frozen=True)
class SnapshotResult:
    """One snapshot attempt: the fresh partial copy and the counts captured
    from the source before the copy started."""

    partial_path: Path
    source_row_counts: dict[str, int]

    @property
    def final_path(self) -> Path:
        """The copy's final name once the cycle renames it after verification
        passes (design §"Snapshot and verification")."""
        return self.partial_path.with_suffix(".db")


def read_row_counts(db_path: Path) -> dict[str, int]:
    """Row count of every application table the database itself declares:
    all `sqlite_master` tables outside the `sqlite_%` internals."""
    with contextlib.closing(connection.open_read_connection(db_path)) as conn:
        tables = [
            name
            for (name,) in conn.execute(
                "SELECT name FROM sqlite_master"
                " WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                " ORDER BY name"
            )
        ]
        return {
            name: conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
            for name in tables
        }


def take_snapshot(source_db: Path, backup_dir: Path) -> SnapshotResult:
    """Copy `source_db` online into one fresh `kitchen-<timestamp>.partial`
    file in `backup_dir`, with the source row counts captured first."""
    source_row_counts = read_row_counts(source_db)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    partial_path = backup_dir / f"kitchen-{stamp}.partial"
    try:
        with (
            contextlib.closing(
                connection.open_read_connection(source_db)
            ) as source,
            contextlib.closing(
                connection.open_write_connection(partial_path)
            ) as destination,
        ):
            source.backup(destination)
    except Exception:
        # A copy that never finished is not a copy: it never persists.
        partial_path.unlink(missing_ok=True)
        raise
    return SnapshotResult(
        partial_path=partial_path, source_row_counts=source_row_counts
    )


def source_counts_stable(source_db: Path, result: SnapshotResult) -> bool:
    """True when the source did not move between the before/after reads.

    A committed write in that window makes the copy an inconsistent snapshot:
    the partial is deleted here, so the refused copy never persists and the
    run is recorded `verification-failed` downstream."""
    if read_row_counts(source_db) == result.source_row_counts:
        return True
    result.partial_path.unlink(missing_ok=True)
    return False
