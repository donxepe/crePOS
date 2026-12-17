"""Unit tests for the offsite mirror (database-backup task 4.1).

Pins `app.backup.offsite.sync_offsite(backup_dir, destination, *,
timeout_seconds) -> OffsiteResult` (design §"Cycle order and offsite
honesty"; research R7; the frozen spec requirement "One fixed offsite
destination mirrors the kept local set"). The API these tests fix, which
task 4.2 must implement:

- `sync_offsite` mirrors the backup directory to one fixed destination
  with `rsync -a --delete` in a subprocess under a timeout and captures
  stderr for classification; the returned `OffsiteResult.status` is
  `current`, `behind`, or `unreachable`, and the raw stderr never leaves
  the module (it is not surfaced past the result).
- A local destination is verified by comparing each mirrored file's
  SHA-256 against the local copy: rsync's exit code alone is never
  trusted (frozen contracts/backup-state.md: "Offsite hash match after
  rsync", not "trusting rsync exit code alone").
- A remote destination (`[user@]host:path`) is verified with a follow-up
  `rsync --checksum --dry-run` against the kept set: a nonempty
  difference list is `behind`; a failed exit, a connection-style refusal,
  or a timeout is `unreachable`; a clean dry-run is `current`.

No network and no real `rsync` (constitution Principle III): a fake
`rsync` executable on `PATH` — a shell script whose behaviour
`FAKE_RSYNC_MODE` selects — logs every invocation's argv to
`FAKE_RSYNC_LOG`, so the tests observe the process boundary the same way
the real tool would, locally.

These tests are RED against the current code: `app.backup.offsite` is a
docstring stub (task 4.2 implements it).
"""

import os
from pathlib import Path

import pytest

from app.backup.offsite import OffsiteResult, sync_offsite

MODE_ENV = "FAKE_RSYNC_MODE"

FAKE_RSYNC = """\
#!/bin/sh
# Fake rsync for the offsite unit tests: no network, no real transfer.
# Behaviour is selected by FAKE_RSYNC_MODE; every invocation is logged to
# FAKE_RSYNC_LOG, one space-joined argv line per call.
printf '%s\\n' "$*" >> "$FAKE_RSYNC_LOG"

mode="${FAKE_RSYNC_MODE:-copy}"
case "$mode" in
  hang)
    exec sleep 30
    ;;
  fail-unreachable)
    echo "rsync: connect to host tailnet port 873: Connection refused" >&2
    exit 12
    ;;
  fail-transfer)
    echo "rsync: write failed: No space left on device" >&2
    exit 23
    ;;
esac

# rsync options all start with '-'; the source and destination are the
# non-flag arguments, first source then destination.
src=""
dst=""
dry_run=no
for arg in "$@"; do
  case "$arg" in
    -*)
      [ "$arg" = "--dry-run" ] && dry_run=yes
      ;;
    *)
      if [ -z "$src" ]; then src="$arg"; else dst="$arg"; fi
      ;;
  esac
done

case "$mode" in
  remote-clean)
    # Mirror and checksum dry-run both succeed with an empty difference.
    exit 0
    ;;
  remote-diff)
    # The dry-run difference list is nonempty: the mirror is behind.
    if [ "$dry_run" = yes ]; then
      echo "kitchen-20261117T030000Z.db"
    fi
    exit 0
    ;;
  copy|copy-corrupt)
    mkdir -p "$dst"
    cp -a "${src%/}/." "$dst/"
    if [ "$mode" = copy-corrupt ]; then
      first=$(find "$dst" -type f | head -n 1)
      printf 'corrupted' > "$first"
    fi
    exit 0
    ;;
esac
echo "fake rsync: unknown mode $mode" >&2
exit 99
"""


