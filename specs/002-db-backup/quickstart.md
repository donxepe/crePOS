# Quickstart: Validating In-Platform Backups

**Feature**: `specs/002-db-backup` | Phase 1 validation guide

Runnable proofs that the cycle, verification, retention, and status surfaces
behave as specified. Entity/field detail lives in [data-model.md](data-model.md)
and the formats in [contracts/backup-state.md](contracts/backup-state.md).

## Prerequisites

- mise: `mise install && mise run venv && mise run install` pins Python 3.13.18
  and creates/activates `.venv` (SQLite 3.53.1 bundled with that interpreter).
- `rsync` available on the host (offsite scenarios use it; scenarios A–C do not).
- A fixture kitchen database (seed command from `001`: `mise run crepos seed-demo`) and a
  writable backup directory:

```bash
mkdir -p /backups/crepos
export CREPOS_DB=/data/kitchen.db CREPOS_BACKUP_DIR=/backups/crepos
mise run crepos init && mise run crepos seed-demo            # from 001, creates a seeded kitchen
```

- Startup fails fast if `CREPOS_BACKUP_DIR` is missing or unwritable — verify
  that first: `mise run crepos serve` with a bad path must exit with an actionable
  message, not fail at request time.

## Scenario A — two full cycles with no operator action (P1, FR-001/002)

```bash
mise run crepos backup-now            # cycle 1
mise run crepos backup-now            # cycle 2
mise run crepos backup-status
```

Expected:
- two `.db` files in `/backups/crepos/`, names carrying timestamp + app version;
- `state.json` `last_good_backup` points at the second file; `next_due` reflects
  the configured cadence;
- `runs.jsonl` has two `good` records with `duration_ms` ≲ 2000;
- each file is a single file (no `-wal`/`-shm` siblings), and
  `sha256sum` matches the hash recorded in `state.json`;
- no file is reported good without `verified: true`.

## Scenario B — a failed copy never counts (FR-002, edge case)

```bash
sqlite3 /backups/crepos/kitchen-<ts>.db "PRAGMA integrity_check;"   # baseline ok
mise run crepos backup-now --inject-truncation        # test hook: snapshot then truncate
ls /backups/crepos/                          # the bad copy is gone
mise run crepos backup-status
```

Expected: the truncated copy is deleted in the same cycle, the run is
`outcome: failed`, `reason: verification-failed`, and `last_good_backup` still
points at the previous good file.

## Scenario C — offsite lag is visible, local protection still counts (FR-005)

```bash
export CREPOS_OFFSITE=nonexistent-box@tailnet:/var/backups/crepos/
mise run crepos backup-now
mise run crepos backup-status
```

Expected: `protection.local_current: true`, `protection.fully_protected: false`,
`offsite.status: unreachable`, `flag.reason: offsite-unreachable`, and the local
copy still counted as good (spec acceptance scenario 3).

## Scenario D — restart detects a missed run (FR-004, edge case)

```bash
python - <<'EOF'
import json, datetime, pathlib
p = pathlib.Path("/backups/crepos/state.json")
s = json.loads(p.read_text())
s["next_due"] = (datetime.datetime.now(datetime.timezone.utc)
                 - datetime.timedelta(hours=5)).isoformat()
p.write_text(json.dumps(s))
EOF
mise run crepos serve &
curl -s localhost:8000/api/backup/status | jq '.state, .flag'
```

Expected: `"missed"` with `reason: "app-not-running"`, exactly one missed record
in `runs.jsonl`, then the next cycle runs promptly. This is the v1 mitigation for
the accepted fate coupling; if a real production gap is ever first noticed *here*,
the Option C watchdog trigger recorded in `spec.md` fires.

## Scenario E — pruning safety (FR-003)

```bash
for i in $(seq 1 30); do
  touch /backups/crepos/kitchen-2026$(printf '%02d' $((i%12+1)))01T000000Z-0.1.0.db
done
mise run crepos backup-status     # retention_counts: {"daily":7,"weekly":4,"monthly":12}
```

Expected: exactly 23 verified copies retained, the newest local copy and the
newest offsite copy both present, no deletion by size.

## Scenario F — restore drill (P3, FR-006, RTO < 15 min)

Follow `docs/backup.md` steps 1–5 from the **offsite** copy to a scratch path:

```bash
sqlite3 /var/backups/crepos/kitchen-<ts>.db "PRAGMA integrity_check;"          # ok
sqlite3 /var/backups/crepos/kitchen-<ts>.db \
  "SELECT COUNT(*) FROM ingredients, recipe_version, stock_movement, production_entry;"
# compare against source_row_counts recorded in state.json
CREPOS_DB=/tmp/restore-kitchen.db pytest -q tests/contract                     # INV-1
```

Expected: integrity `ok`, counts match the recorded `source_row_counts`, INV-1
reconciliation passes, total wall clock under 15 minutes. A mismatch means the
drill fails — restore the previous copy instead.

## Scenario G — performance and memory headroom (constraint check)

```bash
time mise run crepos backup-now
```

Expected: cycle under 2 s; the snapshot subprocess peaks at a few tens of MB even
for a ~90 MB database. Measured in this environment: 38 ms snapshot of a 91.3 MB
DB, 17 MB peak RSS, and the snapshot finished in 37 ms while a second connection
held an open `BEGIN IMMEDIATE` write transaction — staff requests are not
blocked by the cycle.

## Green state required before merge (Principle V)

`pytest -q tests/unit tests/integration tests/contract` and `ruff check src` both
pass, including the six conformance cases in
[contracts/backup-api.md](contracts/backup-api.md).
