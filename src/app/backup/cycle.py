"""Cycle entry point, run as a short-lived subprocess: `python -m app.backup.cycle` (research R4).

One `run_cycle()` path serves the scheduler subprocess, the CLI `backup-now`
command, and this module entry (design §"One cycle entry, a lock, and
persisted scheduling"; contracts/backup-state.md §1). Under an exclusive
`flock` on `<backup_dir>/.lock` a concurrent invocation is refused as `busy`
and records nothing; the cycle itself runs in the contract order:

    lock
      -> snapshot to .partial            (snapshot.py, dedicated read connection)
      -> verify integrity + stable source counts + row counts + sha256
      -> rename to the verified file, update manifest, prune old verified copies
      -> append the ScheduledRun to runs.jsonl
      -> write state with the new local result      (phase 1)
      -> if destination: rsync the kept set, classify offsite
      -> write final state with the offsite status  (phase 2)
    unlock

The two state writes make the offsite mirror carry the current manifest and
run history while the final live state records whether the sync succeeded; a
failed cycle leaves the previous good copy untouched, records a failed run
with its reason, and deletes the partial copy in the same cycle. Every stage
logs the run id, the stage, and the outcome/reason, so one subprocess's
history is readable from its log alone.
"""

import dataclasses
import fcntl
import logging
import os
import sqlite3
import sys
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.backup.config import BackupConfig
from app.backup.offsite import CURRENT as OFFSITE_CURRENT
from app.backup.offsite import sync_offsite
from app.backup.retention import prune
from app.backup.snapshot import source_counts_stable, take_snapshot
from app.backup.state import (
    SCHEMA_VERSION,
    BackupState,
    GoodBackup,
    OffsiteRecord,
    RunRecord,
    StateError,
    VerifiedCopy,
    append_run,
    load_state,
    write_state,
)
from app.backup.verify import VERIFICATION_FAILED, verify_snapshot

logger = logging.getLogger("crepos.backup.cycle")

LOCK_FILENAME = ".lock"
OUTCOME_GOOD = "good"
OUTCOME_FAILED = "failed"
OUTCOME_BUSY = "busy"
REASON_ALREADY_RUNNING = "already-running"
REASON_SNAPSHOT_ERROR = "snapshot-error"
REASON_STATE_UNREADABLE = "state-unreadable"
DEFAULT_OFFSITE_TIMEOUT_SECONDS = 60.0
# The frozen retention rule (retention.py owns the selection); the cycle only
# writes the counts into state.json for records created before this state
# existed. A prior state's counts are authoritative once they exist.
_RETENTION_COUNTS = {"daily": 7, "weekly": 4, "monthly": 12}
_CADENCE_STEPS = {"daily": timedelta(days=1), "hourly": timedelta(hours=1)}
EXIT_GOOD = 0
EXIT_FAILED = 1
EXIT_BUSY = 2


@dataclass(frozen=True)
class CycleResult:
    """What one cycle invocation ended as: `good` (a verified copy is
    recorded), `failed` (a failed run is recorded, the reason why), or `busy`
    (another invocation holds the lock; nothing was recorded)."""

    outcome: str
    reason: str | None


@dataclass(frozen=True)
class _CycleRun:
    """The per-invocation context every stage of one cycle shares."""

    config: BackupConfig
    source_db: Path
    now: datetime
    run_id: str
    started: float
    offsite_timeout_seconds: float


def run_cycle(
    config: BackupConfig,
    source_db: Path,
    *,
    now: datetime | None = None,
    offsite_timeout_seconds: float = DEFAULT_OFFSITE_TIMEOUT_SECONDS,
) -> CycleResult:
    """Run one backup cycle: the single path the scheduler subprocess and the
    CLI `backup-now` both use (design §"One cycle entry").

    `now` anchors every recorded time (created, planned, due, sync); it
    defaults to the real clock. The exclusive `<backup_dir>/.lock` flock makes
    a concurrent invocation refuse as `busy` without writing a run record.
    """
    moment = now if now is not None else datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    ctx = _CycleRun(
        config=config,
        source_db=source_db,
        now=moment,
        run_id=uuid.uuid4().hex,
        started=time.monotonic(),
        offsite_timeout_seconds=offsite_timeout_seconds,
    )
    lock_fd = _try_lock(config.backup_dir)
    if lock_fd is None:
        _log(ctx, "lock", OUTCOME_BUSY, REASON_ALREADY_RUNNING)
        return CycleResult(OUTCOME_BUSY, REASON_ALREADY_RUNNING)
    try:
        return _run_locked(ctx)
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)


