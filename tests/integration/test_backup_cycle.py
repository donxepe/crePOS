"""Integration coverage for the backup cycle orchestration (database-backup
task 4.3; design §"One cycle entry, a lock, and persisted scheduling" and
§"Cycle order and offsite honesty"; frozen contracts/backup-state.md §1).

Pins `app.backup.cycle.run_cycle(config, source_db, *, now=…,
offsite_timeout_seconds=…)` — the single cycle path the CLI `backup-now` and
the scheduler subprocess both use — and its `CycleResult` (`outcome`/
`reason`), over a fixture kitchen:

- Two consecutive cycles each record a verified copy in the manifest, move
  `last_good_backup` to the newest copy, advance `next_due` by the persisted
  cadence, and append one good `ScheduledRun` to the append-only run log.
- A failed verification deletes the new copy, leaves the previous good copy
  as `last_good_backup`, and appends a failed run with reason
  `verification-failed`.
- Pruning runs before the offsite sync: the mirror carries only the kept
  set, so a pruned file never reaches the offsite side.
- An offsite failure leaves the local run good and local protection current
  while the derived status is not fully protected (offsite not `current`).
- A second invocation while the exclusive `<backup_dir>/.lock` is held
  returns the busy result and records no run (design: a concurrent run is
  refused without writing a run record).

Offsite destinations run through the local fake `rsync` double used by
tests/unit/test_backup_offsite.py: no network, no real transfer (constitution
Principle III). Every recorded time comes from the injected `now`, so the
whole cycle is deterministic (design §Risks "Test determinism").

These tests are RED against the current code: `app.backup.cycle` is a
docstring-only stub, so `run_cycle`/`CycleResult` do not exist yet (task 4.4
implements them).
"""

import fcntl
import hashlib
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.backup import snapshot as snapshot_module
from app.backup.config import BackupConfig
from app.backup.cycle import CycleResult, run_cycle
from app.backup.snapshot import read_row_counts
from app.backup.state import (
    BackupState,
    VerifiedCopy,
    check_last_good,
    load_runs,
    load_state,
    write_state,
)
from app.backup.status import derive_status
from app.cli import seed_demo

NOW = datetime(2026, 11, 17, 3, 0, 0, tzinfo=UTC)
OFFSITE_TIMEOUT_SECONDS = 5.0
RETENTION = {"daily": 7, "weekly": 4, "monthly": 12}
MODE_ENV = "FAKE_RSYNC_MODE"

FAKE_RSYNC = """\
#!/bin/sh
# Fake rsync for the cycle integration tests: no network, no real transfer.
# Behaviour is selected by FAKE_RSYNC_MODE; every invocation is logged to
# FAKE_RSYNC_LOG, one space-joined argv line per call.
printf '%s\\n' "$*" >> "$FAKE_RSYNC_LOG"

mode="${FAKE_RSYNC_MODE:-copy}"
case "$mode" in
  fail-unreachable)
    echo "rsync: connect to host tailnet port 873: Connection refused" >&2
    exit 12
    ;;
esac

# rsync options all start with '-'; the source and destination are the
# non-flag arguments, first source then destination.
src=""
dst=""
for arg in "$@"; do
  case "$arg" in
    -*)
      ;;
    *)
      if [ -z "$src" ]; then src="$arg"; else dst="$arg"; fi
      ;;
  esac
done

case "$mode" in
  copy)
    mkdir -p "$dst"
    cp -a "${src%/}/." "$dst/"
    exit 0
    ;;
esac
echo "fake rsync: unknown mode $mode" >&2
exit 99
"""


def _iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _copy_names(directory: Path) -> set[str]:
    return {p.name for p in directory.glob("kitchen-*.db")}


@pytest.fixture()
def kitchen(db_path: Path) -> Path:
    """The fixture kitchen: the quickstart demo seed over the throwaway
    database, so every application table exists and the seeded tables carry
    rows (same fixture basis as tests/integration/test_backup_snapshot_verify)."""
    seed_demo(db_path)
    return db_path


@pytest.fixture()
def backup_dir(tmp_path: Path) -> Path:
    """An empty backup directory for this test's copies and state files."""
    path = tmp_path / "backups"
    path.mkdir()
    return path


@pytest.fixture()
def config(backup_dir: Path) -> BackupConfig:
    """A configured kitchen (daily cadence, local-only) anchored at this
    test's backup directory."""
    configured = BackupConfig.from_env({"CREPOS_BACKUP_DIR": str(backup_dir)})
    assert configured is not None
    return configured


