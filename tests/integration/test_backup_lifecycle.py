"""The full backup lifecycle, end to end (database-backup task 6.1; spec
"Scheduled backups run without operator action", "One fixed offsite
destination mirrors the kept local set", "Dashboard reports actual backup
state", "Backup status API is authenticated and state-derived", "Operator
commands use the same cycle and checks", and "Restore is verified before
service resumes").

One test walks a kitchen through its whole backup lifecycle over the
throwaway database and temporary directories:

1. a fixture kitchen (the quickstart demo seed) is configured with a
   temporary backup directory and a local offsite destination served by the
   fake `rsync` double the cycle tests use — a local copy executable on
   `PATH`, so no network and no real transfer (design §Risks "Test
   determinism");
2. `state.json` is pre-seeded with a future `next_due` (design
   §"persisted scheduling": an app test with a backup directory never lets
   the lifespan scheduler spawn), the app is initialized, and one cycle
   records a verified copy through the shared `run_cycle` path;
3. the status is read through `GET /api/backup/status` and the dashboard:
   `healthy`, the last good backup, the next due time, and full protection
   with the current mirror;
4. `backup-now` runs through the same cycle path and records the same kind
   of result as the scheduled cycle;
5. the app shuts down, the persisted `next_due` moves 2.5 days into the
   past (simulated downtime across three daily cadence boundaries), and the
   app restarts: the startup phase records one `missed` run per elapsed
   boundary with reason `app-not-running`, re-anchors `next_due` to the
   future, leaves the last good backup untouched, and the API, the
   dashboard, and `backup-status` all report the missed flag with the good
   copy still visible;
6. the newest verified copy is carried to a restore location and verified
   through the restore check: integrity, row counts against the recorded
   reference, and the INV-1 reconciliation all pass (`EXIT_OK`), both via
   `check_restored_copy` and via `backup-verify`.

Determinism: the direct cycle's times come from one captured clock value;
the real-clock CLI runs are asserted by shape and ordering; neither app
start ever spawns the cycle subprocess (pre-seeded future due, then a
re-anchored future due), so no thread timing, subprocess, or wall-clock
race enters the assertions, and the only external executable is the fake
`rsync` (constitution Principle III; design §Risks).
"""

import dataclasses
import os
import re
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from helpers import DEMO_LOGIN, DEMO_PASSWORD, login, make_client

from app.backup.config import BackupConfig
from app.backup.cycle import EXIT_GOOD, run_cycle
from app.backup.restore_check import EXIT_OK, check_restored_copy
from app.backup.snapshot import read_row_counts
from app.backup.state import (
    SCHEMA_VERSION,
    BackupState,
    load_runs,
    load_state,
    write_state,
)
from app.cli import main, seed_demo

RETENTION = {"daily": 7, "weekly": 4, "monthly": 12}
OFFSITE_TIMEOUT_SECONDS = 5.0
MODE_ENV = "FAKE_RSYNC_MODE"
STATUS_KEYS = {"last_good_backup", "next_due", "cadence", "state", "flag", "protection"}
RUN_KEYS = {"run_id", "planned_at", "outcome", "reason", "duration_ms", "offsite_status", "copy_path"}
BACKUP_SECTION_RE = re.compile(
    r'<section\b[^>]*id="backup-status"[^>]*>(.*?)</section>', re.DOTALL | re.IGNORECASE
)

# The fake rsync double: a local copy executable, the process boundary the
# offsite unit and cycle tests use. No network, no real transfer.
FAKE_RSYNC = """\
#!/bin/sh
# Fake rsync for the lifecycle test: no network, no real transfer — the
# mirror is a local copy. Behaviour is selected by FAKE_RSYNC_MODE; every
# invocation is logged to FAKE_RSYNC_LOG, one space-joined argv line per call.
printf '%s\\n' "$*" >> "$FAKE_RSYNC_LOG"

mode="${FAKE_RSYNC_MODE:-copy}"
case "$mode" in
  copy)
    ;;
  *)
    echo "fake rsync: unknown mode $mode" >&2
    exit 99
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

mkdir -p "$dst"
cp -a "${src%/}/." "$dst/"
"""


def _iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _parse(text: str) -> datetime:
    moment = datetime.fromisoformat(text)
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _backup_section(html: str) -> str:
    """The inner markup of `<section id="backup-status">`."""
    match = BACKUP_SECTION_RE.search(html)
    assert match, "the landing page must keep <section id=\"backup-status\">"
    return match.group(1)


def _text(fragment: str) -> str:
    """The fragment with tags and whitespace collapsed, for honest-word checks."""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", fragment)).strip()


def _copy_names(directory: Path) -> set[str]:
    return {p.name for p in directory.glob("kitchen-*.db")}


@pytest.fixture()
def kitchen(db_path: Path) -> Path:
    """The fixture kitchen: the quickstart demo seed over the throwaway
    database, so every application table exists, the seeded tables carry
    rows, and the seeded stock reconciles with its movement history
    (INV-1) from the first row."""
    seed_demo(db_path)
    return db_path


