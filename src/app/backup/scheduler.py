"""In-process scheduler thread (plan Option B; FR-001, research R3).

Computes the due time from `next_due` persisted in `state.json` — never from
process start — spawns the cycle subprocess, and records one `missed` run
(`reason: "app-not-running"`) for each cadence boundary crossed while the app
was down. It never holds a lock on `kitchen.db`.

`start_scheduler(backup, source_db, *, clock, spawn_cycle)` is the one
construction path the app lifespan and the unit tests share:

- `backup is None` returns `None` without building or starting anything — the
  shipped truth of a kitchen with backups disabled.
- A synchronous startup phase runs before the thread starts: with no state it
  initializes `state.json` with the configured cadence and an immediate
  `next_due` (a fresh deployment takes its first backup promptly); with a
  past-due `next_due` it records one `missed` run per elapsed cadence
  boundary, makes the newest of them the state's `last_run` so the status
  surfaces flag the downtime until the next good run, and re-anchors
  `next_due` to the first boundary in the future; an
  unreadable state file makes the scheduler refuse to run — the status API
  surfaces `unreadable-state`, nothing is ever guessed at (design §"State is
  a versioned file beside the copies").
- `clock` and `spawn_cycle` default to the real UTC clock and the
  `python -m app.backup.cycle` subprocess production uses; tests inject both,
  so no real thread timing, subprocess, or wall clock enters the assertions.

The daemon thread then loops: wait until the persisted `next_due` — a
`wake()` from the cadence-change API interrupts the wait and the wait is
recomputed against the new state — spawn the cycle subprocess when the due
is reached (never twice for the same `next_due`), and stop cleanly on
`stop()`. The spawn is fire-and-forget (`Popen`), so a crash in snapshot/
verify code never takes down request handlers; the cycle's own
`<backup_dir>/.lock` flock closes the race with the CLI (design §"One cycle
entry, a lock, and persisted scheduling").
"""

from __future__ import annotations

import dataclasses
import logging
import os
import subprocess
import sys
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from app.backup.config import BackupConfig
from app.backup.cycle import _RETENTION_COUNTS, _cadence_step, _iso
from app.backup.state import (
    SCHEMA_VERSION,
    BackupState,
    RunRecord,
    StateError,
    append_run,
    load_state,
    write_state,
)

logger = logging.getLogger("crepos.backup.scheduler")

OUTCOME_MISSED = "missed"
REASON_APP_NOT_RUNNING = "app-not-running"
# A due state is never busy-looped: the thread holds this beat before (re)checking.
_POLL_SECONDS = 1.0
_JOIN_TIMEOUT_SECONDS = 5.0


def start_scheduler(
    backup: BackupConfig | None,
    source_db: Path,
    *,
    clock: Callable[[], datetime] | None = None,
    spawn_cycle: Callable[[], subprocess.Popen | None] | None = None,
) -> BackupScheduler | None:
    """Build and start the backup scheduler for one kitchen, or `None`.

    `None` when backups are disabled (`backup is None`): no scheduler is
    built, started, or left writing state. Otherwise the synchronous startup
    phase (immediate first due on missing state, missed-boundary recording on
    a past due) runs first, then the daemon thread. `clock` and `spawn_cycle`
    default to the real UTC clock and the `python -m app.backup.cycle`
    subprocess; tests inject both.
    """
    if backup is None:
        return None
    scheduler = BackupScheduler(
        backup,
        source_db,
        clock=clock if clock is not None else _utc_now,
        spawn_cycle=(
            spawn_cycle
            if spawn_cycle is not None
            else _subprocess_spawner(backup, source_db)
        ),
    )
    try:
        scheduler._startup()
    except StateError as exc:
        # Refuse to run rather than guess past a record this build cannot read;
        # the status API surfaces `unreadable-state` until the operator fixes it.
        logger.error("backup scheduler refusing to run: %s", exc)
        return None
    scheduler.start()
    return scheduler


