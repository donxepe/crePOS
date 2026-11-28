# Research: In-Platform Database Backups

**Feature**: `specs/002-db-backup` | **Date**: 2026-11-16 | **Prior**: `.specify/assessments/db-backup/decision.md` (verdict: go, Option B)

Every open question carried from `decision.md` → "Carried-forward open
questions" is resolved below, and every decision is evaluated against the three
lenses the owner asked for: **performance**, **memory safety**, **data
integrity**.

## Measured evidence (run in this environment, Python 3.13.16 / SQLite 3.54.1)

| Measurement | Result | Why it matters |
|---|---|---|
| Live WAL-mode DB, main file | 4 KB main file, 605 KB `-wal` holding all committed rows | A raw `cp` of `kitchen.db` at that instant copies an essentially empty database |
| `PRAGMA integrity_check` on such a stale raw copy | `ok`, 0 rows | Integrity checking **cannot** detect WAL-tail loss → row-count spot checks are mandatory, not optional |
| `Connection.backup()` snapshot of a 91.3 MB DB | 38 ms | 24 h cadence has ~4 orders of magnitude of headroom; hourly is equally safe |
| Peak RSS of that snapshot process | 17 MB | The backup API streams pages; memory is bounded and does not scale with DB size |
| Snapshot while a second connection held an open `BEGIN IMMEDIATE` write transaction | completed in 37 ms, `integrity_check ok`, rows = last committed state | Backups never block staff writes and never capture uncommitted data |
| `PRAGMA foreign_keys` on a fresh connection to a DB with FKs defined | `0` (off) | FK enforcement is per-connection, not stored in the file — every connection must set it |
| `PRAGMA busy_timeout` default | 5000 ms; a contended `BEGIN IMMEDIATE` blocked the full 5 s then raised `OperationalError: database is locked` | Write paths must set an explicit timeout and treat lock failure as a full rollback |
| `PRAGMA synchronous` reported values | OFF=0, NORMAL=1, FULL=2 (WAL default reports 1) | `FULL` costs one fsync per commit; at ~1k writes/month that is negligible for financial data |
| Reconciliation group-by over 12 000 movement rows | 1.9 ms | INV-1 post-restore check is trivially fast, so it can run inside the cycle |
| Backup destination after connection close | single `.db` file, no `-wal` sibling | Each retained copy is one self-contained file, safe to mirror and hash |

## R1: Language and runtime

- **Decision**: CPython 3.13, one uvicorn worker process, same FastAPI app from
  `001`. Align `001`'s pinned 3.12 to 3.13 (environment ships 3.13.16).
- **Rationale**: *memory safety* here means "no manual allocation, no UB, no
  dangling pointers" — CPython's GC gives that by construction, and the measured
  headroom (38 ms snapshot, 17 MB RSS against a 500 ms p95 target) is ~10× more
  than the workload needs. One process keeps SQLite's single-writer story
  simple: more uvicorn workers multiply connection pools and write contention
  with no benefit at 10 staff.
- **Alternatives considered**:
  - **Go** (`net/http` + `modernc.org/sqlite`): lower RSS, GC-managed, single
    static binary, good concurrency — rejected: second language breaks the
    single test suite/CI gate (Principle I/V), and the performance gap is
    irrelevant at this scale.
  - **Rust** (`axum` + `rusqlite`): strongest compile-time memory guarantees, no
    GC — rejected: ownership/FFI cost buys nothing measurable for a
    10-operator internal tool (Principle I, YAGNI).
  - **Multiple workers**: rejected — WAL handles 10 concurrent readers/writers
    fine (R5 of `001`), and the scheduler would then need cross-process
    coordination to avoid duplicate cycles.

## R2: Snapshot mechanism

- **Decision**: stdlib `sqlite3.Connection.backup(source → destination)` into a
  freshly created file, on a dedicated connection opened by the cycle.
