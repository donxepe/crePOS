# Design

## Context

See `proposal.md` for motivation. The current `src/app/backup/` modules and
`src/app/api/backup.py` contain only docstrings; `main.py` validates
`CREPOS_BACKUP_DIR` and passes a boolean to the dashboard; the CLI explicitly
does not advertise backup commands. `specs/002-db-backup/` holds a detailed
frozen design (spec, plan, data model, research, contracts, quickstart) that is
never revised. It is the reference for this change, but it contains a few
assumptions that do not match the shipped repository: the load-bearing table is
`ingredient` (singular), auth checks the `user` row so HTTP status cannot be
served when `kitchen.db` is gone, and the app has no version constant for the
proposed filename token. This design settles those points.

Constraints: one Python process, SQLite in WAL mode, one fixed offsite
destination, no new runtime Python dependency, existing session/Origin auth,
and the constitution's test-first and fail-fast rules.

## Goals / Non-Goals

**Goals:**

- Make the dashboard and documentation tell the truth before any backup code
  ships.
- Deliver the cycle described in `database-backup/spec.md`: scheduled
  snapshots, verification, retention, offsite mirroring, durable state,
  status API, dashboard status, CLI commands, and restore check.
- Keep the scheduler and HTTP status honest about downtime, failures, and
  offsite lag.
- Keep all cycle behavior testable deterministically without a real network.

**Non-Goals:**

- No independent watchdog outside the app; the accepted fate coupling and its
  re-evaluation trigger remain as recorded in `specs/002-db-backup/spec.md`.
- No restore UI, no manual "run backup now" HTTP endpoint, no multiple or
  user-managed offsite destinations, no backup of anything but `kitchen.db`.
- No change to `kitchen.db` tables or existing order/stock APIs.
- No revision of `specs/002-db-backup/**`.

## Decisions

### Truth first, then delivery

The first task changes the dashboard and docs to state that automatic backups
are not currently running, pins that with regression tests, and records a
changelog entry. It also makes `docs/backup.md` an honest interim runbook:
no automatic snapshots exist, a manual online `sqlite3 .backup` is the only
safe interim copy, and the runbook no longer tells an operator to run a
nonexistent `backup-verify`. The final tasks replace the interim copy with the
shipped backup status and runbook. This sequencing prevents a half-finished
change from ever presenting a false recovery point.

### Configuration and precedence

Add `BackupConfig` in `src/app/backup/config.py` and replace the bare
`backup_dir` field on `AppConfig` with `backup: BackupConfig | None` (clean
cutover; update all call sites and tests). Environment variables:

- `CREPOS_BACKUP_DIR` -- optional; unset leaves backups disabled.
- `CREPOS_BACKUP_CADENCE` -- `daily` (default) or `hourly`; seeds the initial
  state when backups are first configured.
- `CREPOS_OFFSITE` -- optional single destination, local path or rsync
  `[user@]host:path`; unset means no offsite mirror.

When `CREPOS_BACKUP_DIR` is set, startup validates that the directory exists
and is writable, the cadence is one of the two accepted values, and `rsync` is
available when an offsite destination is configured. Remote reachability is a
runtime status, not a startup check. An unset directory leaves backups
disabled even if the other variables are present.

Once `state.json` exists, its persisted cadence is authoritative; the
environment variable is only the initial seed. A deliberate change goes
through `PUT /api/backup/config`, which validates and persists the new cadence
and recomputes `next_due`. This avoids an environment edit silently overriding
an operator's recorded choice while still giving setup a way to choose hourly
from day one.

### State is a versioned file beside the copies

Reuse the file-only model from `002` (state outside `kitchen.db`):
`<backup_dir>/state.json` and `<backup_dir>/runs.jsonl`. `state.json` carries
`schema_version: 1`, `cadence`, `next_due`, `last_good_backup`, `last_run`,
`offsite`, `retention_counts`, and a verified-copy manifest. Each manifest
entry stores path, created time, size, SHA-256, and `source_row_counts` for
every application table. The manifest is what makes pruning and
`backup-verify` deterministic without guessing from filenames; the frozen 002
example omitted the manifest and singular `ingredient` table, and the restore
contract needs both corrected.

Writes use a temporary file, `fsync`, and `os.replace()`; `runs.jsonl` is
append-only. Unknown `schema_version` is never overwritten or guessed at: the
scheduler refuses to run, the API returns `unreadable-state`, and the operator
gets an actionable CLI error. `last_good_backup` is only considered usable if
the file still exists and has the recorded size.

