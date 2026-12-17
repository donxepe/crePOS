"""Contract tests for the backup HTTP surface (database-backup task 5.1).

Pins `GET /api/backup/status`, `GET /api/backup/runs`, and
`PUT /api/backup/config` against the frozen 002 contract
(`specs/002-db-backup/contracts/backup-api.md`) and this change's delta
(spec "Backup status API is authenticated and state-derived" and "Backup
cadence changes are deliberate and validated"):

- the documented response shape — status keys and run-record keys exactly,
  and `protection.fully_protected` false whenever the offsite is not
  `current` (frozen conformance rule 1);
- `not-configured` for a disabled kitchen (a state, not an error),
  `no-backup-yet` for a configured install with no verified copy, and
  `healthy` / `behind` / `failed` / `missed` derived from the state files,
  never from `kitchen.db`;
- HTTP 503 `unreadable-state` for an unreadable enabled state — corrupt
  JSON, unknown schema version, or missing file — never a guessed healthy;
- anonymous reads refused with the standard 401 `UNAUTHORIZED` envelope;
- the Origin guard on `PUT /api/backup/config`;
- run-limit handling: newest-first runs, the frozen default limit of 20,
  and an explicit `limit`;
- a valid cadence change recomputing `next_due`, and an invalid cadence
  refused naming the accepted values without changing state.

Plus the unit pin the design requires (INV-B5, "The status handler reads
only state files, never `kitchen.db`"): the status reader takes no
SQLAlchemy session and reads state files only — pinned on the shared
`app.backup.status.derive_status` service that task 5.2 must reuse without
a session. That pin passes against the already-shipped status service
(task 2.4); it exists so the router cannot smuggle a session dependency
into the status path.

These tests are RED against the current code: `src/app/api/backup.py` is a
docstring-only stub and `create_app` does not mount it, so every endpoint
answers 404 (task 5.2 implements and mounts the router).
"""

import hashlib
import inspect
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from helpers import ORIGIN, make_client, seed_and_login
from sqlalchemy.orm import Session

from app.backup.config import BackupConfig
from app.backup.state import (
    SCHEMA_VERSION,
    BackupState,
    GoodBackup,
    OffsiteRecord,
    RunRecord,
    VerifiedCopy,
    append_run,
    load_state,
    write_state,
)
from app.backup.status import derive_status

ORIGIN_BAD = {"Origin": "http://evil.example"}
COPY_CONTENT = b"kitchen-snapshot"
RETENTION = {"daily": 7, "weekly": 4, "monthly": 12}
STATUS_KEYS = {"last_good_backup", "next_due", "cadence", "state", "flag", "protection"}
RUN_KEYS = {"run_id", "planned_at", "outcome", "reason", "duration_ms", "offsite_status", "copy_path"}


def _iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _parse(text: str) -> datetime:
    moment = datetime.fromisoformat(text)
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _error_envelope(response, code: str) -> dict:
    """Every refused request is `{"error": {"code", "message", "details"}}` at its status."""
    status = {"VALIDATION_ERROR": 400, "UNAUTHORIZED": 401}[code]
    assert response.status_code == status, f"expected {status} for {code}, got {response.status_code}: {response.text}"
    body = response.json()
    assert set(body) == {"error"}, f"refusal is not the envelope: {body}"
    error = body["error"]
    assert set(error) == {"code", "message", "details"}, f"error envelope keys: {error!r}"
    assert error["code"] == code, f"expected {code}: {error!r}"
    assert isinstance(error["message"], str) and error["message"]
    assert isinstance(error["details"], list)
    return error


# --- fixtures -----------------------------------------------------------------------------


@pytest.fixture()
def backup_dir(tmp_path: Path) -> Path:
    """An empty backup directory for this test's state files."""
    path = tmp_path / "backups"
    path.mkdir()
    return path


@pytest.fixture()
def client(db_path: Path, monkeypatch: pytest.MonkeyPatch, backup_dir: Path) -> Iterator[TestClient]:
    """An app with backups configured, over the throwaway database.

    `state.json` is pre-seeded with a future `next_due` before the app is
    built, so the lifespan scheduler (task 4.6) has no missed boundary to
    record and no due to spawn while the test reads and writes state
    (design §"persisted scheduling"; the same rule test_app_shell follows).
    """
    _seed(backup_dir)
    with make_client(db_path, monkeypatch, CREPOS_BACKUP_DIR=str(backup_dir)) as test_client:
        yield test_client


