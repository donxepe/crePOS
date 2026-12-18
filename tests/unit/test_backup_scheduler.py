"""Unit tests for the in-process backup scheduler (database-backup task 4.5).

Pins the `app.backup.scheduler` contract (design §"One cycle entry, a lock,
and persisted scheduling"; spec "Backups run on a persisted schedule" and its
"downtime is recorded as missed runs" scenario). The API these tests fix,
which task 4.6 must implement:

- `start_scheduler(backup, source_db, *, clock, spawn_cycle)` builds the
  scheduler and runs the synchronous startup phase: with no state it
  initializes state with the configured cadence and an immediate `next_due`
  (a fresh deployment takes its first backup promptly); otherwise it records
  one `missed` run (`reason: app-not-running`) per cadence boundary elapsed
  while the app was down and re-anchors `next_due` to the first boundary in
  the future. It returns `None` — building and starting nothing — when
  `backup is None`, the shipped truth of a kitchen with backups disabled.
  Omitted `clock`/`spawn_cycle` fall back to the real UTC clock and the
  `python -m app.backup.cycle` subprocess that production uses.
- `BackupScheduler` computes due time from the persisted `state.json` through
  the injected clock, never from process start. `spawn_if_due()` drives that
  due calculation directly (one pass: re-read state, spawn only when the
  clock has reached `next_due`, report whether a cycle was spawned); `wake()`
  interrupts the waiting thread when the API changes the cadence; `stop()`
  shuts down cleanly.

Tests inject a fake clock and a fake cycle spawner, so no real thread timing,
no subprocess, and no wall clock enters the assertions (design: "tests inject
a clock and drive the scheduler's due calculation directly").

These tests are RED against the current code: `app.backup.scheduler` is a
docstring-only stub, so `start_scheduler`/`BackupScheduler` do not exist yet
(task 4.6 implements them).
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.backup.config import BackupConfig
from app.backup.scheduler import BackupScheduler, start_scheduler
from app.backup.state import (
    SCHEMA_VERSION,
    BackupState,
    load_runs,
    load_state,
    write_state,
)

NOW = datetime(2026, 11, 17, 3, 0, 0, tzinfo=UTC)
RETENTION = {"daily": 7, "weekly": 4, "monthly": 12}
# Sentinel: `start()` with no argument means the configured `backup` fixture;
# an explicit `None` means backups are disabled (the harness must not turn it
# back into the fixture).
_USE_DEFAULT = object()


def _iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _parse(text: str) -> datetime:
    return datetime.fromisoformat(text)


class FakeClock:
    """The injected wall clock: one callable returning the test-set `now`."""

    def __init__(self, now: datetime = NOW) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        self.now = self.now + delta


class FakeSpawner:
    """Stands in for the cycle-subprocess spawn: counts, never spawns."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self) -> None:
        self.calls += 1


@dataclass
class Harness:
    """The pieces one test drives: `start` (registering schedulers for
    teardown), the injected clock, the fake spawner, the backup directory."""

    start: Callable[[BackupConfig | None], BackupScheduler | None]
    clock: FakeClock
    spawner: FakeSpawner
    backup_dir: Path


def _backup(backup_dir: Path, cadence: str = "daily") -> BackupConfig:
    return BackupConfig(backup_dir=backup_dir, cadence=cadence)


def _state(cadence: str, next_due: datetime) -> BackupState:
    """A minimal v1 state record: the scheduler reads cadence and next_due;
    every other field stays empty."""
    return BackupState(
        schema_version=SCHEMA_VERSION,
        cadence=cadence,
        next_due=_iso(next_due),
        last_good_backup=None,
        last_run=None,
        offsite=None,
        retention_counts=dict(RETENTION),
        verified_copies=[],
    )


def _seed_state(backup_dir: Path, cadence: str, next_due: datetime) -> None:
    write_state(backup_dir, _state(cadence, next_due))


@pytest.fixture()
def backup_dir(tmp_path: Path) -> Path:
    """An empty backup directory for this test's state files."""
    path = tmp_path / "backups"
    path.mkdir()
    return path


@pytest.fixture()
def harness(backup: BackupConfig, source_db: Path) -> Iterator[Harness]:
    """A started-scheduler factory over one fake clock and one fake spawner;
    every scheduler it starts is stopped on teardown."""
    clock = FakeClock()
    spawner = FakeSpawner()
    started: list[BackupScheduler] = []

    def start(backup_config: BackupConfig | None = _USE_DEFAULT) -> BackupScheduler | None:
        scheduler = start_scheduler(
            backup if backup_config is _USE_DEFAULT else backup_config,
            source_db,
            clock=clock,
            spawn_cycle=spawner,
        )
        if scheduler is not None:
            started.append(scheduler)
        return scheduler

    yield Harness(
        start=start, clock=clock, spawner=spawner, backup_dir=backup.backup_dir
    )
    for scheduler in started:
        scheduler.stop()


@pytest.fixture()
def backup(backup_dir: Path) -> BackupConfig:
    """A configured daily backup for the fixture directory."""
    return _backup(backup_dir)


@pytest.fixture()
def source_db(tmp_path: Path) -> Path:
    """The kitchen database path; the fake spawner never reads it."""
    return tmp_path / "kitchen.db"


