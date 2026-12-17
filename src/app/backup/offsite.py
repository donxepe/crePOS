"""Mirror of the pruned local set to one fixed offsite destination (research
R7; FR-003, INV-B4; spec "One fixed offsite destination mirrors the kept
local set"; design §"Cycle order and offsite honesty").

`sync_offsite` runs only after local verification: it mirrors the backup
directory with `rsync -a --delete` in a subprocess under a timeout, then
verifies the mirror so a zero exit code is never trusted alone
(frozen contracts/backup-state.md: "Offsite hash match after rsync"). A local
destination is verified by comparing each mirrored file's SHA-256 against the
local copy; a remote `[user@]host:path` destination is verified with a
follow-up `rsync --checksum --dry-run` against the kept set — a nonempty
difference list is `behind`, not `current`.

Classification is `current` (mirror verified), `behind` (transfer failed or
mirror does not match), or `unreachable` (timeout, connection-style refusal,
or rsync could not start). Subprocess stderr is captured only to classify the
failure into a fixed reason and never leaves the module: `OffsiteResult`
carries the status and a fixed category, never raw stderr, so a destination
error string cannot be surfaced past this module (design §"Status
derivation"; task 4.2).
"""

import hashlib
import subprocess
from dataclasses import dataclass
from pathlib import Path

CURRENT = "current"
BEHIND = "behind"
UNREACHABLE = "unreachable"

_CHUNK_BYTES = 64 * 1024

# Fixed reason categories for failed results; raw stderr never becomes one of
# these, so failure text cannot reach the browser through a result.
_REASON_TIMEOUT = "timeout"
_REASON_RSYNC_UNAVAILABLE = "rsync-unavailable"
_REASON_CONNECTION_FAILURE = "connection-failure"
_REASON_TRANSFER_FAILED = "transfer-failed"
_REASON_HASH_MISMATCH = "hash-mismatch"
_REASON_MIRROR_MISMATCH = "mirror-mismatch"

# stderr substrings that mean the destination itself could not be reached, as
# opposed to a transfer that started and then failed.
_CONNECTION_MARKERS = (
    "connection refused",
    "connection timed out",
    "no route to host",
    "network is unreachable",
    "unable to connect",
    "could not resolve",
    "name or service not known",
)


@dataclass(frozen=True)
class OffsiteResult:
    """The verdict on one offsite sync. `reason` is a fixed category (or
    None when `current`), never raw stderr."""

    status: str
    reason: str | None


def sync_offsite(
    backup_dir: Path, destination: str, *, timeout_seconds: float
) -> OffsiteResult:
    """Mirror the backup directory to the fixed destination and verify it.

    The destination is one fixed configured value (local path or
    `[user@]host:path`); nothing here discovers or selects destinations.
    A stuck or refused network never blocks the caller: both end as
    `unreachable` at the timeout, and a failed sync never demotes the local
    run (the cycle records the local result separately)."""
    source = f"{backup_dir}/"
    target = destination if destination.endswith("/") else f"{destination}/"
    try:
        mirror = _run_rsync(
            ["rsync", "-a", "--delete", source, target], timeout_seconds
        )
    except subprocess.TimeoutExpired:
        return OffsiteResult(UNREACHABLE, _REASON_TIMEOUT)
    except OSError:
        return OffsiteResult(UNREACHABLE, _REASON_RSYNC_UNAVAILABLE)
    if mirror.returncode != 0:
        return _classify_failure(mirror.stderr)
    if _is_remote(destination):
        return _verify_remote(source, target, timeout_seconds)
    return _verify_local(backup_dir, Path(destination))


def _run_rsync(argv: list[str], timeout_seconds: float) -> subprocess.CompletedProcess[str]:
    """One rsync invocation under a timeout, streams captured for
    classification only. Raises `TimeoutExpired` (the child is killed) or
    `OSError` (rsync could not start) to the caller."""
    return subprocess.run(
        argv, capture_output=True, text=True, timeout=timeout_seconds, check=False
    )


def _is_remote(destination: str) -> bool:
    """`[user@]host:path` carries a colon; a local path never does."""
    return ":" in destination


def _classify_failure(stderr: str) -> OffsiteResult:
    """A failed rsync: a connection-style refusal is `unreachable`, any
    other failure leaves the mirror `behind`. The stderr text itself is
    discarded here and never stored."""
    lowered = stderr.lower()
    if any(marker in lowered for marker in _CONNECTION_MARKERS):
        return OffsiteResult(UNREACHABLE, _REASON_CONNECTION_FAILURE)
    return OffsiteResult(BEHIND, _REASON_TRANSFER_FAILED)


def _verify_local(backup_dir: Path, destination: Path) -> OffsiteResult:
    """Compare each mirrored file's SHA-256 against the local copy; a
    missing or differing file is `behind` even though rsync exited 0."""
    for local_file in sorted(backup_dir.rglob("*")):
        if not local_file.is_file():
            continue
        mirrored = destination / local_file.relative_to(backup_dir)
        if not mirrored.is_file() or _sha256(local_file) != _sha256(mirrored):
            return OffsiteResult(BEHIND, _REASON_HASH_MISMATCH)
    return OffsiteResult(CURRENT, None)


def _verify_remote(
    source: str, target: str, timeout_seconds: float
) -> OffsiteResult:
    """Follow-up `rsync --checksum --dry-run` against the kept set: a
    nonempty difference list is `behind`; a failed or timed-out verification
    is `unreachable` (or `behind` for a non-connection failure); an empty
    difference list is `current`."""
    try:
        dry_run = _run_rsync(
            ["rsync", "-a", "--delete", "--checksum", "--dry-run", source, target],
            timeout_seconds,
        )
    except subprocess.TimeoutExpired:
        return OffsiteResult(UNREACHABLE, _REASON_TIMEOUT)
    except OSError:
        return OffsiteResult(UNREACHABLE, _REASON_RSYNC_UNAVAILABLE)
    if dry_run.returncode != 0:
        return _classify_failure(dry_run.stderr)
    if dry_run.stdout.strip():
        return OffsiteResult(BEHIND, _REASON_MIRROR_MISMATCH)
    return OffsiteResult(CURRENT, None)


def _sha256(path: Path) -> str:
    """The file's SHA-256, streamed in 64 KiB chunks — never a whole-file
    read into memory."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()