def _run_locked(ctx: _CycleRun) -> CycleResult:
    """The cycle body, under the exclusive lock (contract §1 order)."""
    backup_dir = ctx.config.backup_dir
    _sweep_orphan_partials(backup_dir, ctx)
    prior: BackupState | None
    try:
        prior = load_state(backup_dir)
    except StateError:
        # The record cannot be read or replaced, so the cycle refuses to write
        # state — but the occurrence still ends as a recorded failed run in
        # the append-only log.
        _log(ctx, "state", OUTCOME_FAILED, REASON_STATE_UNREADABLE)
        _append_failed_run(ctx, REASON_STATE_UNREADABLE)
        return CycleResult(OUTCOME_FAILED, REASON_STATE_UNREADABLE)

    try:
        snapshot = take_snapshot(ctx.source_db, backup_dir)
    except (sqlite3.Error, OSError):
        # A missing/unreadable source, an unwritable directory, or a copy that
        # fails mid-stream: the partial never persists (snapshot.py cleans it
        # up), and the occurrence ends as a recorded failed run.
        _log(ctx, "snapshot", OUTCOME_FAILED, REASON_SNAPSHOT_ERROR, exc_info=True)
        return _record_failure(ctx, REASON_SNAPSHOT_ERROR, prior)
    _log(ctx, "snapshot", OUTCOME_GOOD)

    if not source_counts_stable(ctx.source_db, snapshot):
        # A committed write between the before/after reads makes the copy an
        # inconsistent snapshot: refused with the verification reason, and the
        # partial is already deleted (snapshot.py).
        _log(ctx, "verify", OUTCOME_FAILED, VERIFICATION_FAILED)
        return _record_failure(ctx, VERIFICATION_FAILED, prior)
    # Verify the partial itself: the rename to the final name is this
    # cycle's, and happens only after verification passes (verify.py).
    verdict = verify_snapshot(snapshot.partial_path, snapshot.source_row_counts)
    if not verdict.verified:
        _log(ctx, "verify", OUTCOME_FAILED, verdict.reason)
        return _record_failure(ctx, verdict.reason or VERIFICATION_FAILED, prior)
    _log(ctx, "verify", OUTCOME_GOOD)
    assert verdict.sha256 is not None  # only a verified copy keeps its hash (verify.py)

    # Only a verified copy is renamed to its final name and enters the
    # manifest (design §"Snapshot and verification").
    final_path = snapshot.final_path
    snapshot.partial_path.rename(final_path)
    # A copy is a single file (contracts §1): a WAL-mode source leaves the
    # copy in WAL mode and the verification read opens created `-wal`/`-shm`
    # siblings named after the partial. Every connection is closed and the
    # exclusive lock is held, so the copy is quiescent and the orphans go.
    for suffix in ("-wal", "-shm"):
        (backup_dir / f"{snapshot.partial_path.name}{suffix}").unlink(missing_ok=True)
    entry = VerifiedCopy(
        path=final_path.name,
        created_at=_iso(ctx.now),
        size_bytes=final_path.stat().st_size,
        sha256=verdict.sha256,
        source_row_counts=snapshot.source_row_counts,
    )

    # Pruning runs before the sync: the mirror carries only the kept set, so
    # a file selected for deletion never reaches the offsite side. Only
    # manifest entries are ever named (retention.py), and the new copy — the
    # newest verified local copy, which INV-B3 never selects — joins the
    # manifest after the prior entries have been judged.
    prior_copies = list(prior.verified_copies) if prior is not None else []
    to_delete = prune(prior_copies, ctx.now, prior.offsite if prior is not None else None)
    deleted_paths = {copy.path for copy in to_delete}
    kept = sorted(
        (copy for copy in [*prior_copies, entry] if copy.path not in deleted_paths),
        key=lambda copy: copy.created_at,
        reverse=True,
    )
    for copy in to_delete:
        _resolve_copy(backup_dir, copy.path).unlink(missing_ok=True)
    _log(ctx, "prune", OUTCOME_GOOD)

    good = GoodBackup(
        path=entry.path,
        created_at=entry.created_at,
        sha256=entry.sha256,
        size_bytes=entry.size_bytes,
    )
    run = RunRecord(
        run_id=ctx.run_id,
        planned_at=_iso(ctx.now),
        outcome=OUTCOME_GOOD,
        reason=None,
        duration_ms=_duration_ms(ctx),
        offsite_status=None,
        copy_path=entry.path,
    )
    append_run(backup_dir, run)
    _log(ctx, "record", OUTCOME_GOOD)

    cadence = prior.cadence if prior is not None else ctx.config.cadence
    retention = prior.retention_counts if prior is not None else dict(_RETENTION_COUNTS)
    state = BackupState(
        schema_version=SCHEMA_VERSION,
        cadence=cadence,
        next_due=_iso(ctx.now + _cadence_step(cadence)),
        last_good_backup=good,
        last_run=run,
        # No destination configured: never an offsite record, so no surface
        # can claim full protection (spec "No destination means not fully
        # protected"). A configured destination carries the prior record into
        # the mirror until this cycle's sync result replaces it.
        offsite=(
            prior.offsite
            if prior is not None and ctx.config.offsite_destination
            else None
        ),
        retention_counts=retention,
        verified_copies=kept,
    )
    write_state(backup_dir, state)
    _log(ctx, "state", OUTCOME_GOOD)

    if ctx.config.offsite_destination is None:
        return CycleResult(OUTCOME_GOOD, None)

    result = sync_offsite(
        ctx.config.backup_dir,
        ctx.config.offsite_destination,
        timeout_seconds=ctx.offsite_timeout_seconds,
    )
    _log(ctx, "offsite", result.status, result.reason)
    if result.status == OFFSITE_CURRENT:
        mirrored = [copy.sha256 for copy in kept]
        last_sync_at = _iso(ctx.now)
    else:
        # A failed sync never demotes the local run; the record keeps the
        # last confirmed mirror evidence and reports this attempt's status.
        mirrored, confirmed_at = _last_confirmed_mirror(prior)
        last_sync_at = confirmed_at if confirmed_at is not None else _iso(ctx.now)
    offsite_record = OffsiteRecord(
        status=result.status,
        last_sync_at=last_sync_at,
        destination=ctx.config.offsite_destination,
        mirrored_sha256=mirrored,
    )
    final_state = dataclasses.replace(
        state,
        last_run=dataclasses.replace(run, offsite_status=result.status),
        offsite=offsite_record,
    )
    write_state(backup_dir, final_state)
    _log(ctx, "state", OUTCOME_GOOD)
    return CycleResult(OUTCOME_GOOD, None)