@pytest.fixture()
def plain_client(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """An app with no `CREPOS_BACKUP_DIR`: the disabled kitchen."""
    with make_client(db_path, monkeypatch) as test_client:
        yield test_client


@pytest.fixture()
def plain_session(plain_client: TestClient, db_path: Path) -> TestClient:
    """A signed-in client over the disabled kitchen."""
    return seed_and_login(db_path, plain_client)


# --- state seeding helpers ------------------------------------------------------------------


def _seed(
    backup_dir: Path,
    *,
    cadence: str = "daily",
    next_due: str | None = None,
    last_good: GoodBackup | None = None,
    verified: VerifiedCopy | None = None,
    last_run: RunRecord | None = None,
    offsite: OffsiteRecord | None = None,
) -> BackupState:
    """Write `state.json` for this test and return the record written."""
    state = BackupState(
        schema_version=SCHEMA_VERSION,
        cadence=cadence,
        next_due=next_due or _iso(datetime.now(UTC) + timedelta(days=1)),
        last_good_backup=last_good,
        last_run=last_run,
        offsite=offsite,
        retention_counts=dict(RETENTION),
        verified_copies=[verified] if verified is not None else [],
    )
    write_state(backup_dir, state)
    return state


def _good_copy(backup_dir: Path, *, age: timedelta = timedelta(hours=1)) -> tuple[GoodBackup, VerifiedCopy]:
    """A real copy file on disk plus the manifest entries recorded for it."""
    path = backup_dir / "kitchen-20261116T020000Z.db"
    path.write_bytes(COPY_CONTENT)
    created_at = _iso(datetime.now(UTC) - age)
    good = GoodBackup(
        path=str(path),
        created_at=created_at,
        sha256=hashlib.sha256(COPY_CONTENT).hexdigest(),
        size_bytes=len(COPY_CONTENT),
    )
    copy = VerifiedCopy(
        path=str(path),
        created_at=created_at,
        size_bytes=good.size_bytes,
        sha256=good.sha256,
        source_row_counts={"orders": 3},
    )
    return good, copy


def _run(outcome: str, *, reason: str | None = None, age: timedelta = timedelta(hours=1)) -> RunRecord:
    return RunRecord(
        run_id="run-1",
        planned_at=_iso(datetime.now(UTC) - age),
        outcome=outcome,
        reason=reason,
        duration_ms=141,
        offsite_status=None,
        copy_path=None,
    )


def _offsite(status: str) -> OffsiteRecord:
    return OffsiteRecord(
        status=status,
        last_sync_at=_iso(datetime.now(UTC) - timedelta(minutes=30)),
        destination="/srv/offsite/crepos",
        mirrored_sha256=[],
    )


def _append_runs(backup_dir: Path, count: int) -> None:
    """`count` run records, oldest first, so newest-first order is observable."""
    now = datetime.now(UTC)
    for number in range(count):
        outcome = "good" if number % 3 else "failed"
        append_run(
            backup_dir,
            RunRecord(
                run_id=f"run-{number:02d}",
                planned_at=_iso(now - timedelta(minutes=count - number)),
                outcome=outcome,
                reason=None if outcome == "good" else "verification-failed",
                duration_ms=120,
                offsite_status=None,
                copy_path=None,
            ),
        )


def _corrupt_json(backup_dir: Path) -> None:
    (backup_dir / "state.json").write_text("{ not json", encoding="utf-8")


def _unknown_schema(backup_dir: Path) -> None:
    (backup_dir / "state.json").write_text('{"schema_version": 99}', encoding="utf-8")


def _missing_state(backup_dir: Path) -> None:
    (backup_dir / "state.json").unlink()


# --- GET /api/backup/status: documented shape and derived states ------------------------------


def test_status_documents_the_healthy_shape(session: TestClient, backup_dir: Path):
    """Frozen conformance rule 1: the response keys exactly as documented,
    with the persisted cadence and next_due echoed and the good copy
    summarized."""
    good, copy = _good_copy(backup_dir)
    state = _seed(
        backup_dir,
        last_good=good,
        verified=copy,
        last_run=_run("good"),
        offsite=_offsite("current"),
    )

    response = session.get("/api/backup/status")
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == STATUS_KEYS, f"status keys must be exactly {sorted(STATUS_KEYS)}: {sorted(body)}"
    assert body["state"] == "healthy"
    assert body["cadence"] == "daily"
    assert body["next_due"] == state.next_due
    good_body = body["last_good_backup"]
    assert set(good_body) == {"created_at", "age_hours", "size_bytes", "verified"}
    assert good_body["created_at"] == good.created_at
    assert abs(good_body["age_hours"] - 1.0) < 0.05
    assert good_body["size_bytes"] == len(COPY_CONTENT)
    assert good_body["verified"] is True
    assert set(body["flag"]) == {"reason", "since"}
    assert body["flag"] == {"reason": None, "since": None}
    protection = body["protection"]
    assert set(protection) == {"local_current", "fully_protected", "offsite"}
    assert protection["local_current"] is True
    assert protection["fully_protected"] is True
    assert set(protection["offsite"]) == {"status", "last_sync_at"}
    assert protection["offsite"]["status"] == "current"


def test_fully_protected_is_false_when_the_offsite_is_not_current(session: TestClient, backup_dir: Path):
    """Frozen conformance rule 1 and FR-005: an offsite that is not `current`
    keeps `fully_protected` false, flags the recorded reason, and never
    demotes the local good copy."""
    good, copy = _good_copy(backup_dir)
    offsite = _offsite("unreachable")
    _seed(backup_dir, last_good=good, verified=copy, last_run=_run("good"), offsite=offsite)

    response = session.get("/api/backup/status")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"] == "behind"
    assert body["flag"]["reason"] == "offsite-unreachable"
    protection = body["protection"]
    assert protection["local_current"] is True
    assert protection["fully_protected"] is False
    assert protection["offsite"]["status"] == "unreachable"


def test_age_beyond_the_cadence_is_behind(session: TestClient, backup_dir: Path):
    """A copy older than the persisted cadence is `behind` even though the
    last run was good."""
    good, copy = _good_copy(backup_dir, age=timedelta(hours=25))
    _seed(backup_dir, last_good=good, verified=copy, last_run=_run("good", age=timedelta(hours=25)))

    body = session.get("/api/backup/status").json()
    assert body["state"] == "behind"
    assert body["protection"]["local_current"] is False
    assert body["protection"]["fully_protected"] is False


def test_failed_last_run_is_flagged_with_its_reason(session: TestClient, backup_dir: Path):
    """Spec: a failed cycle leaves the prior good copy visible, flagged
    failed with the recorded reason."""
    good, copy = _good_copy(backup_dir)
    _seed(backup_dir, last_good=good, verified=copy, last_run=_run("failed", reason="verification-failed"))

    body = session.get("/api/backup/status").json()
    assert body["state"] == "failed"
    assert body["flag"]["reason"] == "verification-failed"
    assert body["last_good_backup"] is not None
    assert body["protection"]["local_current"] is True


def test_missed_last_run_is_flagged_with_its_reason(session: TestClient, backup_dir: Path):
    """Spec: a missed occurrence is flagged with its recorded reason."""
    good, copy = _good_copy(backup_dir)
    _seed(backup_dir, last_good=good, verified=copy, last_run=_run("missed", reason="app-not-running"))

    body = session.get("/api/backup/status").json()
    assert body["state"] == "missed"
    assert body["flag"]["reason"] == "app-not-running"


def test_no_backup_yet_is_a_200_state(session: TestClient, backup_dir: Path):
    """Frozen contract: `last_good_backup == null` is `no-backup-yet` at
    HTTP 200 — a fresh configured install is a legitimate state, not an
    error."""
    _seed(backup_dir)

    response = session.get("/api/backup/status")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"] == "no-backup-yet"
    assert body["last_good_backup"] is None


def test_disabled_backups_report_not_configured(plain_session: TestClient):
    """Spec: disabled backups are a state, not an error — and the read needs
    no state at all."""
    response = plain_session.get("/api/backup/status")
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == STATUS_KEYS, f"status keys must be exactly {sorted(STATUS_KEYS)}: {sorted(body)}"
    assert body["state"] == "not-configured"
    assert body["last_good_backup"] is None


@pytest.mark.parametrize(
    "corrupt", [_corrupt_json, _unknown_schema, _missing_state], ids=["corrupt-json", "unknown-schema", "missing-file"]
)
def test_unreadable_enabled_state_is_503_unreadable_state_never_healthy(
    session: TestClient, backup_dir: Path, corrupt
):
    """Spec: state file missing, unreadable, or unknown schema => HTTP 503
    with state `unreadable-state` (frozen body `{"state", "reason"}`),
    never a guessed healthy."""
    corrupt(backup_dir)

    response = session.get("/api/backup/status")
    assert response.status_code == 503, response.text
    body = response.json()
    assert body["state"] == "unreadable-state", f"never a guessed healthy: {body}"
    assert isinstance(body.get("reason"), str) and body["reason"]


# --- anonymous reads and the Origin guard ---------------------------------------------------


def test_anonymous_status_and_runs_reads_are_refused(client: TestClient):
    """Spec: an unauthenticated caller is refused with the standard
    unauthorized envelope on both reads."""
    _error_envelope(client.get("/api/backup/status"), "UNAUTHORIZED")
    _error_envelope(client.get("/api/backup/runs"), "UNAUTHORIZED")


def test_put_config_requires_the_matching_origin(session: TestClient):
    """Design: `PUT` uses the existing Origin guard — a missing or mismatched
    Origin is refused before the cadence change is considered."""
    _error_envelope(session.put("/api/backup/config", json={"cadence": "hourly"}), "UNAUTHORIZED")
    _error_envelope(
        session.put("/api/backup/config", json={"cadence": "hourly"}, headers=ORIGIN_BAD), "UNAUTHORIZED"
    )


# --- GET /api/backup/runs: run-limit handling -------------------------------------------------


def test_runs_are_newest_first_and_capped_by_the_default_limit(session: TestClient, backup_dir: Path):
    """Frozen contract: recent `ScheduledRun` records from `runs.jsonl`,
    newest first, default limit 20, with the documented record keys."""
    _append_runs(backup_dir, 25)

    response = session.get("/api/backup/runs")
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"runs"}, f"the runs body carries exactly 'runs': {sorted(body)}"
    runs = body["runs"]
    assert len(runs) == 20, f"the default limit is 20, got {len(runs)}"
    assert runs[0]["run_id"] == "run-24", f"newest first: {runs[0]}"
    assert runs[1]["run_id"] == "run-23"
    for run in runs:
        assert set(run) == RUN_KEYS, f"run keys must be exactly {sorted(RUN_KEYS)}: {sorted(run)}"