@pytest.fixture()
def fake_bin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fake `rsync` on `PATH` plus its argv log path (the same process
    boundary double as the offsite unit tests); the mode defaults to `copy`."""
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
def offsite_dir(tmp_path: Path) -> Path:
    """The local offsite destination directory (does not exist yet: the fake
    rsync creates it when the mirror runs)."""
    return tmp_path / "offsite"


@pytest.fixture()
def offsite_config(backup_dir: Path, offsite_dir: Path, fake_bin: Path) -> BackupConfig:
    """A configured kitchen with a local offsite destination; needs the fake
    `rsync` on `PATH` because an offsite destination requires rsync."""
    configured = BackupConfig.from_env(
        {"CREPOS_BACKUP_DIR": str(backup_dir), "CREPOS_OFFSITE": str(offsite_dir)}
    )
    assert configured is not None
    return configured


# --- two consecutive cycles ----------------------------------------------------------------


def test_two_consecutive_cycles_record_verified_copies_manifest_last_good_next_due_and_runs(
    kitchen: Path, backup_dir: Path, config: BackupConfig
) -> None:
    """Spec: every scheduled occurrence ends as a recorded good backup and
    the next due time is advanced; the manifest, last good, and the
    append-only run log all reflect both cycles."""
    now2 = NOW + timedelta(minutes=30)

    first = run_cycle(config, kitchen, now=NOW, offsite_timeout_seconds=OFFSITE_TIMEOUT_SECONDS)
    assert isinstance(first, CycleResult)
    assert first.outcome == "good"
    assert first.reason is None

    state = load_state(backup_dir)
    assert state is not None
    assert state.schema_version == 1
    assert state.cadence == "daily"
    assert datetime.fromisoformat(state.next_due) == NOW + timedelta(days=1)
    assert len(state.verified_copies) == 1
    good = state.last_good_backup
    assert good is not None
    assert datetime.fromisoformat(good.created_at) == NOW
    assert good.path.startswith("kitchen-") and good.path.endswith(".db")
    assert (backup_dir / Path(good.path).name).is_file()
    assert check_last_good(backup_dir, state).usable is True
    assert state.offsite is None  # no destination configured: no offsite record

    runs = load_runs(backup_dir)
    assert len(runs) == 1
    assert runs[0].outcome == "good"
    assert runs[0].reason is None
    assert runs[0].copy_path is not None
    assert Path(runs[0].copy_path).name == Path(good.path).name

    second = run_cycle(config, kitchen, now=now2, offsite_timeout_seconds=OFFSITE_TIMEOUT_SECONDS)
    assert second.outcome == "good"
    assert second.reason is None

    state = load_state(backup_dir)
    assert state is not None

    # Two verified copies in the manifest, each a faithful record of its file.
    assert len(state.verified_copies) == 2
    assert sorted(datetime.fromisoformat(e.created_at) for e in state.verified_copies) == sorted(
        [NOW, now2]
    )
    source_counts = read_row_counts(kitchen)
    for entry in state.verified_copies:
        copy_path = Path(entry.path)
        if not copy_path.is_absolute():
            copy_path = backup_dir / copy_path
        assert copy_path.is_file()
        assert copy_path.stat().st_size == entry.size_bytes
        assert _sha256(copy_path) == entry.sha256
        assert entry.source_row_counts == source_counts

    # The last good backup moved to the newest copy and stays usable.
    good = state.last_good_backup
    assert good is not None
    assert datetime.fromisoformat(good.created_at) == now2
    newest = max(state.verified_copies, key=lambda e: e.created_at)
    assert Path(good.path).name == Path(newest.path).name
    assert check_last_good(backup_dir, state).usable is True

    # The next due time advanced from the second run, by the daily cadence.
    assert datetime.fromisoformat(state.next_due) == now2 + timedelta(days=1)

    # The run log is append-only: one good ScheduledRun per cycle.
    runs = load_runs(backup_dir)
    assert len(runs) == 2
    assert [r.outcome for r in runs] == ["good", "good"]
    assert all(r.reason is None for r in runs)
    assert all(r.run_id for r in runs)
    assert len({r.run_id for r in runs}) == 2
    assert {Path(r.copy_path).name for r in runs} == {
        Path(e.path).name for e in state.verified_copies
    }

    # Both cycles renamed their copies to final names; nothing partial survives.
    assert len(_copy_names(backup_dir)) == 2
    assert list(backup_dir.glob("*.partial")) == []


# --- failed verification ----------------------------------------------------------------


def test_failed_verification_leaves_the_prior_copy_and_records_a_failed_run(
    kitchen: Path, backup_dir: Path, config: BackupConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Spec: a cycle that fails before producing a verified copy records a
    failed run with its reason and `last_good_backup` is unchanged; the failed
    copy is deleted in the same cycle."""
    first = run_cycle(config, kitchen, now=NOW, offsite_timeout_seconds=OFFSITE_TIMEOUT_SECONDS)
    assert first.outcome == "good"
    prior_state = load_state(backup_dir)
    assert prior_state is not None
    prior_good = prior_state.last_good_backup
    assert prior_good is not None

    # Fault injection at the snapshot boundary: the row counts captured before
    # the copy are wrong (one table off), so the real verification chain —
    # integrity, then row counts against the captured reference — must refuse
    # the copy. The copy's own counts come through verify's own reference to
    # read_row_counts, which stays faithful, so the mismatch surfaces there.
    real_read_row_counts = read_row_counts

    def _miscounted_source(db_path: Path) -> dict[str, int]:
        counts = real_read_row_counts(db_path)
        if db_path == kitchen and counts.get("ingredient", 0) > 0:
            counts = dict(counts)
            counts["ingredient"] = counts["ingredient"] + 1
        return counts

    monkeypatch.setattr(snapshot_module, "read_row_counts", _miscounted_source)

    second = run_cycle(
        config, kitchen, now=NOW + timedelta(minutes=30), offsite_timeout_seconds=OFFSITE_TIMEOUT_SECONDS
    )
    assert second.outcome == "failed"
    assert second.reason == "verification-failed"

    # The failed copy never persists: only the prior copy is on disk, and the
    # previous good copy remains the last good backup, untouched.
    prior_copy = backup_dir / Path(prior_good.path).name
    assert prior_copy.is_file()
    assert list(backup_dir.glob("*.partial")) == []
    assert _copy_names(backup_dir) == {Path(prior_good.path).name}

    state = load_state(backup_dir)
    assert state is not None
    assert state.last_good_backup == prior_good
    assert [Path(e.path).name for e in state.verified_copies] == [Path(prior_good.path).name]

    # The failed run is recorded with its reason, and carries no copy.
    runs = load_runs(backup_dir)
    assert len(runs) == 2
    assert runs[0].outcome == "good"
    assert runs[1].outcome == "failed"
    assert runs[1].reason == "verification-failed"
    assert runs[1].copy_path is None