### Snapshot and verification

The cycle writes a fresh file named `kitchen-<UTC compact timestamp>.db`
(microsecond precision; no app-version token because the application defines
no version). Snapshot creation uses a dedicated source connection and
`sqlite3.Connection.backup` into a `.partial` file; the `.partial` file is
renamed to the final name only after verification passes. `PRAGMA
integrity_check` must return `ok`; every application table's row count in the
copy must equal the source count; SHA-256 is computed streaming in 64 KiB
chunks. The source count is read before and after the snapshot: if a write
changed the source between those reads, the copy is refused with a
`verification-failed` reason rather than risking a false good copy. The four
tables named in `002` are not the whole business any more, so verification
enumerates all application tables from the schema metadata, including orders,
sales, modifiers, users, recipes, stock, and production.

The snapshot uses its own read connection and no `BEGIN IMMEDIATE`; it never
holds a write lock on `kitchen.db`. A failed verification deletes the partial
file and records the failure; the previous good manifest entry remains
untouched.

### One cycle entry, a lock, and persisted scheduling

`src/app/backup/cycle.py` owns one `run_cycle()` path used by both the CLI
`backup-now` command and the subprocess entry `python -m app.backup.cycle`;
the scheduler invokes the subprocess so a crash in snapshot/verify code does
not take down request handlers. The cycle takes an exclusive `flock` on
`<backup_dir>/.lock`; a second invocation exits with a clear "already running"
message and records no run. That closes the race between the scheduler and
CLI without a database lock.

The scheduler is one daemon thread started in the app lifespan only when
`AppConfig.backup` is present. It computes due time from the persisted
`state.json`, never from process start. On startup, if `next_due` has passed,
it records one `missed` run per elapsed cadence boundary with reason
`app-not-running` before waiting for the next due time. When no state exists
yet, it initializes state with the configured cadence and an immediate
`next_due` so a fresh deployment takes its first backup promptly. It wakes on
a scheduler event when the API changes cadence. Tests inject a clock and drive
the scheduler's due calculation directly; tests that create an app with a
backup directory pre-seed a future `next_due` unless they are testing the
scheduler.

### Cycle order and offsite honesty

The cycle order is:

```text
lock
  -> snapshot to .partial
  -> verify integrity + stable source counts + row counts + sha256
  -> rename to verified file, update manifest, prune old verified copies
  -> append the ScheduledRun to runs.jsonl
  -> write state with the new local result
  -> if destination: rsync the kept set, classify offsite
  -> write final state with offsite status
unlock
```

The two state writes make the offsite mirror include the current manifest and
run history while the final live state records whether the sync succeeded. If
the process dies between them, the next startup sees the newer run record and
treats offsite as behind until a later sync; a local good copy is never
demoted by an offsite failure. Pruning only deletes verified copies in the
manifest, by age/count, and never the newest verified local or newest verified
offsite copy. `state.json` and `runs.jsonl` are included in the mirror so
offsite recovery has its own evidence.

Offsite sync runs only after local verification. For a local destination, the
cycle compares the copied file's SHA-256 directly. For a remote destination,
it performs a follow-up `rsync --checksum --dry-run` comparison against the
kept set; a nonempty difference list or failed exit is `behind`/`unreachable`,
not current. This is a transport-independent equivalent of the 002 hash
comparison and avoids requiring a second remote protocol. Offsite failure
leaves the local run good and marks the report `local current` with
`fully protected false`; `healthy` requires both local and offsite current.

### Status derivation and surfaces

A single service reads the state files and derives the status used by the API
and dashboard, so page and JSON cannot disagree. The status states are
`healthy`, `behind`, `failed`, `missed`, `no-backup-yet`, and
`not-configured`, plus the HTTP-error state `unreadable-state`. `behind` covers
age beyond cadence and offsite lag/unreachability; `failed` and `missed` come
from the last run's outcome; `no-backup-yet` is a configured installation with
no verified copy. `flag` carries the recorded reason (including
`app-not-running` and `offsite-unreachable`). The status handler reads only
state files, never `kitchen.db`.

One nuance from the frozen contract: normal session auth loads the user from
`kitchen.db`, so the HTTP status endpoint cannot serve after the database is
lost even though its own handler never opens the database. The recovery path
that works without `kitchen.db` is `crepos backup-status`, which reads the
records beside the copies. The design keeps one auth path rather than adding a
second token-only dependency; the runbook names the CLI for lost-database
recovery.

