# Contract: Backup State and Cycle

**Feature**: `specs/002-db-backup` | internal + file contract, Phase 1

This is the contract the platform must satisfy *between* its components and on
disk. The HTTP surface is in [backup-api.md](backup-api.md).

## 1. Cycle contract (internal, FR-001/FR-002)

Precondition: app running, `backup_dir` writable, cadence due.

```text
cycle(now):
  dst  = backup_dir / f"kitchen-{now:%Y%m%dT%H%M%SZ}-{app_version}.db"   # fresh file
  counts = row_counts(kitchen.db via read connection)
  source.backup(dst)                    # stdlib, streams pages; no write lock
  ok = integrity_check(dst) == "ok"
        and row_counts(dst) == counts
        and counts[ingredients] > 0 for a seeded kitchen
  if ok: sha = sha256(dst)              # 64 KiB chunks, streaming
  kept = select_kept(verified_copies + [dst], now)   # pure function
  delete(kept complement)               # never newest local / newest offsite
  if ok and destination: rsync(backup_dir, destination); offsite = status(dst)
  append runs.jsonl: one ScheduledRun record (atomic)
  write state.json (temp + fsync + os.replace)
  if not ok: unlink(dst)                # a failed copy never persists
```

Guarantees:
- Exactly one `ScheduledRun` record per scheduled occurrence, always.
- The destination connection is closed before hashing, so each copy is a single
  file (measured: no `-wal` sibling after close).
- Non-zero exit / exception in the snapshot subprocess ⇒ `outcome=failed`,
  `reason=snapshot-error` or `verification-failed`, copy deleted.

## 2. `state.json` schema (FR-004, FR-005, FR-007)

```json
{
  "schema_version": 1,
  "cadence": "daily",
  "next_due": "2026-11-17T03:00:00Z",
  "last_good_backup": {
    "path": "/backups/crepos/kitchen-20261116T030012Z-0.1.0.db",
    "created_at": "2026-11-16T03:00:12Z",
    "sha256": "9f1c…",
    "size_bytes": 18743296
  },
  "last_run": {
    "run_id": "0b9a…",
    "planned_at": "2026-11-16T03:00:00Z",
    "outcome": "good",
    "reason": null,
    "duration_ms": 141,
    "offsite_status": "current"
  },
  "offsite": {
    "status": "current",
    "last_sync_at": "2026-11-16T03:00:31Z",
    "destination": "other-box@other.tailnet:/var/backups/crepos/",
    "mirrored_sha256": ["9f1c…", "4a7b…"]
  },
  "retention_counts": { "daily": 7, "weekly": 4, "monthly": 12 }
}
```

Rules:
- `schema_version` is written into the file, so a future app can read an old
  state file after a rebuild (FR-007). No compatibility shims: unknown
  `schema_version` ⇒ status endpoint reports an error state, not a guess.
- Writes are temp-file + `fsync` + `os.replace()`; a crash never leaves a
  truncated state file.
- `last_good_backup` is null immediately after a first-ever failed cycle — the
  dashboard then shows "no good backup yet", never a stale path.

## 3. `runs.jsonl` contract

One JSON object per line = one `ScheduledRun`. Append-only. Rotated only by
retention policy (never rotated by size). Read by the dashboard's history view
and by the restore runbook to pick the previous good backup.

## 4. Verification conformance requirements (what "good" means)

| Check | Must be | Rejected alternative |
|---|---|---|
| `PRAGMA integrity_check` | `ok` | insufficient alone — measured: a stale raw copy from a live WAL DB passed while containing zero rows |
| Row-count equality on `ingredients`, `recipe_version`, `stock_movement`, `production_entry` | exact match with source counts | none accepted |
| Non-zero rows for a seeded kitchen | `ingredients > 0` | — |
| SHA-256 recorded | yes, streamed | whole-file read into memory |
| Offsite hash match after rsync | equal to local | trusting rsync exit code alone |

## 5. Restore contract (FR-006)

`docs/backup.md` is the single restore procedure; the platform's obligation is:
1. the restored file must pass `PRAGMA integrity_check` + row-count comparison
   against `state.json`'s recorded `source_row_counts`;
2. startup config/schema checks must pass against the restored file (fail fast);
3. the app's reconciliation invariant INV-1 (`001/data-model.md`) must hold after
   restore — mismatch ⇒ restore the previous copy, do not serve.