def main() -> int:
    """The `python -m app.backup.cycle` subprocess entry: one cycle, one
    verdict, nothing else. The scheduler spawns this so a crash in
    snapshot/verify code never takes down request handlers (design)."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    try:
        config = BackupConfig.from_env(os.environ)
    except ValueError as exc:
        print(f"backup cycle cannot start: {exc}", file=sys.stderr)
        return EXIT_FAILED
    if config is None:
        print(
            "backup cycle cannot start: CREPOS_BACKUP_DIR is unset, so backups are "
            "disabled — set it to an existing writable directory to take automatic copies",
            file=sys.stderr,
        )
        return EXIT_FAILED
    # `CREPOS_DB` is the single kitchen database (main.py's default), the same
    # source every backup cycle copies from.
    source_db = Path(os.environ.get("CREPOS_DB", "").strip() or "kitchen.db")
    result = run_cycle(config, source_db, offsite_timeout_seconds=DEFAULT_OFFSITE_TIMEOUT_SECONDS)
    detail = f" ({result.reason})" if result.reason else ""
    print(f"backup cycle {result.outcome}{detail}")
    return {OUTCOME_GOOD: EXIT_GOOD, OUTCOME_FAILED: EXIT_FAILED, OUTCOME_BUSY: EXIT_BUSY}[
        result.outcome
    ]


def _try_lock(backup_dir: Path) -> int | None:
    """Take the exclusive `<backup_dir>/.lock` flock without blocking.

    `None` means another invocation owns the cycle: it is refused with the
    busy result and records no run (design §"One cycle entry")."""
    fd = os.open(backup_dir / LOCK_FILENAME, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def _sweep_orphan_partials(backup_dir: Path, ctx: _CycleRun) -> None:
    """Under the exclusive lock, any `kitchen-*.partial*` — a partial copy or
    the `-wal`/`-shm` siblings of one — is an orphan of a cycle that died
    before verification: a copy that never finished never persists
    (contracts §1), so the cycle reclaims it."""
    orphans = sorted(
        path for path in backup_dir.glob("kitchen-*.partial*") if path.is_file()
    )
    for orphan in orphans:
        orphan.unlink(missing_ok=True)
    if orphans:
        _log(ctx, "cleanup", OUTCOME_GOOD, f"orphan-partials-removed={len(orphans)}")


def _record_failure(ctx: _CycleRun, reason: str, prior: BackupState | None) -> CycleResult:
    """Record a failed run and write the state that keeps the prior record:
    the manifest and `last_good_backup` are untouched, the failed run is the
    new `last_run`, and the schedule advances by one cadence step."""
    run = _append_failed_run(ctx, reason)
    cadence = prior.cadence if prior is not None else ctx.config.cadence
    write_state(
        ctx.config.backup_dir,
        BackupState(
            schema_version=SCHEMA_VERSION,
            cadence=cadence,
            next_due=_iso(ctx.now + _cadence_step(cadence)),
            last_good_backup=prior.last_good_backup if prior is not None else None,
            last_run=run,
            offsite=(
                prior.offsite
                if prior is not None and ctx.config.offsite_destination
                else None
            ),
            retention_counts=(
                prior.retention_counts if prior is not None else dict(_RETENTION_COUNTS)
            ),
            verified_copies=list(prior.verified_copies) if prior is not None else [],
        ),
    )
    return CycleResult(OUTCOME_FAILED, reason)


def _append_failed_run(ctx: _CycleRun, reason: str) -> RunRecord:
    """One failed `ScheduledRun` line in the append-only log; a failed cycle
    never persists a copy and never carries one in the record."""
    run = RunRecord(
        run_id=ctx.run_id,
        planned_at=_iso(ctx.now),
        outcome=OUTCOME_FAILED,
        reason=reason,
        duration_ms=_duration_ms(ctx),
        offsite_status=None,
        copy_path=None,
    )
    append_run(ctx.config.backup_dir, run)
    return run


def _last_confirmed_mirror(prior: BackupState | None) -> tuple[list[str], str | None]:
    """The mirrored hashes and time of the last confirmed offsite sync, if
    the prior record carries one (the best knowledge a failed sync has)."""
    if prior is not None and prior.offsite is not None:
        return list(prior.offsite.mirrored_sha256), prior.offsite.last_sync_at
    return [], None


def _resolve_copy(backup_dir: Path, recorded_path: str) -> Path:
    """A manifest path resolves against `backup_dir` unless absolute — the
    same rule `check_last_good` applies."""
    path = Path(recorded_path)
    return path if path.is_absolute() else backup_dir / path


def _cadence_step(cadence: str) -> timedelta:
    """The interval one run advances the schedule by (an unknown cadence
    keeps the daily step, as `status.py` keeps its daily window)."""
    return _CADENCE_STEPS.get(cadence, timedelta(days=1))


def _duration_ms(ctx: _CycleRun) -> int:
    return int((time.monotonic() - ctx.started) * 1000)


def _iso(moment: datetime) -> str:
    """One UTC instant as the state contract's `...Z` timestamp."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _log(
    ctx: _CycleRun, stage: str, outcome: str, reason: str | None = None, *, exc_info: bool = False
) -> None:
    """Structured run id / stage / outcome / reason for every cycle step;
    a failed outcome logs at WARNING so a failure is never buried."""
    logger.log(
        logging.WARNING if outcome == OUTCOME_FAILED else logging.INFO,
        "backup cycle run_id=%s stage=%s outcome=%s reason=%s",
        ctx.run_id,
        stage,
        outcome,
        reason,
        exc_info=exc_info,
        extra={"run_id": ctx.run_id, "stage": stage, "outcome": outcome, "reason": reason},
    )


if __name__ == "__main__":
    raise SystemExit(main())