def test_runs_honor_an_explicit_limit(session: TestClient, backup_dir: Path):
    """An explicit `limit` selects the newest N records; a limit above the
    recorded count returns them all."""
    _append_runs(backup_dir, 25)

    small = session.get("/api/backup/runs", params={"limit": 5}).json()["runs"]
    assert len(small) == 5
    assert [run["run_id"] for run in small] == ["run-24", "run-23", "run-22", "run-21", "run-20"]
    large = session.get("/api/backup/runs", params={"limit": 100}).json()["runs"]
    assert len(large) == 25


# --- PUT /api/backup/config: deliberate, validated cadence changes -----------------------------


def test_valid_cadence_change_recomputes_next_due(session: TestClient, backup_dir: Path):
    """Spec: a signed-in operator's valid cadence change takes effect — the
    persisted cadence changes and the next due is recomputed against the new
    cadence (hourly: due within the hour, not a day out)."""
    before = datetime.now(UTC)
    response = session.put("/api/backup/config", json={"cadence": "hourly"}, headers=ORIGIN)
    after = datetime.now(UTC)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["cadence"] == "hourly"
    new_due = _parse(body["next_due"])
    assert before < new_due <= after + timedelta(hours=1, seconds=30), (
        f"the recomputed next due must follow the hourly cadence: {body['next_due']}"
    )
    state = load_state(backup_dir)
    assert state is not None
    assert state.cadence == "hourly"
    assert _parse(state.next_due) == new_due


