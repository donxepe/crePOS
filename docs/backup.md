# Backup — crePOS (kitchen.db)

**Status**: **shipped** runbook — the app takes scheduled, verified backups
when `CREPOS_BACKUP_DIR` is configured
**Last updated**: 2026-12-17

This is the restore runbook for the `database-backup` capability
(`openspec/changes/database-backup/`, delivered from the frozen design
reference `specs/002-db-backup`). Every command and path below exists in the
shipped code: the cycle (`src/app/backup/cycle.py`), the status surfaces
(`src/app/backup/status.py`), the restore check
(`src/app/backup/restore_check.py`), the CLI
(`src/app/cli.py`), and the API (`src/app/api/backup.py`).

## What we are protecting and why it matters

The entire system state is **one file**: `kitchen.db` (SQLite, WAL mode),
bind-mounted at `/data/kitchen.db` in the app container. Recipes, price history,
stock balances, movement history, and production entries all live there — a DB
backup **is** the full system backup. There is no secondary data store, so no
multi-system coordination is needed.

Loss impact: losing the file loses recipe/price history permanently; losing a day
of entries costs manual re-entry of that day's production and receipts.

## What the shipped cycle does

When `CREPOS_BACKUP_DIR` is set, the app starts an in-process scheduler
(`src/app/backup/scheduler.py`) that takes a backup cycle at the persisted
cadence — `daily` (default) or `hourly`. The due time comes from the persisted
`state.json`, never from process start; boundaries missed while the app was down
are recorded as `missed` runs with reason `app-not-running` at startup. With no
backup directory configured, no scheduler runs and no copies are taken — the
dashboard says exactly that.

One cycle (the single `run_cycle()` path the scheduler subprocess, the CLI
`backup-now`, and `python -m app.backup.cycle` all share) runs in this order
under an exclusive `<backup_dir>/.lock` — a concurrent invocation is refused as
`busy` and records nothing:

1. **Snapshot**: an online consistent copy of `kitchen.db` via SQLite's backup
   API into a fresh `kitchen-<UTC compact timestamp>.partial` file
   (`kitchen-20261217T030000123456Z.partial`), through a dedicated read
   connection. The kitchen keeps serving writes; the cycle never holds a write
   lock on `kitchen.db`.
2. **Verify**: `PRAGMA integrity_check` must return `ok`; the source row counts
   read before and after the snapshot must be equal (a committed write in that
   window refuses the copy); every application table's row count in the copy
   must equal the source; SHA-256 is streamed in 64 KiB chunks. A failed copy is
   deleted in the same cycle and never becomes the last good backup.
3. **Record**: only a verified copy is renamed to its final
   `kitchen-<timestamp>.db` name and enters the manifest in `state.json`.
4. **Prune**: retention keeps the newest **7 daily + 4 weekly + 12 monthly**
   verified copies, pruning only by age and count, and never the newest verified
   local or newest verified offsite copy. Only manifest entries are ever named.
5. **Mirror** (only when `CREPOS_OFFSITE` is set): `rsync -a --delete` the kept
   set — copies plus `state.json` and `runs.jsonl` — to the one fixed
   destination, then verify it (see Offsite mirror below). An offsite failure
   never demotes the local run: local stays current, the report shows
   `fully_protected: false`.
6. **State**: `state.json` (atomic replacement — an interrupted write leaves the
   previous complete record intact) and the append-only `runs.jsonl` are written
   around the sync so the mirror carries the current manifest and run history.

A failed cycle records a `failed` run with its reason and leaves `last_good_backup`
pointing at the previous good copy. Backup records live **outside** `kitchen.db`,
so they remain readable when the database is lost, replaced, or rebuilt —
`backup-status` works without it.

Recovery points: RPO is one cadence interval (24 h `daily`, 1 h `hourly`);
RTO is under 15 minutes with the restore procedure below.

## Backup configuration

The app parses and validates backup configuration at startup
(`src/app/backup/config.py`), fail-fast with a message naming what failed and
how to fix it. Copy-paste template: `.env.example`.

| Variable | Default | Meaning |
|---|---|---|
| `CREPOS_BACKUP_DIR` | unset (backups off) | Directory for backup copies and their state. When set it must exist and be writable at startup or the app refuses to start naming it; unset/empty disables backups even if the variables below are set. The compose/quadlet examples mount `./backups` (host) at `/backups/crepos`, owned by uid 1000. |
| `CREPOS_BACKUP_CADENCE` | `daily` | `daily` or `hourly`; anything else is refused naming both accepted values. Seeds the initial schedule when backups are first configured; afterwards the cadence persisted in `state.json` is authoritative and changes go through `PUT /api/backup/config`. |
| `CREPOS_OFFSITE` | unset (local only) | One fixed offsite destination: a local path or rsync `[user@]host:path`. When set, `rsync` must be on the app container's PATH at startup or the app refuses to start naming it; remote reachability is runtime status, not a startup check. |

**rsync requirement.** The offsite mirror runs `rsync` as a subprocess inside
the app container, and startup checks `rsync` on the container's PATH when
`CREPOS_OFFSITE` is set. The shipped image (`python:3.13.18-slim` base, see
`Dockerfile`) does **not** carry `rsync`: install it into the image (for
example `apt-get install -y rsync` in the `Dockerfile`) before enabling
`CREPOS_OFFSITE`, or leave `CREPOS_OFFSITE` unset and keep backups local only.
Do not stand up a second backup path — no host cron, no separate `rsync` timer:
the app owns the mirror, and a second path would diverge from it.

Proxmox LXC/VM snapshots remain box-loss insurance only — filesystem capture
with no SQLite quiesce is not a consistent backup.

## Offsite mirror