- **Rationale**: this is the only mechanism that is simultaneously consistent,
  online, dependency-free and memory-bounded. It reads the last committed state
  and streams page-by-page (measured 38 ms / 17 MB for 91 MB).
- **Alternatives considered**:
  - **`cp kitchen.db`**: forbidden — proven unsafe by the 4 KB main file / 605 KB
    WAL measurement; `docs/backup.md` already states the rule and the data
    confirms it.
  - **`wal_checkpoint(TRUNCATE)` then copy**: consistent, but forces a
    checkpoint that stalls concurrent writers momentarily and still leaves a
    TOCTOU window. Rejected in favor of the backup API.
  - **Litestream** (continuous WAL replication, PITR): excellent integrity story
    and no scheduler to write — rejected for v1: an external Go component
    outside the platform, no dashboard semantics (FR-004/FR-005 unmet), and
    Option B was already decided. Revisit if PITR ever becomes a requirement.
  - **SQLAlchemy to drive the backup**: rejected — the ORM is not needed for a
    page-level copy; using the raw connection avoids pooling subtleties and the
    thread-affinity rule of `sqlite3` connections.

## R3: Scheduling

- **Decision**: one daemon thread in the app process. At startup, `next_due` is
  computed from the last successful run persisted in `state.json` (not from
  process start time), and on startup if `now > next_due + grace`, one
  `missed` run is recorded with reason `app-not-running` before the first cycle
  runs.
- **Rationale**: no new dependency (Principle I + dependency rule); restart
  correctness for free (FR-007, FR-004 flags); cadence chosen once at setup per
  FR-008 (daily default, hourly selectable).
- **Alternatives considered**:
  - **APScheduler**: rejected — an added dependency for arithmetic a
    `datetime` + lock already does.
  - **Host cron**: rejected — that is Option A, superseded by this feature
    (`docs/backup.md` explicitly says do not run a second path).

## R4: Where the cycle runs (memory safety and blast radius)

- **Decision**: snapshot + verification run in a short-lived **subprocess**
  (`python -m app.backup.cycle <dst>`), invoked by the scheduler thread; only
  the subprocess touches the filesystem copies.
