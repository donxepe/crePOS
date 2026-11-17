# Data Model: In-Platform Database Backups

**Feature**: `specs/002-db-backup` | **Date**: 2026-11-16

Key structural decision (research R6): **none of these entities are rows in
`kitchen.db`.** They are records in `/backups/crepos/state.json` and
`runs.jsonl`, which is what makes FR-007 possible — losing the kitchen database
cannot make backup history unreadable. The only SQLite files involved are the
copies themselves.

## Entity: BackupCopy

One verified snapshot of the whole kitchen database.

| Field | Type | Rules |
|---|---|---|
| `path` | string | under `/backups/crepos/`; exactly one `.db` file, no `-wal`/`-shm` siblings after the cycle (verified: destination WAL is checkpointed on close) |
| `filename` | string | `kitchen-<UTC ISO-8601>-<app_version>.db`; app version in the name makes a schema-incompatible restore visible (FR-007) |
| `created_at` | UTC ISO-8601 | set at snapshot completion, not at cycle start |
| `size_bytes` | int | recorded after snapshot |
| `sha256` | string (64 hex) | computed streaming in 64 KiB chunks; recorded only after verification passes |
| `source_row_counts` | object | `{ingredients, recipe_version, stock_movement, production_entry}` captured at snapshot time — the reference for the completeness check |
| `verified` | bool | true only if integrity_check + row-count match + hash computed (research R5) |
| `bucket` | enum | `daily` / `weekly` / `monthly` — which retention slot it occupies |
| `offsite` | bool | the copy exists at the destination with a matching `sha256` |

**Invariant**: a copy with `verified == false` is never referenced by
`last_good_backup` and is deleted at the end of the same cycle.

## Entity: ScheduledRun

One occurrence of the cadence. Append-only in `runs.jsonl`.

| Field | Type | Rules |
|---|---|---|
| `run_id` | string | UUID, stable across app updates |
| `planned_at` | UTC ISO-8601 | derived from `next_due` persisted in state, never from process start |
| `outcome` | enum | `good` \| `failed` \| `missed` |
| `reason` | string \| null | required when `outcome != good`: `app-not-running`, `snapshot-error`, `verification-failed`, `prune-error`, `offsite-unreachable`, `disk-full` |
| `copy_path` | string \| null | null for `missed` runs (spec: missed runs produce no copy) |
| `duration_ms` | int | measured cycle time; feeds the growth/headroom edge case |
| `offsite_status` | enum | `current` \| `behind` \| `unreachable` for this run |

State transition: `planned` → (cycle starts) `running` → `good` | `failed`. If
the app was down when `planned_at` passed, the startup detector emits a `missed`
run directly (research R3).

## Entity: OffsiteSyncState

| Field | Type | Rules |
|---|---|---|
| `status` | enum | `current` (all kept local copies mirrored and hashes match), `behind` (mirrored but a newer local copy has not synced), `unreachable` (last attempt failed) |
| `last_sync_at` | UTC ISO-8601 \| null | |
| `mirrored_sha256` | list | hashes present at the destination |
| `destination` | string | fixed at setup; not user-managed in-app (FR-003) |

Drives FR-005: the dashboard reports **local current** vs **fully protected**
from these fields, never from the database.

## Entity: BackupConfiguration

| Field | Type | Rules |
|---|---|---|
| `cadence` | enum `daily` \| `hourly` | chosen once at setup; change is an explicit operator action (FR-008) |
| `retention` | object | `{daily: 7, weekly: 4, monthly: 12}`; fixed for v1 |
| `backup_dir` | path | must exist and be writable at startup — startup fails fast with an actionable message if not (Constitution, Quality Standards) |
| `offsite_destination` | string \| null | null means no offsite; status then never claims "fully protected" |

`state.json` fields consumed by the dashboard: `schema_version`,
`last_good_backup` (path + created_at + sha256), `next_due`,
`last_run` (outcome + reason), `offsite` (OffsiteSyncState),
`retention_counts`.

## Retention rule (deterministic, testable)

```text
kept = newest 7 daily  ∪ newest 4 weekly (one per calendar week) ∪ newest 12 monthly
delete = verified copies not in kept
         minus newest verified local copy
         minus newest verified offsite copy
```

Pruning is by age/count only, never by size. Assertions inside `select_kept()`
enforce the two "never delete" clauses (FR-003), so they are unit-testable
without a filesystem.

## Invariants

| # | Invariant | Enforced by |
|---|---|---|
| INV-B1 | Every copy reachable from the dashboard has `verified == true` | verification chain, R5 |
| INV-B2 | `last_good_backup` is always a file that exists on disk with a matching SHA-256 | state write happens after hash check; status endpoint re-checks existence |
| INV-B3 | Pruning never removes the newest verified local copy or the newest verified offsite copy | assertions in `retention.select_kept` |
| INV-B4 | The destination never holds a copy whose hash differs from the newest verified local copy | sync runs only after local verification; hash compared after rsync |
| INV-B5 | Backup state remains readable when `kitchen.db` is unreadable | state stored outside the DB (R6); status endpoint never opens `kitchen.db` |
| INV-B6 | A cycle never holds a write lock on `kitchen.db` | snapshot uses its own read connection; measured 37 ms snapshot while a writer held `BEGIN IMMEDIATE` |

## Relationships

```text
BackupConfiguration ──defines cadence──> ScheduledRun   (1 cadence → many runs)
ScheduledRun        ──produces 0..1──> BackupCopy       (0 for missed/failed)
BackupCopy          ──mirrored?──> OffsiteSyncState
BackupCopy          ──restored as──> kitchen.db         (manual, docs/backup.md)
```
