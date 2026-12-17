"""Status derivation shared by the API, dashboard, and `backup-status` CLI.

One service reads the state files beside the copies — never `kitchen.db` —
and derives `healthy` / `behind` / `failed` / `missed` / `no-backup-yet` /
`not-configured` / `unreadable-state`, so page and JSON cannot disagree
(design §"Status derivation and surfaces").

Precedence, pinned by tests/unit/test_backup_status.py:

1. No backup directory configured => `not-configured` (no state read at all).
2. State missing, corrupt, or of unknown schema => `unreadable-state`, never
   a guessed healthy (the API layer turns this into HTTP 503).
3. The last run's outcome outranks every later rule: `failed` / `missed`
   carry the recorded reason as the flag, and a still-usable last good copy
   stays visible.
4. No usable verified copy — no record, or a recorded last-good whose file
   is missing, size-mismatched, or hash-mismatched (never a stale path) —
   => `no-backup-yet`.
5. Age beyond the persisted cadence (strictly greater; the `cadence` in
   `state.json` is authoritative, not the environment), or a recorded
   offsite that is not `current` (flag `offsite-<status>`) => `behind`.
6. Otherwise `healthy`: local current, plus offsite current when recorded;
   `fully_protected` requires a current offsite copy.
"""

from dataclasses import dataclass
from datetime import UTC, datetime

from app.backup.config import BackupConfig
from app.backup.state import StateError, check_last_good, load_state

CADENCE_WINDOW_HOURS: dict[str, float] = {"daily": 24.0, "hourly": 1.0}
DEFAULT_WINDOW_HOURS = 24.0


@dataclass(frozen=True)
class GoodBackupSummary:
    """The last good backup as the status surfaces show it."""

    created_at: str
    age_hours: float
    size_bytes: int
    verified: bool


@dataclass(frozen=True)
class StatusFlag:
    """Why a non-healthy state is flagged: the recorded reason and when it began."""

    reason: str | None
    since: str | None


@dataclass(frozen=True)
class OffsiteProtection:
    """The recorded offsite status as the status surfaces show it."""

    status: str
    last_sync_at: str


@dataclass(frozen=True)
class Protection:
    """Local-versus-offsite protection; never claims full protection without
    a current offsite copy."""

    local_current: bool
    fully_protected: bool
    offsite: OffsiteProtection | None


@dataclass(frozen=True)
class BackupStatus:
    """The single derived status object every surface renders from."""

    state: str
    cadence: str | None
    next_due: str | None
    last_good_backup: GoodBackupSummary | None
    flag: StatusFlag | None
    protection: Protection | None
    reason: str | None = None


def derive_status(config: BackupConfig | None, now: datetime) -> BackupStatus:
    """Derive the backup status of one kitchen at `now`.

    `None` config means backups are disabled: `not-configured` without
    reading anything. Otherwise the state files beside the copies decide;
    `kitchen.db` is never opened."""
    if config is None:
        return _empty_status("not-configured")
    try:
        state = load_state(config.backup_dir)
    except StateError as exc:
        return _empty_status("unreadable-state", reason=str(exc))
    if state is None:
        # Configured but never initialized: an anomaly to surface, not a
        # healthy guess (the scheduler initializes state on first start).
        return _empty_status("unreadable-state", reason="no state.json in the configured backup directory")

    good = state.last_good_backup
    check = check_last_good(config.backup_dir, state)
    age_hours = _age_hours(now, good.created_at) if check.usable and good is not None else None
    window = CADENCE_WINDOW_HOURS.get(state.cadence, DEFAULT_WINDOW_HOURS)
    local_current = age_hours is not None and age_hours <= window
    offsite_record = state.offsite
    offsite_current = offsite_record is not None and offsite_record.status == "current"
    summary = (
        GoodBackupSummary(
            created_at=good.created_at,
            age_hours=age_hours,
            size_bytes=good.size_bytes,
            verified=check.usable,
        )
        if check.usable and good is not None
        else None
    )
    protection = Protection(
        local_current=local_current,
        fully_protected=local_current and offsite_current,
        offsite=(
            OffsiteProtection(status=offsite_record.status, last_sync_at=offsite_record.last_sync_at)
            if offsite_record is not None
            else None
        ),
    )
    base = {"cadence": state.cadence, "next_due": state.next_due, "protection": protection}

    last_run = state.last_run
    if last_run is not None and last_run.outcome in ("failed", "missed"):
        # The last run's outcome outranks every later rule; the good copy,
        # if usable, stays visible with the failure flagged.
        return BackupStatus(
            state=last_run.outcome,
            last_good_backup=summary,
            flag=StatusFlag(reason=last_run.reason, since=last_run.planned_at),
            **base,
        )
    if summary is None:
        return BackupStatus(state="no-backup-yet", last_good_backup=None, flag=None, **base)
    if offsite_record is not None and not offsite_current:
        return BackupStatus(
            state="behind",
            last_good_backup=summary,
            flag=StatusFlag(reason=f"offsite-{offsite_record.status}", since=offsite_record.last_sync_at),
            **base,
        )
    if age_hours is not None and age_hours > window:
        return BackupStatus(state="behind", last_good_backup=summary, flag=None, **base)
    return BackupStatus(state="healthy", last_good_backup=summary, flag=None, **base)


def _empty_status(state: str, reason: str | None = None) -> BackupStatus:
    """A status with nothing recorded: `not-configured` and `unreadable-state`."""
    return BackupStatus(
        state=state,
        cadence=None,
        next_due=None,
        last_good_backup=None,
        flag=None,
        protection=None,
        reason=reason,
    )


def _age_hours(now: datetime, created_at: str) -> float:
    created = datetime.fromisoformat(created_at)  # py313 parses the trailing "Z"
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    return (now - created).total_seconds() / 3600.0