@pytest.fixture()
def fake_bin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fake `rsync` on `PATH` plus its argv log path. The mode defaults
    to `copy`; each test selects the behaviour it needs."""
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir()
    rsync = bin_dir / "rsync"
    rsync.write_text(FAKE_RSYNC, encoding="utf-8")
    rsync.chmod(0o755)
    log_path = tmp_path / "rsync-argv.log"
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("FAKE_RSYNC_LOG", str(log_path))
    monkeypatch.setenv(MODE_ENV, "copy")
    return log_path


@pytest.fixture()
def backup_dir(tmp_path: Path) -> Path:
    """A backup directory with a small kept set: two distinct copy files
    and the state file, so a hash comparison has content to compare."""
    path = tmp_path / "backups"
    path.mkdir()
    (path / "kitchen-20261116T020000Z.db").write_bytes(b"kitchen-snapshot-one")
    (path / "kitchen-20261117T020000Z.db").write_bytes(b"kitchen-snapshot-two")
    (path / "state.json").write_text("{}", encoding="utf-8")
    return path


def _argv_lines(log_path: Path) -> list[str]:
    return [line for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]


# --- local destination: SHA-256 comparison ----------------------------------------------------------------


def test_a_matching_local_destination_is_current(backup_dir: Path, tmp_path: Path, fake_bin: Path, monkeypatch):
    """Spec: successful sync with matching content is `current` — and
    `current` here means the hashes matched, not that rsync exited 0."""
    monkeypatch.setenv(MODE_ENV, "copy")
    result = sync_offsite(backup_dir, str(tmp_path / "offsite"), timeout_seconds=5.0)
    assert isinstance(result, OffsiteResult)
    assert result.status == "current"


def test_a_corrupted_local_copy_is_behind_even_though_rsync_exited_zero(
    backup_dir: Path, tmp_path: Path, fake_bin: Path, monkeypatch
):
    """The SHA-256 comparison is the guard: a copy that differs from the
    local kept set is `behind` no matter what the exit code said."""
    monkeypatch.setenv(MODE_ENV, "copy-corrupt")
    result = sync_offsite(backup_dir, str(tmp_path / "offsite"), timeout_seconds=5.0)
    assert result.status == "behind"


# --- failure and timeout classification ------------------------------------------------------------------


def test_a_failed_sync_is_behind(backup_dir: Path, tmp_path: Path, fake_bin: Path, monkeypatch):
    """A transfer failure (non-connection) leaves the mirror `behind`."""
    monkeypatch.setenv(MODE_ENV, "fail-transfer")
    result = sync_offsite(backup_dir, str(tmp_path / "offsite"), timeout_seconds=5.0)
    assert result.status == "behind"


def test_a_refused_connection_is_unreachable(backup_dir: Path, tmp_path: Path, fake_bin: Path, monkeypatch):
    """A connection-style refusal is `unreachable`, and the raw stderr
    never leaves the result (it is not surfaced past the module)."""
    monkeypatch.setenv(MODE_ENV, "fail-unreachable")
    result = sync_offsite(backup_dir, str(tmp_path / "offsite"), timeout_seconds=5.0)
    assert result.status == "unreachable"
    assert "Connection refused" not in repr(result)


def test_a_timed_out_sync_is_unreachable(backup_dir: Path, tmp_path: Path, fake_bin: Path, monkeypatch):
    """A hung transfer is killed at the timeout and classified
    `unreachable`: a stuck network must not block the cycle."""
    monkeypatch.setenv(MODE_ENV, "hang")
    result = sync_offsite(backup_dir, str(tmp_path / "offsite"), timeout_seconds=0.5)
    assert result.status == "unreachable"


# --- remote destination: checksum dry-run -------------------------------------------------------------------


def test_a_remote_checksum_dry_run_difference_is_behind(
    backup_dir: Path, fake_bin: Path, monkeypatch
):
    """A nonempty `rsync --checksum --dry-run` difference list means the
    remote kept set does not match: `behind`, not `current`."""
    monkeypatch.setenv(MODE_ENV, "remote-diff")
    result = sync_offsite(backup_dir, "backup@tailnet:/var/backups/crepos", timeout_seconds=5.0)
    assert result.status == "behind"


def test_a_clean_remote_checksum_dry_run_is_current(backup_dir: Path, fake_bin: Path, monkeypatch):
    """An empty dry-run difference list after a successful mirror is
    `current` for a remote destination."""
    monkeypatch.setenv(MODE_ENV, "remote-clean")
    result = sync_offsite(backup_dir, "backup@tailnet:/var/backups/crepos", timeout_seconds=5.0)
    assert result.status == "current"


def test_the_mirror_uses_archive_delete_and_the_remote_check_uses_checksum_dry_run(
    backup_dir: Path, fake_bin: Path, monkeypatch
):
    """The process boundary itself: the mirror runs `rsync -a --delete`
    (stale files removed, so the mirror matches the kept set) and the
    remote verification is a follow-up `rsync --checksum --dry-run`."""
    monkeypatch.setenv(MODE_ENV, "remote-clean")
    sync_offsite(backup_dir, "backup@tailnet:/var/backups/crepos", timeout_seconds=5.0)
    calls = _argv_lines(fake_bin)
    mirror = [line for line in calls if "--dry-run" not in line]
    dry_run = [line for line in calls if "--dry-run" in line]
    assert mirror, "the kept set must be mirrored before any verification"
    assert dry_run, "a remote destination must be verified with a follow-up dry run"
    for call in mirror:
        args = call.split()
        assert "-a" in args and "--delete" in args, f"mirror must be rsync -a --delete: {call!r}"
    for call in dry_run:
        args = call.split()
        assert "--checksum" in args and "--dry-run" in args, (
            f"remote verification must be rsync --checksum --dry-run: {call!r}"
        )