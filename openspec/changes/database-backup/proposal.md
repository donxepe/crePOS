# Proposal

## Why

The README, PRODUCT, deployment docs and dashboard describe automatic database
backups as shipped, but the repository contains only docstring-only module
stubs, backup-directory validation, and no scheduler, API surface, snapshot, or
test. An operator who follows the documented deployment path sets
`CREPOS_BACKUP_DIR`, sees "Automatic backups are configured for this kitchen",
and nevertheless has no recovery point; an offsite `rsync` timer mirrors an
empty directory. This change makes the claims honest first, then delivers the
backup capability so the claim becomes true.

## What Changes

- **Truth first.** Stop the dashboard, README, PRODUCT, deployment runbook and
  backup runbook from claiming automatic backups are running while the cycle is
  absent. Pin the honest copy with regression tests and record the correction
  in the changelog. This is the first task, so the project is never left
  asserting a protection it does not provide.
- **Deliver the backup capability** from the frozen `specs/002-db-backup`
  design: an in-process scheduler taking online consistent snapshots with
  SQLite's backup API; verification by `PRAGMA integrity_check`, load-bearing
  row counts, and streamed SHA-256; deterministic 7-daily / 4-weekly /
  12-monthly retention; mirroring to one fixed offsite destination; and
  append-only `runs.jsonl` plus atomic `state.json` kept outside `kitchen.db`.
- Expose backup status, recent runs, and cadence changes through the existing
  authenticated API and replace the dashboard's configuration-only paragraph
  with the actual backup state (last good backup, next due, failed/missed flag,
  local-vs-offsite protection).
- Add the CLI commands the restore procedure names: `backup-now`,
  `backup-status`, and `backup-verify <file>`, all routing to the same cycle
  and check functions as the scheduler.
- Update `docs/backup.md` from an aspirational runbook into the shipped
  restore procedure, and correct the OpenSpec context that currently calls the
  unimplemented `002` part of the already-implemented frozen history.
- No manual "run backup now" HTTP endpoint; the CLI is the run-now path. No
  new runtime Python dependency: the cycle uses stdlib `sqlite3`, `threading`,
  `hashlib`, `json` and `subprocess`; the host provides `rsync`.
- `specs/002-db-backup/**` stays frozen as design reference and is not
  revised. This change owns the living capability and the implementation.

## Capabilities

### New Capabilities

- `database-backup`: scheduled, verified online backups of the kitchen
  database; retention and one fixed offsite mirror; state records outside the
  database; operator-visible status and flags; and a built-in restore check.

### Modified Capabilities

None. The existing `ui-display-language` requirement that staff copy state the
shipped truth is not weakened; this change adds the capability-specific
requirements for what that truth must contain.

## Impact

- `src/app/backup/` (all stubs become real modules), `src/app/api/backup.py`,
  `src/app/main.py` (router, scheduler lifecycle, dashboard context),
  `src/app/cli.py`, `src/app/ui/templates/dashboard.html`.
- New tests under `tests/unit`, `tests/integration`, `tests/contract` for the
  cycle, state codec, retention, offsite classifier, CLI parity, status API,
  dashboard copy, and restore reconciliation.
- `docs/backup.md`, `docs/changelog.md`, `README.md`, `PRODUCT.md`,
  `docs/deployment-lxc.md`, `docs/homelab-agent-prompt.md`, `.env.example`,
  and the `openspec/config.yaml` context that currently misstates `002`.
- No change to `kitchen.db` schema or to any existing order/stock API.
- The host must supply `/backups/crepos` (already mounted in the compose and
  quadlet examples), a reachable fixed offsite destination, and `rsync` on the
  app container's host path when offsite sync is configured.