- **Rationale**: process isolation bounds the memory to that subprocess (measured
  17 MB), and a crash in the copy/verify code cannot take down the request
  handlers. If the subprocess exits non-zero, the cycle is recorded `failed`
  with its exit code and stderr tail. This directly addresses the strongest
  objection in the assessment ("a buggy release can break the app and its
  backups in one change") *within* the accepted fate coupling.
- **Alternatives considered**:
  - **Thread in the app process**: simpler, but an exception in verify code
    becomes an app exception and the RSS accounting blends with request memory.
    Rejected for isolation, not for correctness.
  - **Host cron invoking `python -m app.backup.cycle`**: rejected — restores the
    fate coupling the platform feature was built to remove.

## R5: Verification chain (data integrity)

- **Decision**: a copy is "good" only if all three pass, in this order:
  1. `PRAGMA integrity_check` = `ok`;
  2. row counts on the four load-bearing tables (`ingredients`,
     `recipe_version`, `stock_movement`, `production_entry`) match the source's
     counts captured at snapshot time, and a seeded kitchen never has 0 rows;
  3. SHA-256 of the file is recorded in `state.json` and re-checked after offsite
     sync against the destination's hash.
- **Rationale**: step 1 alone provably misses the failure mode that matters —
  measured: a stale raw copy passed `integrity_check` while containing no data.
  Count comparison turns "internally consistent" into "actually complete".
- **Alternatives considered**:
  - **Integrity check only**: rejected on the measurement above.
  - **Full INV-1 reconciliation on every backup**: rejected as the *primary*
    check — it is cheap (1.9 ms at 12k rows) but redundant per cycle; it is the
    restore-time gate (FR-006, `docs/backup.md` step 5), not the per-copy gate.
  - **SQLite `VACUUM`/re-encode as validation**: rejected, extra write amplification
    for no extra signal.

## R6: Where backup state lives (FR-007)

- **Decision**: `/backups/crepos/state.json` (current state, rewritten atomically)
  and `/backups/crepos/runs.jsonl` (append-only, one line per scheduled run).
  Writes use a temp file in the same directory + `os.replace()` + `fsync`.
  The file carries `schema_version`.
- **Rationale**: keeping state outside `kitchen.db` is the only way records
  survive loss of the database itself (FR-007); atomic replace means a crash
  mid-write never leaves a truncated state file (memory-safety analog: no
  partial state).
- **Alternatives considered**:
  - **Separate SQLite state DB**: rejected — a second database is a second thing
    to back up, which is circular; JSON is human-inspectable during a restore
    drill, which matters for a runbook.
  - **SQLite WAL of the app DB with a "backups" table**: rejected, exactly the
    chicken-and-egg risk flagged in `decision.md`.

## R7: Offsite sync

- **Decision**: `subprocess.run(["rsync", "-a", local_dir, dest], timeout=...)` to
  one fixed destination configured at setup; runs only after local verification
  passes; status recorded as `current` / `behind` / `unreachable` from exit code
  and stderr.
- **Rationale**: `rsync` is already on the box (per `docs/backup.md`), it
  preserves the pruned set, and shelling out to it adds no Python dependency.
  The timeout prevents a hung network from blocking the scheduler thread; the
  subprocess's memory is bounded and separate.
- **Alternatives considered**:
  - **Pure-Python copy of copies**: rejected — reimplements incremental transfer,
    and reads whole files into memory unless hand-chunked.
  - **rclone to S3-compatible storage**: allowed fallback when no second tailnet
    box exists; same subprocess pattern, same contract.
  - **Host-side cron rsync**: rejected — a second backup path (contradicts
    `docs/backup.md`) and re-introduces fate coupling for offsite freshness.

## R8: Retention and pruning

- **Decision**: retention is a pure function `select_kept(runs, now)` implementing
  7 daily + 4 weekly + 12 monthly; pruning deletes only files that are (a) not
  in the kept set, (b) not the newest verified local copy, and (c) not the newest
  verified offsite copy. Pruning runs before offsite sync so the mirror matches
  the local kept set.
- **Rationale**: FR-003's hard constraints are expressed as assertions inside the
  function, so the safety rule is testable in isolation without touching the
  filesystem. Age/count only, never size (spec assumption).
- **Alternatives considered**: size-based retention — rejected: a 100 MB copy is
  not "old" and never proves correctness; age is the only meaningful axis for RPO.

## R9: Connection and pragma hygiene (integrity + performance)

- **Decision**: every app connection (request path, scheduler, verify subprocess)
  is opened through one helper that sets, on connect:
  `PRAGMA foreign_keys=ON`, `PRAGMA busy_timeout=5000`, `PRAGMA journal_mode=WAL`
  (source only), and `PRAGMA synchronous=FULL` on the write path.
- **Rationale**: measured `foreign_keys=0` on a fresh connection to a schema that
  defines FKs — the single most common silent integrity hole in SQLite. `FULL`
  costs one fsync per commit; at ~1k writes/month that is free insurance for
  financial records.
- **Alternatives considered**: relying on SQLAlchemy defaults — rejected because
  FK enforcement then depends on which pool connection executes a statement.

## Resolved open questions from `decision.md`

| Open question | Resolution |
|---|---|
| Status-storage mechanism | R6 — `state.json` + `runs.jsonl` beside the copies, atomic writes |
| Where offsite sync executes | R7 — in-app subprocess `rsync`; host provides only the volume and the tailnet route |
| Default cadence | **daily (24 h)**, hourly available at setup (FR-008), measured 38 ms cycle headroom |
| Access control | any authenticated staff may read status; cadence change requires the CSRF Origin check from `001` R7 and is an explicit operator action |
| Fate coupling | accepted for v1 (spec Clarifications, 2026-11-10); restart-time missed-run detection (R3) makes the gap visible while the app is live; the Option C re-evaluation trigger stands |