def test_invalid_cadence_is_refused_without_changing_state(session: TestClient, backup_dir: Path):
    """Spec: a cadence outside `daily`/`hourly` is refused naming the
    accepted values, and the stored state is untouched."""
    before = (backup_dir / "state.json").read_text(encoding="utf-8")

    error = _error_envelope(
        session.put("/api/backup/config", json={"cadence": "weekly"}, headers=ORIGIN), "VALIDATION_ERROR"
    )
    refusal = json.dumps(error)
    assert "daily" in refusal and "hourly" in refusal, f"the refusal must name the accepted values: {refusal}"
    assert (backup_dir / "state.json").read_text(encoding="utf-8") == before


# --- unit pin: the status reader never touches the database (INV-B5) ----------------------------


def test_the_status_reader_takes_no_sqlalchemy_session_and_reads_state_files_only(backup_dir: Path, monkeypatch):
    """The design's status handler reads only state files, never
    `kitchen.db`, and takes no SQLAlchemy session — the pin task 5.2's
    router must reuse `derive_status` as-is. The database layer is poisoned
    so any engine/session use fails the test."""

    def _no_database(*args, **kwargs):
        raise AssertionError("the status reader must not open the database")

    import app.db

    monkeypatch.setattr(app.db, "build_engine", _no_database)
    monkeypatch.setattr(app.db, "session_factory", _no_database)

    parameters = inspect.signature(derive_status).parameters
    assert "session" not in parameters, f"the status reader takes no session: {list(parameters)}"
    for parameter in parameters.values():
        assert parameter.annotation is not Session, f"the status reader takes no Session: {parameter.name}"

    good, copy = _good_copy(backup_dir)
    _seed(backup_dir, last_good=good, verified=copy, last_run=_run("good"), offsite=_offsite("current"))
    status = derive_status(BackupConfig(backup_dir=backup_dir), datetime.now(UTC))
    assert status.state == "healthy"