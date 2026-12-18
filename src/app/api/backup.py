"""Backup HTTP surface: `GET /api/backup/status`, `GET /api/backup/runs`, `PUT /api/backup/config`.

Implements contracts/backup-api.md. Reads only `state.json` / `runs.jsonl` — no
endpoint ever opens `kitchen.db` (INV-B5). `state` is derived from outcome plus
age versus cadence, never stored; a missing or unknown-schema state file yields
HTTP 503 with `state: "unreadable-state"`, never a guessed "healthy".

The routes are thin adapters over the shared services (design §"Status
derivation and surfaces"): the status reader reuses `app.backup.status.
derive_status` as-is — no session, no database — and the cadence change
persists through `app.backup.state.write_state` and wakes the scheduler's wait
so the new schedule takes effect without waiting out the old due. A disabled
kitchen (`AppConfig.backup is None`) answers `not-configured` and an empty run
log and refuses the cadence change naming `CREPOS_BACKUP_DIR`. There is no
`run-now` endpoint: the CLI is the run-now path.
"""

import dataclasses
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.auth import current_user
from app.backup.config import CADENCES, BackupConfig
from app.backup.cycle import _cadence_step, _iso
from app.backup.state import StateError, load_runs, load_state, write_state
from app.backup.status import BackupStatus, derive_status
from app.errors import VALIDATION_ERROR, DomainError


def create_backup_router(backup: BackupConfig | None) -> APIRouter:
    """`/api/backup`: the derived status, the run log, and the cadence change.

    `backup` is the validated `AppConfig.backup` the app was built with;
    `None` is the disabled kitchen. Reads require a signed-in session
    (standard 401 envelope when anonymous); `PUT` additionally sits behind
    the app-wide Origin guard, so the route never re-checks the Origin.
    """
    router = APIRouter(prefix="/api/backup")

    @router.get("/status")
    def read_status(_: Annotated[object, Depends(current_user)]):
        """The derived backup status (FR-004/FR-005) in the documented shape.

        `not-configured` is a 200 state for a disabled kitchen and
        `no-backup-yet` a 200 state for a fresh configured install; an
        unreadable enabled state is 503 `unreadable-state`, never a guessed
        healthy.
        """
        status = derive_status(backup, datetime.now(UTC))
        if status.state == "unreadable-state":
            return _unreadable(status.reason or "the backup state files cannot be read")
        return _status_body(status)

    @router.get("/runs")
    def read_runs(
        _: Annotated[object, Depends(current_user)],
        limit: Annotated[int, Query(ge=1, description="Newest N run records to return (default 20)")] = 20,
    ):
        """Recent `ScheduledRun` records from `runs.jsonl`, newest first."""
        if backup is None:
            return {"runs": []}  # a disabled kitchen has no run log to read
        try:
            runs = load_runs(backup.backup_dir)
        except StateError as exc:
            return _unreadable(str(exc))
        return {"runs": [asdict(run) for run in list(reversed(runs))[:limit]]}

    class CadenceChange(BaseModel):
        """The body of `PUT /api/backup/config`: the only mutable setting (FR-008)."""

        cadence: str

    @router.put("/config")
    def update_cadence(
        body: CadenceChange,
        request: Request,
        _: Annotated[object, Depends(current_user)],
    ):
        """Validate and persist a deliberate cadence change, recompute `next_due`
        against it, and wake the scheduler so the new schedule takes effect.

        Invalid cadence is refused naming the accepted values and never
        touches the stored state; the Origin guard has already refused a
        missing or mismatched Origin by the time this route is reached.
        """
        cadence = body.cadence.strip()
        if cadence not in CADENCES:
            raise DomainError(
                VALIDATION_ERROR,
                f"cadence {body.cadence!r} is not a backup cadence: it must be one of "
                f"{', '.join(CADENCES)} — the only mutable backup setting",
                [f"cadence: accepted values are {', '.join(CADENCES)}"],
            )
        if backup is None:
            raise DomainError(
                VALIDATION_ERROR,
                "backups are not configured: set CREPOS_BACKUP_DIR and restart the app to "
                "enable automatic backups before changing their cadence",
                ["CREPOS_BACKUP_DIR: unset — no backup directory is configured"],
            )
        try:
            state = load_state(backup.backup_dir)
        except StateError as exc:
            return _unreadable(str(exc))
        if state is None:
            return _unreadable("no state.json in the configured backup directory")
        next_due = _iso(datetime.now(UTC) + _cadence_step(cadence))
        write_state(backup.backup_dir, dataclasses.replace(state, cadence=cadence, next_due=next_due))
        # The wake interrupts the scheduler's wait; its loop re-reads the state
        # just written and waits against the new cadence (design §"One cycle
        # entry, a lock, and persisted scheduling").
        scheduler = request.app.state.backup_scheduler
        if scheduler is not None:
            scheduler.wake()
        return {"cadence": cadence, "next_due": next_due}

    return router


def _status_body(status: BackupStatus) -> dict[str, object]:
    """The documented status shape, exactly: the derived object's own fields,
    with an absent flag as the `{reason, since}` pair of nulls the contract
    shows (never a missing key)."""
    flag = status.flag
    protection = status.protection
    return {
        "last_good_backup": None if status.last_good_backup is None else asdict(status.last_good_backup),
        "next_due": status.next_due,
        "cadence": status.cadence,
        "state": status.state,
        "flag": {"reason": flag.reason, "since": flag.since} if flag is not None else {"reason": None, "since": None},
        "protection": None
        if protection is None
        else {
            "local_current": protection.local_current,
            "fully_protected": protection.fully_protected,
            "offsite": None if protection.offsite is None else asdict(protection.offsite),
        },
    }


def _unreadable(reason: str) -> JSONResponse:
    """The frozen unreadable-state body — the status shape is not a guess:
    HTTP 503 with `{"state", "reason"}` and nothing else."""
    return JSONResponse(status_code=503, content={"state": "unreadable-state", "reason": reason})