# --- pruning before sync ----------------------------------------------------------------


def test_pruning_runs_before_the_offsite_sync_so_the_mirror_carries_only_the_kept_set(
    kitchen: Path,
    backup_dir: Path,
    offsite_config: BackupConfig,
    offsite_dir: Path,
) -> None:
    """Design: the cycle prunes old verified copies, then mirrors the kept
    set — so a file selected for deletion can never reach the offsite side,
    and the mirror also carries the state/run evidence."""
    # Seed a manifest of six old copies (beyond the 7/4/12 window) and one
    # recent copy (yesterday), all present on disk, through the real codec.
    old_days_ago = [400, 445, 490, 535, 580, 625]
    entries: list[VerifiedCopy] = []
    for days_ago in old_days_ago:
        moment = NOW - timedelta(days=days_ago)
        name = f"kitchen-{moment.strftime('%Y%m%dT%H%M%S')}Z.db"
        copy = backup_dir / name
        copy.write_bytes(f"old copy {days_ago}".encode())
        entries.append(
            VerifiedCopy(
                path=name,
                created_at=_iso(moment),
                size_bytes=copy.stat().st_size,
                sha256=_sha256(copy),
                source_row_counts={},
            )
        )
    recent_moment = NOW - timedelta(days=1)
    recent_name = f"kitchen-{recent_moment.strftime('%Y%m%dT%H%M%S')}Z.db"
    recent_copy = backup_dir / recent_name
    recent_copy.write_bytes(b"recent copy")
    entries.append(
        VerifiedCopy(
            path=recent_name,
            created_at=_iso(recent_moment),
            size_bytes=recent_copy.stat().st_size,
            sha256=_sha256(recent_copy),
            source_row_counts={},
        )
    )
    write_state(
        backup_dir,
        BackupState(
            schema_version=1,
            cadence="daily",
            next_due=_iso(NOW + timedelta(hours=1)),
            last_good_backup=None,
            last_run=None,
            offsite=None,
            retention_counts=dict(RETENTION),
            verified_copies=entries,
        ),
    )

    result = run_cycle(offsite_config, kitchen, now=NOW, offsite_timeout_seconds=OFFSITE_TIMEOUT_SECONDS)
    assert result.outcome == "good"

    # The six old copies are pruned from disk; the recent copy and the new
    # verified copy survive by age/count.
    for days_ago in old_days_ago:
        moment = NOW - timedelta(days=days_ago)
        assert not (backup_dir / f"kitchen-{moment.strftime('%Y%m%dT%H%M%S')}Z.db").exists()
    assert recent_copy.is_file()

    state = load_state(backup_dir)
    assert state is not None
    assert state.last_good_backup is not None
    new_name = Path(state.last_good_backup.path).name
    kept_names = {Path(e.path).name for e in state.verified_copies}
    assert kept_names == {recent_name, new_name}

    # The mirror was taken after pruning: it carries exactly the kept copies
    # plus the state/run evidence, and never a pruned file.
    assert _copy_names(offsite_dir) == kept_names
    assert (offsite_dir / "state.json").is_file()
    assert (offsite_dir / "runs.jsonl").is_file()
    assert state.offsite is not None
    assert state.offsite.status == "current"


