"""Integration coverage for the online snapshot and its verification chain
(database-backup task 3.1; design §"Snapshot and verification"; spec "A copy
counts only after verification" and "Backups do not block kitchen writes").

Pins the contract of `app.backup.snapshot` and `app.backup.verify` — the API
task 3.2 must implement — over a fixture kitchen: the quickstart demo seed on
a throwaway database, so every application table exists and the seeded tables
(users, ingredients, stock movements, recipes) carry rows.

- `read_row_counts(db_path)` enumerates every application table from the
  database's own schema metadata — not only the four tables frozen 002
  named — and returns `{table: row_count}`.
- `take_snapshot(source_db, backup_dir)` copies the source online via
  `sqlite3.Connection.backup` into one fresh `kitchen-*.partial` file and
  captures the source row counts before the copy.
- `source_counts_stable(source_db, result)` re-reads the source after the
  snapshot: a write that changed the source between the before/after reads
  refuses the copy with `verification-failed` and deletes the partial file.
- `verify_snapshot(copy_path, source_row_counts)` runs `PRAGMA
  integrity_check` on the copy and compares every table's row count with the
  captured reference, streaming the SHA-256 (64 KiB chunks) and returning it
  only when the copy passes; any failure deletes the copy and returns
  `verified=False` with reason `verification-failed` and no hash.
- The snapshot never blocks a writer: with another connection holding an
  open `BEGIN IMMEDIATE` write transaction, the snapshot completes and the
  copy carries committed state only.

These tests are RED against the current code: `app.backup.snapshot` and
`app.backup.verify` are docstring-only stubs, so none of the names above
exist yet (task 3.2 implements them).
"""

import contextlib
import hashlib
import sqlite3
from pathlib import Path

import pytest

from app.backup.snapshot import read_row_counts, source_counts_stable, take_snapshot
from app.backup.verify import verify_snapshot
from app.cli import seed_demo

# Design §Snapshot and verification names these families explicitly; the
# schema-equality assertion in the first test proves the enumeration covers
# all of them, not just the four tables the frozen 002 contract named.
NAMED_TABLE_FAMILIES = {
    "order",
    "sale",
    "modifier_group",
    "user",
    "recipe",
    "stock_movement",
    "production_entry",
}


@pytest.fixture()
def kitchen(db_path: Path) -> Path:
    """The fixture kitchen: the quickstart demo seed over the throwaway
    database, so every application table exists and the seeded tables carry
    rows (the demo seed builds the schema itself)."""
    seed_demo(db_path)
    return db_path


@pytest.fixture()
def backup_dir(tmp_path: Path) -> Path:
    """An empty backup directory for this test's copies."""
    path = tmp_path / "backups"
    path.mkdir()
    return path


def _user_tables(db_path: Path) -> set[str]:
    """Every application table the database itself declares: all
    `sqlite_master` tables outside the `sqlite_%` internals — the same
    metadata the row-count enumeration must walk."""
    with contextlib.closing(
        sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    ) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master"
            " WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
    return {name for (name,) in rows}


def _add_category(db_path: Path, name: str) -> None:
    """One committed row in the FK-free `category` table — the writer's
    footprint in these tests."""
    with contextlib.closing(sqlite3.connect(db_path)) as conn:
        conn.execute(
            "INSERT INTO category (name, sort_order, hidden) VALUES (?, 99, 0)", (name,)
        )
        conn.commit()


def _copy_category_count(copy_path: Path) -> int:
    """The `category` row count of a copy file."""
    with contextlib.closing(sqlite3.connect(copy_path)) as conn:
        return conn.execute("SELECT COUNT(*) FROM category").fetchone()[0]


def test_successful_online_snapshot(kitchen: Path, backup_dir: Path) -> None:
    result = take_snapshot(kitchen, backup_dir)

    # One fresh partial copy, named after the kitchen, nothing else in the
    # directory: the rename to the final name happens only after verification
    # passes (the cycle's job), so the snapshot leaves exactly this file.
    assert [p.name for p in sorted(backup_dir.iterdir())] == [result.partial_path.name]
    assert result.partial_path.name.startswith("kitchen-")
    assert result.partial_path.name.endswith(".partial")

    # The captured counts cover every application table, with rows where the
    # seed wrote them.
    counts = result.source_row_counts
    assert set(counts) == _user_tables(kitchen)
    assert NAMED_TABLE_FAMILIES <= set(counts)
    assert counts["user"] > 0
    assert counts["ingredient"] > 0

    # The source did not move between the reads, so the copy stays for
    # verification and passes it: integrity, row counts, streamed hash.
    assert source_counts_stable(kitchen, result) is True
    assert result.partial_path.exists()

    verified = verify_snapshot(result.partial_path, counts)
    assert verified.verified is True
    assert verified.reason is None
    assert (
        verified.sha256 == hashlib.sha256(result.partial_path.read_bytes()).hexdigest()
    )

    # The copy is a readable, faithful database: same counts table by table.
    assert read_row_counts(result.partial_path) == counts