The dashboard renders the same derived object server-side: last good backup
time, next due, flag and reason, and local-versus-offsite protection, with
distinct copy for disabled, no-backup-yet, failed, missed, and unreadable
states. It uses no client computation. `GET /api/backup/status`,
`GET /api/backup/runs`, and `PUT /api/backup/config` follow the 002 API
contract with the added `not-configured` state; the status endpoint requires a
normal signed-in session, `PUT` uses the existing Origin guard, and invalid
input returns the standard envelope. No `POST /api/backup/run-now` endpoint is
added.

### CLI and restore check

`cli.py` gains `backup-now`, `backup-status`, and `backup-verify <file>`.
`backup-now` calls the same `run_cycle()` as the scheduler subprocess;
`backup-status` calls the same status derivation as the API/dashboard;
`backup-verify` uses `backup/restore_check.py` to run integrity, compare every
table count against the reference recorded for that copy, and recompute the
stock reconciliation invariant (balance == sum of movements). It resolves the
reference from a sibling `state.json`, then the configured backup directory,
and fails with an actionable message if neither exists. A mismatch exits
non-zero and names the previous good copy to restore. The CLI's existing
promise-hygiene tests that assert backup commands are absent are flipped to
assert the shipped commands; `test_ui_feedback.py` must not keep a stale
"backup commands are unimplemented" guard.

### Documentation and OpenSpec truth

The truth task corrects `openspec/config.yaml` so it no longer claims every
`specs/001-* ... specs/008-*` entry is implemented history: `002` is a frozen
draft/design reference and this change owns its living capability (the missing
`004` directory also means the blanket `001..008` claim is wrong). It updates
README, PRODUCT, deployment and homelab docs, `.env.example` comments, and the
user-guide backup-status description. The final task rewrites `docs/backup.md`
to the shipped restore procedure and adds the operational details for
`CREPOS_BACKUP_CADENCE`, `CREPOS_OFFSITE`, and `rsync`. The smoke test gains
`/api/backup/status` only if the configured deployment has backups enabled, or
checks a 200 API envelope without asserting a particular state.

## Risks / Trade-offs

- **Fate coupling**: a dead app stops backups. Mitigation: restart-time missed
  runs, a visible flag, and the recorded Option C re-evaluation trigger; the
  independent watchdog stays out of scope.
- **Source mutation during snapshot**: user writes can make the before/after
  counts differ. Mitigation: refuse the copy rather than mark it good; the next
  scheduled occurrence retries. At this business's scale the write window is
  small.
- **Remote offsite verification**: `rsync --checksum --dry-run` is a second
  pass over the mirror. Mitigation: 23 small files at the documented scale;
  local destinations hash directly; a failure is reported as behind rather
  than corrupting local protection.
- **State race / concurrent runs**: scheduler and CLI can overlap. Mitigation:
  exclusive file lock; a concurrent run is refused without writing a run
  record.
- **Auth vs lost database**: HTTP cannot authenticate after `kitchen.db` is
  lost. Mitigation: the CLI status and restore check are the documented
  recovery path; the handler itself never opens the database.
- **Offsite state lag**: the first state write precedes sync, so the offsite
  copy's final status field can lag one cycle. Mitigation: the copy and run
  history are mirrored, and the restore procedure selects the newest verified
  file rather than trusting only an offsite status field.
- **Unknown state schema after an upgrade**: overwriting could hide history.
  Mitigation: refuse to write, surface `unreadable-state`, and require an
  operator decision before reinitializing.
- **Test determinism**: real threads and scheduled cycles can race. Mitigation:
  injectable clock, pre-seeded future due times, local/fake rsync executable,
  and no real network.

## Migration Plan

1. Deploy the truth task first; verify the dashboard and docs no longer claim
   backups. Existing deployments with `CREPOS_BACKUP_DIR` still have no
   automatic copies during this phase; the interim runbook says so.
2. Deploy the cycle with the directory already mounted. Set
   `CREPOS_BACKUP_CADENCE` and `CREPOS_OFFSITE` as needed and ensure `rsync`
   exists in the container's host path where offsite sync runs. On first start
   the scheduler initializes `state.json` and runs the first cycle promptly.
3. Verify with `crepos backup-status`, then run one restore drill from the
   offsite copy to a scratch path and run `crepos backup-verify`.
4. Rollback: remove the deployment's `CREPOS_BACKUP_DIR` to disable the
   scheduler without touching `kitchen.db`; existing copies and state remain
   readable by the previous CLI until the deployment is restored. No schema
   migration is required.