# --- offsite failure honesty ----------------------------------------------------------------


def test_offsite_failure_leaves_local_protection_current_but_not_fully_protected(
    kitchen: Path,
    backup_dir: Path,
    offsite_config: BackupConfig,
    fake_bin: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Spec: an unreachable destination leaves the local copy recorded as
    good, the offsite status `unreachable`, and the report shows local
    current with fully protected false — never full protection without a
    current offsite copy."""
    monkeypatch.setenv(MODE_ENV, "fail-unreachable")

    result = run_cycle(offsite_config, kitchen, now=NOW, offsite_timeout_seconds=OFFSITE_TIMEOUT_SECONDS)

    # The local run is good: the copy verified and became the last good
    # backup, and the final state records the failed sync.
    assert result.outcome == "good"
    state = load_state(backup_dir)
    assert state is not None
    good = state.last_good_backup
    assert good is not None
    assert check_last_good(backup_dir, state).usable is True
    assert state.offsite is not None
    assert state.offsite.status == "unreachable"
    assert state.last_run is not None
    assert state.last_run.outcome == "good"
    assert state.last_run.offsite_status == "unreachable"

    runs = load_runs(backup_dir)
    assert len(runs) == 1
    assert runs[0].outcome == "good"

    # The derived status keeps local protection current but never claims full
    # protection: `behind` with the recorded offsite reason as the flag.
    status = derive_status(offsite_config, NOW)
    assert status.protection is not None
    assert status.protection.local_current is True
    assert status.protection.fully_protected is False
    assert status.state == "behind"
    assert status.flag is not None
    assert status.flag.reason == "offsite-unreachable"


# --- the lock refuses a concurrent run ------------------------------------------------


def test_a_second_invocation_while_the_lock_is_held_returns_busy_without_a_run_record(
    kitchen: Path, backup_dir: Path, config: BackupConfig
) -> None:
    """Design: the cycle takes an exclusive flock on `<backup_dir>/.lock`; a
    concurrent invocation is refused with the busy result and records no run
    and writes no state."""
    lock_fd = os.open(backup_dir / ".lock", os.O_RDWR | os.O_CREAT)
    fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        result = run_cycle(config, kitchen, now=NOW, offsite_timeout_seconds=OFFSITE_TIMEOUT_SECONDS)
        assert result.outcome == "busy"
        # The refused invocation records nothing: no run, no state, no copies.
        assert load_runs(backup_dir) == []
        assert not (backup_dir / "state.json").exists()
        assert _copy_names(backup_dir) == set()
        assert list(backup_dir.glob("*.partial")) == []
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)

    # Once the lock is free, the same path runs normally.
    again = run_cycle(config, kitchen, now=NOW, offsite_timeout_seconds=OFFSITE_TIMEOUT_SECONDS)
    assert again.outcome == "good"
    assert len(load_runs(backup_dir)) == 1