The destination is the one fixed value in `CREPOS_OFFSITE` — nothing discovers
or selects destinations. After local verification the cycle mirrors the backup
directory with `rsync -a --delete` under a timeout, then verifies the mirror so
a zero exit code is never trusted alone:

- a **local** destination: each mirrored file's SHA-256 is compared against the
  local copy;
- a **remote** `[user@]host:path` destination: a follow-up
  `rsync --checksum --dry-run` against the kept set — a nonempty difference list
  is `behind`, not `current`.

The offsite status is `current`, `behind`, or `unreachable` (timeout or
connection-style refusal). Failure text from `rsync` is classified into a fixed
reason and never surfaces to the browser. A local destination must be a path
reachable from inside the app container (a bind mount), not a host path the
container cannot see.

## Operator commands

All three exist in `src/app/cli.py` and route to the same cycle, status, and
check code as the scheduler and API — there is no second implementation path.
There is **no** HTTP "run backup now" endpoint: the CLI is the run-now path.

| Command | What it does | Exit codes |
|---|---|---|
| `mise run crepos backup-now` (container: `crepos backup-now`, optionally `--db <path>`) | One manual cycle through the same `run_cycle()` path — records the same run record, manifest entry, and state a scheduled occurrence does. Needs `CREPOS_BACKUP_DIR` set. | 0 good · 1 failed (reason printed) · 2 busy (another cycle holds the lock; nothing recorded) |
| `mise run crepos backup-status` | The derived status printed for the operator, read **only** from the state records beside the copies — `kitchen.db` is never opened, so this is the recovery path when the database is lost. | 0 |
| `mise run crepos backup-verify <file>` | The restore check for one backup copy against the reference recorded for it (sibling `state.json` first, then the configured backup directory — never guessed from filenames). | 0 ready to serve · 1 integrity-failed · 2 no-reference · 3 row-count-mismatch · 4 stock-mismatch (each failure names the previous good copy to restore instead) |

The restore check verifies `PRAGMA integrity_check`, every table's row count
against the `source_row_counts` recorded for that copy, and the INV-1 stock
reconciliation invariant (every `ingredient_stock` balance equals the sum of its
`stock_movement` rows).

## Status surfaces

The dashboard's **Backup status** section and `GET /api/backup/status` render
the same server-derived object (`src/app/backup/status.py`): last good backup,
next due, cadence, the state, any flag with its reason, and local-versus-offsite
protection. States: `healthy`, `behind`, `failed`, `missed`, `no-backup-yet`,
`not-configured`, plus `unreadable-state` (HTTP 503) when an enabled state
cannot be read — never a guessed healthy. `fully_protected` requires a current
local **and** a current offsite copy; a kitchen without `CREPOS_OFFSITE` is
never reported fully protected.

| Endpoint | Purpose |
|---|---|
| `GET /api/backup/status` | The derived status in the documented shape; signed-in session required; `not-configured` is a 200 state for a disabled kitchen. |
| `GET /api/backup/runs?limit=20` | Recent run records from `runs.jsonl`, newest first (default limit 20). |
| `PUT /api/backup/config` | The deliberate cadence change (`{"cadence": "daily"\|"hourly"}`), behind the Origin guard; recomputes `next_due` and wakes the scheduler. Invalid cadence is refused naming the accepted values; a disabled kitchen is refused naming `CREPOS_BACKUP_DIR`. |

No endpoint ever opens `kitchen.db` — but normal session auth loads the user
from it, so after the database is lost the HTTP surfaces cannot authenticate;
`backup-status` and `backup-verify` are the recovery commands that work without
it.

## Restore procedure

Restore from a copy the cycle recorded — the restore check resolves the
reference from the recorded manifest and refuses an unrecorded file
(exit 2, `no-reference`).

1. **Stop the app container** (`podman stop crepos` / `systemctl stop crepos`).
2. **Pick the copy**: the newest verified copy in `/backups/crepos`
   (`./backups` on the host) — or, when local storage was affected, the newest
   verified copy from the offsite mirror (the mirror carries `state.json` and
   `runs.jsonl`, so its own recorded reference travels with it).
3. **Verify before serving**: `crepos backup-verify <copy>` (run it from the
   directory carrying the recorded `state.json`, or with `CREPOS_BACKUP_DIR`
   set) must exit 0. A non-zero exit names the reason and the previous good
   copy — restore that one instead; do not serve from the failed copy.
4. **Put it in place**: remove the current `/data/kitchen.db*` (including any
   `-wal`/`-shm` siblings), copy the verified file to `/data/kitchen.db`, and
   fix ownership to the container's run user (uid 1000).
5. **Start the container**; the startup config/schema checks must pass against
   the restored file (fail fast, not at request time).
6. **Confirm**: sign in, check the dashboard's Backup status section is healthy
   (or run `backup-now` to take a fresh verified copy immediately), and spot-check
   that stock balances match the movement history.

Target: under 15 minutes end to end (RTO).

## Restore drill

Run one supervised end-to-end drill per quarter from the offsite copy to a
scratch path — never over live data without step 1 — and record the result and
elapsed time here. Minimum once before every schema change.

| Date | Copy used | Result | Elapsed |
|---|---|---|---|
| _(no drill recorded yet)_ | | | |

## What this does NOT rely on

- **Proxmox LXC/VM snapshots**: filesystem capture with no SQLite quiesce — not a
  consistent backup. Keep them as box-loss insurance; they do not meet the RPO
  above.
- Cloud "database" services: the system has none by design.
- A separate host-side backup job: the accepted design (Option B per
  `docs/assessments/db-backup/decision.md`) puts backup ownership in the app.
  The accepted residual risk is fate coupling — a dead app stops backups — with
  the re-evaluation trigger recorded in `specs/002-db-backup/spec.md`; startup
  records the missed boundaries so the gap is visible, not silent.