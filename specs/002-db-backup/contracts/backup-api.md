# Contract: Backup HTTP API

**Feature**: `specs/002-db-backup` | Phase 1

All endpoints are inside the existing FastAPI app (`001` R1/R7 auth model:
session cookie, `HttpOnly`/`SameSite=Lax`/`Secure`, `Origin` check on state
changing requests). Any authenticated staff member may read; cadence change
requires the CSRF guard. **No endpoint ever opens `kitchen.db`** (INV-B5).

## `GET /api/backup/status`

Answers FR-004 and FR-005 in one call.

```json
{
  "last_good_backup": {
    "created_at": "2026-11-16T03:00:12Z",
    "age_hours": 9.4,
    "size_bytes": 18743296,
    "verified": true
  },
  "next_due": "2026-11-17T03:00:00Z",
  "cadence": "daily",
  "state": "healthy",            // healthy | behind | failed | missed | no-backup-yet
  "flag": {
    "reason": null,              // e.g. "app-not-running", "verification-failed"
    "since": null
  },
  "protection": {
    "local_current": true,
    "fully_protected": false,    // false when offsite behind/unreachable (FR-005)
    "offsite": {
      "status": "behind",
      "last_sync_at": "2026-11-15T03:02:11Z"
    }
  }
}
```

Rules:
- `state` is derived from `last_run.outcome` + `age_hours` vs cadence; it is
  computed, never stored.
- `age_hours > cadence` ⇒ `state: "behind"` even if the last outcome was `good`.
- `last_good_backup == null` ⇒ `state: "no-backup-yet"` and HTTP 200 (a fresh
  install is a legitimate state, not an error).
- If `state.json` is missing or its `schema_version` is unknown ⇒ HTTP 503 with
  `{"state": "unreadable-state", "reason": "..."}` — never a guessed "healthy".

## `GET /api/backup/runs?limit=20`

Recent `ScheduledRun` records from `runs.jsonl`, newest first.

```json
{ "runs": [ { "run_id": "0b9a…", "planned_at": "…", "outcome": "failed",
              "reason": "offsite-unreachable", "duration_ms": 88,
              "offsite_status": "unreachable", "copy_path": null } ] }
```

## `PUT /api/backup/config`

Body: `{"cadence": "hourly"}` — the only mutable setting (FR-008). Requires the
`Origin` header match the configured base URL. Returns the full config plus the
new `next_due`. Invalid cadence ⇒ 422 with an actionable message naming the
accepted values.

## `POST /api/backup/run-now`

**Out of scope for v1** (spec assumption: no manual "run backup now" button).
The CLI equivalent `mise run crepos backup-now` (mise task wrapping `python -m app.cli`) exists for the restore drill and for
integration tests; it calls the same cycle function, so the contract is
identical and there is no second implementation path (Principle IV).

## Conformance tests (Principle III — required before merge)

1. **Shape**: response keys exactly as above; `protection.fully_protected` is
   false whenever `offsite.status != "current"`.
2. **Missed-run flag**: kill the app across one cadence boundary in the test
   harness, restart, assert `GET /status` returns `state: "missed"` with
   `reason: "app-not-running"` and `runs` contains exactly one `missed` record.
3. **Failed verification**: inject a truncated copy, run the cycle, assert the
   copy is deleted, `last_good_backup` still points to the previous good copy,
   and the run is `failed` with `reason: "verification-failed"`.
4. **Offsite lag**: point `offsite_destination` at an unreachable path, run a
   cycle, assert `local_current: true` and `fully_protected: false` (FR-005 /
   acceptance scenario 3).
5. **Retention safety**: create 30 verified copies, run pruning, assert the
   newest local and newest offsite copies survive and the kept set matches the
   7/4/12 rule (FR-003 edge case).
6. **State independence**: delete `kitchen.db` in the fixture, assert
   `GET /api/backup/status` still returns 200 with correct last-good info
   (FR-007).