@pytest.fixture()
def backup_dir(tmp_path: Path) -> Path:
    """A temporary backup directory for this test's copies and state files."""
    path = tmp_path / "backups"
    path.mkdir()
    return path


@pytest.fixture()
def fake_bin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fake `rsync` on `PATH` plus its argv log path (the same process
    boundary double as the cycle tests); the mode defaults to `copy`."""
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


def _backup_env(backup_dir: Path, offsite_dir: Path) -> dict[str, str]:
    return {"CREPOS_BACKUP_DIR": str(backup_dir), "CREPOS_OFFSITE": str(offsite_dir)}


def test_the_full_backup_lifecycle_records_copies_status_backup_now_missed_boundaries_and_restore(
    kitchen: Path,
    backup_dir: Path,
    fake_bin: Path,
    offsite_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    """Spec lifecycle: a scheduled occurrence produces a good backup; a
    successful sync reports full protection; downtime is recorded as missed
    runs; the dashboard and API show the actual state; `backup-now` records
    the same kind of result; and a restored copy passes the restore check."""
    t0 = datetime.now(UTC)

    # Pre-seed a future `next_due` (design §"persisted scheduling"): the
    # lifespan scheduler then has no missed boundary to record and no due
    # to spawn, so the test drives the cycles itself and stays deterministic.
    write_state(
        backup_dir,
        BackupState(
            schema_version=SCHEMA_VERSION,
            cadence="daily",
            next_due=_iso(t0 + timedelta(days=1)),
            last_good_backup=None,
            last_run=None,
            offsite=None,
            retention_counts=dict(RETENTION),
            verified_copies=[],
        ),
    )

    config = BackupConfig.from_env(_backup_env(backup_dir, offsite_dir))
    assert config is not None

    # --- 1. initialize the app; one cycle records a verified copy -----------
    with make_client(
        kitchen, monkeypatch, **_backup_env(backup_dir, offsite_dir)
    ) as client:
        login(client, DEMO_LOGIN, DEMO_PASSWORD)

        result = run_cycle(
            config, kitchen, now=t0, offsite_timeout_seconds=OFFSITE_TIMEOUT_SECONDS
        )
        assert result.outcome == "good", f"the fixture cycle must record a good copy: {result}"

        state = load_state(backup_dir)
        assert state is not None
        assert state.schema_version == 1
        assert state.cadence == "daily"
        assert state.next_due == _iso(t0 + timedelta(days=1))
        assert len(state.verified_copies) == 1
        first_good = state.last_good_backup
        assert first_good is not None
        assert datetime.fromisoformat(first_good.created_at) == t0
        first_copy = backup_dir / Path(first_good.path).name
        assert first_copy.is_file()
        assert state.offsite is not None
        assert state.offsite.status == "current"
        assert state.offsite.mirrored_sha256 == [first_good.sha256]
        runs = load_runs(backup_dir)
        assert [r.outcome for r in runs] == ["good"]
        # The append-only run line is written before the sync, so its
        # offsite_status stays None; the sync result lands on the state.
        assert runs[0].offsite_status is None
        assert state.last_run is not None
        assert state.last_run.offsite_status == "current"

        # The mirror carries the kept set plus the state/run evidence, and
        # it was mirrored locally by the fake rsync — never over a network.
        assert _copy_names(offsite_dir) == {Path(first_good.path).name}
        assert (offsite_dir / "state.json").is_file()
        assert (offsite_dir / "runs.jsonl").is_file()
        log_lines = fake_bin.read_text(encoding="utf-8").splitlines()
        assert len(log_lines) == 1
        assert str(offsite_dir) in log_lines[0]

        # --- 2. status through the API: healthy and fully protected ----------
        status_response = client.get("/api/backup/status")
        assert status_response.status_code == 200, status_response.text
        body = status_response.json()
        assert set(body) == STATUS_KEYS
        assert body["state"] == "healthy"
        assert body["cadence"] == "daily"
        assert body["next_due"] == state.next_due
        assert body["last_good_backup"] is not None
        assert body["flag"] == {"reason": None, "since": None}
        assert body["protection"]["local_current"] is True
        assert body["protection"]["fully_protected"] is True
        assert body["protection"]["offsite"]["status"] == "current"

        runs_response = client.get("/api/backup/runs")
        assert runs_response.status_code == 200
        run_entries = runs_response.json()["runs"]
        assert len(run_entries) == 1
        assert set(run_entries[0]) == RUN_KEYS
        assert run_entries[0]["outcome"] == "good"

        # --- 3. the same state on the dashboard ------------------------------
        dashboard = client.get("/")
        assert dashboard.status_code == 200
        words = _text(_backup_section(dashboard.text)).lower()
        assert "last good backup" in words, words
        assert "next due" in words, words
        assert "fully protected" in words, words
        assert "not fully protected" not in words, words

        # --- 4. `backup-now` through the shared cycle path --------------------
        exit_code = main(["backup-now", "--db", str(kitchen)])
        assert exit_code == EXIT_GOOD

        state = load_state(backup_dir)
        assert state is not None
        assert len(state.verified_copies) == 2
        second_good = state.last_good_backup
        assert second_good is not None
        assert second_good.path != first_good.path
        second_copy = backup_dir / Path(second_good.path).name
        assert second_copy.is_file()
        assert _parse(state.next_due) >= t0 + timedelta(days=1)
        runs = load_runs(backup_dir)
        assert [r.outcome for r in runs] == ["good", "good"]
        assert state.last_run is not None
        assert state.last_run.offsite_status == "current"
        assert runs[1].planned_at > runs[0].planned_at
        assert runs[1].copy_path == second_good.path
        assert _parse(runs[1].planned_at) > t0

        # The mirror now carries both kept copies; still exactly the fake
        # local executable, twice — no network at any point.
        assert _copy_names(offsite_dir) == {
            Path(first_good.path).name,
            Path(second_good.path).name,
        }
        log_lines = fake_bin.read_text(encoding="utf-8").splitlines()
        assert len(log_lines) == 2

    # --- 5. restart across a missed boundary ---------------------------------
    # The app is down; the persisted due moves 2.5 days into the past, so
    # three daily boundaries elapsed while it was not running.
    downtime = datetime.now(UTC) - timedelta(days=2.5)
    state = load_state(backup_dir)
    assert state is not None
    write_state(backup_dir, dataclasses.replace(state, next_due=_iso(downtime)))

    with make_client(
        kitchen, monkeypatch, **_backup_env(backup_dir, offsite_dir)
    ) as client:
        # The startup phase recorded one missed run per elapsed boundary and
        # re-anchored the schedule to the first boundary in the future.
        runs = load_runs(backup_dir)
        assert len(runs) == 5
        missed = runs[2:]
        assert [r.outcome for r in missed] == ["missed"] * 3
        assert all(r.reason == "app-not-running" for r in missed)
        assert all(r.copy_path is None for r in missed)
        assert all(r.duration_ms == 0 for r in missed)
        assert [r.planned_at for r in missed] == [
            _iso(downtime + timedelta(days=number)) for number in range(3)
        ]
        state = load_state(backup_dir)
        assert state is not None
        assert state.next_due == _iso(downtime + timedelta(days=3))
        assert _parse(state.next_due) > datetime.now(UTC)
        assert state.last_good_backup == second_good  # untouched by the downtime
        # The newest missed run is the state's last run, so the shared
        # derivation flags the downtime until a good run replaces it.
        assert state.last_run is not None
        assert state.last_run.outcome == "missed"
        assert state.last_run.reason == "app-not-running"
        assert state.last_run.planned_at == missed[-1].planned_at

        login(client, DEMO_LOGIN, DEMO_PASSWORD)

        # The API reports the missed flag with the good copy still visible.
        status_response = client.get("/api/backup/status")
        assert status_response.status_code == 200, status_response.text
        body = status_response.json()
        assert body["state"] == "missed"
        assert body["flag"] == {
            "reason": "app-not-running",
            "since": missed[-1].planned_at,
        }
        assert body["last_good_backup"] is not None
        assert body["protection"]["local_current"] is True
        assert body["protection"]["fully_protected"] is True

        # The dashboard shows the distinct missed flag until a good run.
        dashboard = client.get("/")
        assert dashboard.status_code == 200
        words = _text(_backup_section(dashboard.text)).lower()
        assert "missed" in words, words
        assert "app-not-running" in words, words
        assert "last good backup" in words, words

        # The CLI status derivation agrees: same state, same flag.
        capsys.readouterr()
        assert main(["backup-status"]) == 0
        output = capsys.readouterr()
        assert "missed" in output.out, output.out

    # --- 6. the restored copy passes the restore check ------------------------
    state = load_state(backup_dir)
    assert state is not None
    good = state.last_good_backup
    assert good is not None
    copy_name = Path(good.path).name
    restore_dir = tmp_path / "restore"
    restore_dir.mkdir()
    restored = restore_dir / copy_name
    shutil.copy2(backup_dir / copy_name, restored)

    check = check_restored_copy(restored, backup_dir)
    assert check.ok is True, check.message
    assert check.exit_code == EXIT_OK
    assert check.reason is None

    # The reference is real: the restored copy's row counts equal the
    # recorded source counts, and the seed actually wrote rows.
    entry = next(
        e for e in state.verified_copies if Path(e.path).name == copy_name
    )
    assert entry.source_row_counts["user"] > 0
    assert read_row_counts(restored) == entry.source_row_counts

    # And the operator command returns the check's own success code.
    assert main(["backup-verify", str(restored)]) == EXIT_OK

    # Nothing partial survived the lifecycle.
    assert list(backup_dir.glob("*.partial")) == []