# --- persisted scheduling, not process start -----------------------------------


def test_next_due_comes_from_persisted_state_not_process_start(
    harness: Harness,
):
    """Design: the scheduler computes due time from the persisted `state.json`,
    never from process start — a seeded future `next_due` survives startup
    untouched, and nothing spawns until that persisted time is reached."""
    seeded = NOW + timedelta(hours=6)
    _seed_state(harness.backup_dir, "hourly", seeded)
    scheduler = harness.start()

    # Startup keeps the persisted due: it does not re-anchor to process start.
    state = load_state(harness.backup_dir)
    assert state is not None
    assert state.next_due == _iso(seeded)
    assert harness.spawner.calls == 0

    # Past the due a process-start anchor would have produced (NOW + 1h for
    # hourly), nothing is due: the persisted state owns the schedule.
    harness.clock.advance(timedelta(minutes=90))
    assert scheduler.spawn_if_due() is False
    assert harness.spawner.calls == 0

    # Once the persisted due is reached, the cycle spawns exactly once.
    harness.clock.advance(timedelta(hours=6) - timedelta(minutes=90))
    assert scheduler.spawn_if_due() is True
    assert harness.spawner.calls == 1


# --- downtime is recorded as missed runs ---------------------------------------


def test_startup_records_one_missed_run_per_elapsed_cadence_boundary(
    harness: Harness,
):
    """Spec: each occurrence missed while the app was down is recorded with
    reason `app-not-running`, and the next due lands in the future — one run
    per elapsed hourly boundary, not one run for the whole gap."""
    seed = NOW - timedelta(hours=2, minutes=30)
    _seed_state(harness.backup_dir, "hourly", seed)
    harness.start()

    runs = load_runs(harness.backup_dir)
    assert [
        (run.planned_at, run.outcome, run.reason) for run in runs
    ] == [
        (_iso(seed), "missed", "app-not-running"),
        (_iso(seed + timedelta(hours=1)), "missed", "app-not-running"),
        (_iso(seed + timedelta(hours=2)), "missed", "app-not-running"),
    ]

    state = load_state(harness.backup_dir)
    assert state is not None
    # The next due is the first boundary in the future, not NOW + 1h: the
    # schedule keeps its boundary alignment.
    assert _parse(state.next_due) == seed + timedelta(hours=3)
    assert _parse(state.next_due) > NOW
    # Nothing is due yet: the scheduler waits for the next boundary.
    assert harness.spawner.calls == 0


def test_missed_boundaries_are_counted_per_day_for_daily_cadence(
    harness: Harness,
):
    """The same per-boundary counting on a daily cadence: a gap of two daily
    boundaries yields exactly two missed runs and a future next due."""
    seed = NOW - timedelta(days=2) + timedelta(minutes=30)  # 2026-11-15T03:30Z
    _seed_state(harness.backup_dir, "daily", seed)
    harness.start()

    runs = load_runs(harness.backup_dir)
    assert [run.planned_at for run in runs] == [
        _iso(seed),
        _iso(seed + timedelta(days=1)),
    ]
    assert all(
        run.outcome == "missed" and run.reason == "app-not-running"
        for run in runs
    )

    state = load_state(harness.backup_dir)
    assert state is not None
    assert _parse(state.next_due) == seed + timedelta(days=2)  # 2026-11-17T03:30Z
    assert _parse(state.next_due) > NOW


# --- a fresh deployment backs up promptly ---------------------------------------


def test_missing_state_initializes_with_an_immediate_next_due(harness: Harness):
    """Design: when no state exists yet, startup initializes state with the
    configured cadence and an immediate `next_due` so a fresh deployment takes
    its first backup promptly."""
    assert load_state(harness.backup_dir) is None
    harness.start()

    state = load_state(harness.backup_dir)
    assert state is not None
    assert state.cadence == "daily"
    assert _parse(state.next_due) == NOW
    assert harness.spawner.calls == 1


# --- a deliberate cadence change wakes the scheduler ----------------------------


def test_cadence_change_wakes_the_scheduler_and_recomputes_next_due(
    harness: Harness,
):
    """Spec: a deliberate cadence change recomputes the next due; the API
    persists the new cadence and recomputed due, then wakes the scheduler,
    which services the new schedule (design: wakes on a scheduler event)."""
    _seed_state(harness.backup_dir, "daily", NOW + timedelta(days=1))
    scheduler = harness.start()
    assert harness.spawner.calls == 0

    # Two hours in, the daily schedule is still not due.
    harness.clock.advance(timedelta(hours=2))
    assert scheduler.spawn_if_due() is False

    # The API's cadence change: hourly persisted with its recomputed due,
    # then the wake that interrupts the scheduler's wait.
    _seed_state(harness.backup_dir, "hourly", NOW + timedelta(hours=1))
    scheduler.wake()

    assert scheduler.spawn_if_due() is True
    assert harness.spawner.calls == 1


# --- backups disabled: no scheduler exists --------------------------------------


def test_no_scheduler_is_created_when_backups_are_disabled(harness: Harness):
    """An unset backup directory leaves backups off: no scheduler is built,
    started, or left writing state (spec: no scheduler runs when backups are
    not configured)."""
    assert harness.start(None) is None
    assert not (harness.backup_dir / "state.json").exists()