class BackupScheduler:
    """The persisted-schedule scheduler: one daemon thread over one injected
    clock and one injected cycle spawn (design §"One cycle entry")."""

    def __init__(
        self,
        backup: BackupConfig,
        source_db: Path,
        *,
        clock: Callable[[], datetime],
        spawn_cycle: Callable[[], subprocess.Popen | None],
    ) -> None:
        self._backup = backup
        self._source_db = source_db
        self._clock = clock
        self._spawn_cycle = spawn_cycle
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_spawned_due: str | None = None
        self._active: subprocess.Popen | None = None

    # --- lifecycle -------------------------------------------------------------

    def start(self) -> None:
        """Start the daemon thread; call only after the startup phase."""
        self._thread = threading.Thread(
            target=self._loop, name="backup-scheduler", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        """Shut down cleanly: interrupt the wait and join the thread."""
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=_JOIN_TIMEOUT_SECONDS)

    def wake(self) -> None:
        """Interrupt the scheduler's wait: the cadence-change API calls this
        after persisting the new cadence and its recomputed `next_due`."""
        self._wake.set()

    # --- the due calculation, driven directly by tests and the thread ---------

    def spawn_if_due(self) -> bool:
        """One due pass: re-read the persisted state and spawn only when the
        clock has reached `next_due`. Returns whether a cycle was spawned.

        The same `next_due` is never spawned twice: the cycle subprocess
        advances `next_due` when it records its run, so a frozen or slow state
        cannot pile up spawns (the subprocess flock is the production backstop).
        """
        state = load_state(self._backup.backup_dir)
        if state is None:
            return False
        if self._clock() < _parse_iso(state.next_due):
            return False
        self._reap()
        if self._active is not None:
            return False  # a cycle subprocess is still running
        if state.next_due == self._last_spawned_due:
            return False  # this due was already spawned
        self._last_spawned_due = state.next_due
        proc = self._spawn_cycle()
        if isinstance(proc, subprocess.Popen):
            self._active = proc
            logger.info(
                "backup cycle subprocess spawned (pid %d) for due %s",
                proc.pid,
                state.next_due,
            )
        return True

    # --- startup phase and thread ---------------------------------------------

    def _startup(self) -> None:
        """The synchronous startup phase (design §"One cycle entry").

        Missing state: initialize with the configured cadence and an immediate
        `next_due`, then spawn the first cycle promptly. Past-due state: record
        one `missed` run per elapsed cadence boundary with reason
        `app-not-running`, make the newest of them `last_run` so the derived
        status flags the downtime until a good run, and re-anchor `next_due` to
        the first boundary in the future. Future state: leave the persisted
        schedule untouched."""
        now = self._clock()
        state = load_state(self._backup.backup_dir)
        if state is None:
            write_state(
                self._backup.backup_dir,
                BackupState(
                    schema_version=SCHEMA_VERSION,
                    cadence=self._backup.cadence,
                    next_due=_iso(now),
                    last_good_backup=None,
                    last_run=None,
                    offsite=None,
                    retention_counts=dict(_RETENTION_COUNTS),
                    verified_copies=[],
                ),
            )
            logger.info(
                "no backup state: initialized cadence %r with an immediate next due",
                self._backup.cadence,
            )
            self.spawn_if_due()
            return
        due = _parse_iso(state.next_due)
        if now < due:
            return  # the persisted schedule is in the future: wait for it
        step = _cadence_step(state.cadence)
        boundary = due
        missed = 0
        last_missed: RunRecord | None = None
        while boundary < now:
            last_missed = RunRecord(
                run_id=uuid.uuid4().hex,
                planned_at=_iso(boundary),
                outcome=OUTCOME_MISSED,
                reason=REASON_APP_NOT_RUNNING,
                duration_ms=0,
                offsite_status=None,
                copy_path=None,
            )
            append_run(self._backup.backup_dir, last_missed)
            missed += 1
            boundary += step
        # The newest missed run also becomes the state's `last_run`, so the
        # shared derivation flags the downtime as `missed` with reason
        # `app-not-running` until the next good run replaces it (spec "Failed
        # and missed runs are visibly flagged"; frozen 002: the gap period is
        # visible as a missed-run flag, not silent). A zero-boundary gap (the
        # due equals the clock) keeps the prior `last_run`.
        updated = dataclasses.replace(state, next_due=_iso(boundary))
        if last_missed is not None:
            updated = dataclasses.replace(updated, last_run=last_missed)
        write_state(self._backup.backup_dir, updated)
        logger.info(
            "recorded %d missed run(s) (reason %s) while the app was down; "
            "next due re-anchored to %s",
            missed,
            REASON_APP_NOT_RUNNING,
            _iso(boundary),
        )

    def _loop(self) -> None:
        """Wait for the persisted due, spawn, and repeat until `stop()`.

        A wake recomputes the wait (a cadence change persists its own future
        `next_due`); only a natural timeout or an already-due state spawns —
        and a due state holds `_POLL_SECONDS` first so a direct
        `spawn_if_due` driver never races the thread for the same due."""
        try:
            while not self._stop.is_set():
                state = load_state(self._backup.backup_dir)
                self._reap()
                seconds = (
                    (_parse_iso(state.next_due) - self._clock()).total_seconds()
                    if state is not None
                    else _POLL_SECONDS
                )
                if seconds > 0:
                    woken = self._wake.wait(timeout=seconds)
                    self._wake.clear()
                    if woken:
                        continue  # recomputed against the changed state
                    self.spawn_if_due()  # the persisted due was reached
                    continue
                self._wake.wait(timeout=_POLL_SECONDS)
                self._wake.clear()
                if not self._stop.is_set():
                    self.spawn_if_due()
        except StateError as exc:
            logger.error("backup scheduler refusing to run: %s", exc)

    def _reap(self) -> None:
        """Retire a finished cycle subprocess so a spawn is never blocked by
        one that already ended."""
        if self._active is not None and self._active.poll() is not None:
            logger.info(
                "backup cycle subprocess finished (exit %s)", self._active.returncode
            )
            self._active = None


def _subprocess_spawner(
    backup: BackupConfig, source_db: Path
) -> Callable[[], subprocess.Popen | None]:
    """The production spawn: `python -m app.backup.cycle` inherits the
    validated `CREPOS_*` environment; `CREPOS_DB` is pinned to the source the
    app was configured with (the cycle's own default is `kitchen.db`)."""
    env = {**os.environ, "CREPOS_DB": str(source_db.resolve())}

    def spawn() -> subprocess.Popen | None:
        return subprocess.Popen([sys.executable, "-m", "app.backup.cycle"], env=env)

    return spawn


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _parse_iso(text: str) -> datetime:
    """One state timestamp as an aware UTC instant (the contract's `...Z`)."""
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment