# Backup — crePOS (kitchen.db)

**Status**: restore runbook + host carve-out for `specs/002-db-backup`
(Option B per `.specify/assessments/db-backup/decision.md`)
**Last updated**: 2026-11-10

Scheduling, snapshotting, verification, pruning and offsite sync are **platform
features** (`specs/002-db-backup`). What stays outside the app is this document:
what is protected, the targets, the manual restore procedure, and the two things
the host must provide. The earlier host-side cron design (this file's previous
"Backup method" and "Schedule") is superseded — do not run a second backup path.

## What we are protecting and why it matters

The entire system state is **one file**: `kitchen.db` (SQLite, WAL mode),
bind-mounted at `/data/kitchen.db` in the app container. Recipes, price history,
stock balances, movement history, and production entries all live there — a DB
backup **is** the full system backup. There is no secondary data store, so no
multi-system coordination is needed.

Loss impact: losing the file loses recipe/price history permanently; losing a day
of entries costs manual re-entry of that day's production and receipts.

## Targets

| Metric | Target | Notes |
|---|--------|-------|
| RPO (max data loss) | 24 h default; 1 h if the kitchen cannot tolerate losing a service day | chosen at setup (`002-db-backup` FR-008); changing it is a deliberate operator action |
| RTO (time to restored operation) | < 15 min | stop container, replace file, start, sanity-check |
| Retention | 7 daily + 4 weekly + 12 monthly copies, local, mirrored to one offsite destination | ≈ 23 files × tens of MB — storage is a non-issue; keep the rule anyway so it can't creep |

## Backup method (in-platform, one approved path)

The app takes an **online consistent snapshot** through SQLite's backup API
(`sqlite3.Connection.backup`) while serving requests. Rules:

- **NEVER** plain-copy `kitchen.db` (or its `-wal`/`-shm` siblings) while the
  database is live: an un-checkpointed WAL tail makes a raw copy stale or
  internally inconsistent. If the app is stopped before a copy, checkpoint first
  (`sqlite3 kitchen.db "PRAGMA wal_checkpoint(TRUNCATE);"`).
- Copies land in `/backups/crepos/` (bind-mounted into the container). Filenames
  carry timestamp + application version, so a restore crossing an incompatible
  schema change is visible.
- Every scheduled cycle, in this order: snapshot → verify → prune to retention →
  offsite sync → one state record.
- Verification: `PRAGMA integrity_check` must print `ok`, plus a row-count spot
  check on the four load-bearing tables (ingredients, recipe versions, stock
  movements, production entries). A zero-row backup of a seeded kitchen is a
  failure. A copy that fails verification is never "the last good backup"; the
  cycle is recorded failed with a reason and the dashboard flags it.
- Pruning deletes by age/count, never by size, and never removes the newest good
  local copy or the newest offsite copy.

## Backup state — why it lives outside kitchen.db

`/backups/crepos/state.json` plus one appended log line per run: timestamp, file,
size, integrity result, offsite sync status. It sits beside the copies, **not
inside the database**, so `kitchen.db` failing cannot make backup history
unreadable (`002-db-backup` FR-007), and the dashboard answers "last good backup",
"expected next run", local-vs-offsite currency from that file with no server
access.

## Offsite (one fixed destination)

Default: `rsync -a --delete /backups/crepos/ other-box@other.tail.net:/var/backups/crepos/`
— destination configured once at setup, not managed in the app (FR-003). The
mirror of the pruned set means the *previous* good backup is recoverable offsite.
Sync runs only after local verification passes, so the remote never holds a
corrupt copy as its latest. Alternative if no second box exists: `rclone` to any
S3-compatible store.

Host provides exactly two things: the `/backups/crepos` volume and a tailnet route
to the destination box. Nothing else runs on the host.

## Restore procedure (FR-006 — what backups are actually for)

1. Stop the app container.
2. `sqlite3 <backup-file> "PRAGMA integrity_check;"` → `ok`.
3. Remove current `/data/kitchen.db*`, copy the backup into place, fix ownership
   to the container's run user. When local storage was affected, start from the
   offsite copy instead.
4. Start the container; startup config/schema checks must pass against the
   restored file (fail fast, not at request time).
5. **Built-in sanity check**: the app's own reconciliation invariant (data-model
   INV-1) is the post-restore test. Run `mise run crepos backup-verify <restored-file>` (or `pytest -q tests/contract`), or without CI
   access spot-check that a few ingredients' displayed balances equal their
   movement-history sums. Mismatch → the copy was corrupt; restore the previous
   one, do not serve from it.

Target: under 15 minutes end to end (RTO).

## Restore drill

One supervised end-to-end drill per quarter from the **offsite** copy to a scratch
path — never over live data without step 1 — running step 5. Minimum once before
every schema change. Record the result in `state.json` and the run log.

## What this does NOT rely on

- **Proxmox LXC/VM snapshots**: filesystem capture with no SQLite quiesce — not a
  consistent backup. Keep them as box-loss insurance; they do not meet the RPO/RTO
  targets above.
- Cloud "database" services: the system has none by design.
- A separate host-side backup job: superseded by `specs/002-db-backup`. The
  accepted residual risk is fate coupling — a dead app stops backups — with the
  re-evaluation trigger recorded in `specs/002-db-backup/spec.md`.

## Implementation checklist (feature `002-db-backup`)

- [ ] In-app scheduler at the chosen cadence (daily default, hourly at setup)
- [ ] Snapshot + verification + retention pruning inside the app
- [ ] `state.json` and the per-run log at `/backups/crepos/`
- [ ] Dashboard: last good backup, expected next run, failed/missed flag with
      reason, local-vs-offsite currency (FR-004/FR-005)
- [ ] Offsite destination configured once at setup
- [ ] Host: `/backups/crepos` bind mount + tailnet route to the destination box
- [ ] One supervised restore drill from offsite, result recorded here
