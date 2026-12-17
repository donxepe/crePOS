"""Verification chain for a snapshot copy (research R5; contracts/backup-state.
md §4, corrected by this change: every application table, not the four the
frozen 002 named; design §"Snapshot and verification"; spec "A copy counts
only after verification").

A copy is verified only when, in order, `PRAGMA integrity_check` returns `ok`,
every application table's row count equals the source count captured at
snapshot time, and the SHA-256 has been streamed (64 KiB chunks). Any failure
deletes the copy and returns `verified=False` with reason `verification-failed`
and no hash — a failed copy never persists and never becomes the last good
backup. The rename to the final `.db` name is the cycle's, and only after this
returns verified."""

import contextlib
import hashlib
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from app.backup import connection
from app.backup.snapshot import read_row_counts

VERIFICATION_FAILED = "verification-failed"
_CHUNK_BYTES = 64 * 1024


@dataclass(frozen=True)
class VerificationResult:
    """The verdict on one copy. The hash exists only when the copy verified;
    a failed copy carries the reason and no hash."""

    verified: bool
    reason: str | None
    sha256: str | None


def verify_snapshot(
    copy_path: Path, source_row_counts: dict[str, int]
) -> VerificationResult:
    """Verify one snapshot copy against the counts captured at snapshot time.

    Integrity, then row counts, then the streamed hash; the copy is deleted on
    any failure, and only a verified copy keeps its hash and its file."""
    try:
        passes = _integrity_ok(copy_path) and (
            read_row_counts(copy_path) == source_row_counts
        )
    except sqlite3.DatabaseError:
        passes = False
    if not passes:
        # A failed copy never persists: the run is recorded
        # `verification-failed` downstream and the previous good copy remains.
        copy_path.unlink(missing_ok=True)
        return VerificationResult(False, VERIFICATION_FAILED, None)
    return VerificationResult(True, None, _stream_sha256(copy_path))


def _integrity_ok(copy_path: Path) -> bool:
    """True only when `PRAGMA integrity_check` returns exactly `ok`; a copy
    that cannot be opened or read at all (a truncated file, for example) fails
    here rather than passing on its header alone."""
    try:
        with contextlib.closing(
            connection.open_read_connection(copy_path)
        ) as conn:
            return conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    except sqlite3.DatabaseError:
        return False


def _stream_sha256(path: Path) -> str:
    """The file's SHA-256, streamed in 64 KiB chunks — never a whole-file read
    into memory."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()