def test_snapshot_completes_while_a_writer_holds_an_open_write_transaction(
    kitchen: Path, backup_dir: Path
) -> None:
    counts_before = read_row_counts(kitchen)

    # A second connection holds an open BEGIN IMMEDIATE write transaction
    # with an uncommitted row — the RESERVED write lock is out there.
    writer = sqlite3.connect(kitchen)
    writer.isolation_level = None  # explicit transaction control
    writer.execute("BEGIN IMMEDIATE")
    writer.execute(
        "INSERT INTO category (name, sort_order, hidden) VALUES ('ghost', 99, 0)"
    )
    try:
        # The snapshot completes while the writer holds the lock: an
        # implementation that write-locked the source fails here
        # ("database is locked") instead of producing a copy.
        result = take_snapshot(kitchen, backup_dir)

        # The copy carries committed state only: the uncommitted row is
        # absent and the category count is the pre-transaction one.
        assert _copy_category_count(result.partial_path) == counts_before["category"]
        with contextlib.closing(sqlite3.connect(result.partial_path)) as copy:
            ghosts = copy.execute(
                "SELECT COUNT(*) FROM category WHERE name = 'ghost'"
            ).fetchone()[0]
        assert ghosts == 0

        # The uncommitted write changed no committed count: the source is
        # stable and the copy verifies.
        assert source_counts_stable(kitchen, result) is True
        assert (
            verify_snapshot(result.partial_path, result.source_row_counts).verified
            is True
        )

        # Normal writes are not blocked by the backup: the writer commits.
        writer.execute("COMMIT")
    finally:
        writer.close()


def test_source_row_count_change_between_reads_is_detected(
    kitchen: Path, backup_dir: Path
) -> None:
    result = take_snapshot(kitchen, backup_dir)

    # A committed write lands between the before and after reads: the source
    # moved, so the copy can no longer be trusted as a consistent snapshot.
    _add_category(kitchen, "between-reads")

    assert source_counts_stable(kitchen, result) is False
    # The refused copy does not persist: a failed copy never stays on disk
    # (the run is recorded `verification-failed` downstream).
    assert not result.partial_path.exists()


def test_integrity_check_failure_refuses_and_deletes_the_copy(
    kitchen: Path, backup_dir: Path
) -> None:
    result = take_snapshot(kitchen, backup_dir)

    # Truncate the copy mid-file: the header survives, the pages do not, so
    # PRAGMA integrity_check cannot return ok.
    data = result.partial_path.read_bytes()
    result.partial_path.write_bytes(data[:512])

    verified = verify_snapshot(result.partial_path, result.source_row_counts)
    assert verified.verified is False
    assert verified.reason == "verification-failed"
    assert verified.sha256 is None  # the hash is recorded only after verification
    assert not result.partial_path.exists()


def test_row_count_mismatch_refuses_and_deletes_the_copy(
    kitchen: Path, backup_dir: Path
) -> None:
    result = take_snapshot(kitchen, backup_dir)

    # Mutate the copy after the snapshot: one table now disagrees with the
    # captured reference, so the copy is not a faithful snapshot.
    with contextlib.closing(sqlite3.connect(result.partial_path)) as copy:
        copy.execute(
            "INSERT INTO category (name, sort_order, hidden) VALUES ('drift', 99, 0)"
        )
        copy.commit()

    verified = verify_snapshot(result.partial_path, result.source_row_counts)
    assert verified.verified is False
    assert verified.reason == "verification-failed"
    assert verified.sha256 is None
    assert not result.partial_path.exists()


def test_streaming_sha256_matches_the_file_and_requires_verification(
    kitchen: Path, backup_dir: Path
) -> None:
    result = take_snapshot(kitchen, backup_dir)
    digest = hashlib.sha256(result.partial_path.read_bytes()).hexdigest()

    # The streamed hash is the file's true hash — chunking is internal, the
    # digest is the observable contract — and it is returned only because
    # the copy verified (the failure cases above assert it stays None).
    verified = verify_snapshot(result.partial_path, result.source_row_counts)
    assert verified.verified is True
    assert verified.sha256 == digest
    assert len(verified.sha256) == 64
