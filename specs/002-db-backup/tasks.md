---

description: "Task list for feature 002-db-backup"
---

# Tasks: In-Platform Database Backups

**Input**: Design documents from `/specs/002-db-backup/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/backup-api.md, contracts/backup-state.md, quickstart.md

**Tests**: **MANDATORY** — crePOS Constitution v1.1.0 Principle II (Test-First, NON-NEGOTIABLE) and Principle III (meaningful integration coverage). Every test task MUST be written first and observed failing before its implementation task starts.

**Organization**: tasks grouped by user story so each story is implemented, tested, and delivered independently.

**Constitution compliance (v1.1.0)**: this list exercises Principles I–V and the *Tooling & Environment (mise)* section. No principle is relaxed. Tooling tasks (T002, T004, T005) pin the mise-pinned Python and the external `rsync` binary, because the constitution requires every dependency to be justified **and** pinned.

**Format**: `[ID] [P?] [Story] Description`

- **[P]**: parallelizable (different files, no dependency on an incomplete task)
- **[Story]**: US1 / US2 / US3, per spec.md user stories
- Every task names the exact file path it touches

**Path convention** (single project, per plan.md): `src/app/backup/`, `src/app/api/`, `src/app/ui/templates/`, `tests/{unit,integration,contract}/`, `docs/`.

---

## Phase 1: Setup (shared infrastructure)

**Purpose**: skeleton, pins, fixture, CI gate

- [X] T001 Create the module skeleton from plan.md §Project Structure: `src/app/backup/{scheduler,cycle,connection,snapshot,verify,retention,offsite,state,restore_check,config}.py`, `src/app/api/backup.py`, `src/app/ui/templates/dashboard.html`, `tests/unit/`, `tests/integration/`, `tests/contract/`, `docs/`
- [ ] T002 [P] Pin dependencies in `requirements.txt` (installed via `mise run install` into the mise-created `.venv`) — **no new runtime dependencies** for this feature (stdlib `threading`, `datetime`, `sqlite3`, `hashlib`, `json`, `subprocess` only); keep the `001` pins (FastAPI, Pydantic v2, Jinja2, SQLAlchemy 2.x) with exact `==` versions; add the ruff config and pin `ruff==<exact version>` as a dev dependency (`[tasks.lint]` in `mise.toml` already exists — pinning is the only remaining step). Constitution dependency rule: justification stated here; pinning lives in `requirements.txt`/`mise.toml`, not `pyproject.toml` (mise.toml is the single source of truth for tooling)
- [ ] T003 [P] Declare the external tool dependency: record `rsync 3.5.1` (protocol 33) as a required host binary in `docs/backup.md` §Tooling with the research.md R7 justification — `rsync` has no mise backend, so it is exempt from `mise.toml` pinning and MUST be justified in writing per the constitution's dependency rule and the relaxation rule
- [ ] T004 [P] Build a fixture kitchen database in `tests/fixtures/kitchen_fixture.py` that creates the four load-bearing tables named in `contracts/backup-state.md` §4 — `ingredients`, `recipe_version`, `stock_movement`, `production_entry` — with integer minor-unit columns (`001` R3) and seeded non-zero rows, opened in WAL mode
- [ ] T005 [P] Add the CI gate in `.github/workflows/ci.yml` running `mise run test` and `mise run lint` on every PR, with `mise install` before both so CI uses the same mise-pinned Python 3.13.18 and the same repo-root `.venv` path as local development (Constitution Principle V: nothing merges with failing tests or lint; "Tooling & Environment": any CI/local divergence is a defect)

**Checkpoint**: skeleton, pins, fixture, and gates exist; nothing functional yet.

---

## Phase 2: Foundational (blocking prerequisites)

**⚠️ CRITICAL**: no user story can start until this phase is complete. Tests precede implementation per Principle II (Test-First, NON-NEGOTIABLE).

- [ ] T006 [P] Unit tests in `tests/unit/test_config.py` for startup config: cadence outside `daily`/`hourly` is rejected with the accepted values named; missing or unwritable `backup_dir` aborts startup with a message naming what failed, where, and how to fix it; `offsite_destination` may be null (FR-008, Quality Standards fail-fast rule)
- [ ] T007 [P] Unit tests in `tests/unit/test_connection.py` asserting every connection opens with `PRAGMA foreign_keys=ON`, `PRAGMA busy_timeout=5000`, `PRAGMA journal_mode=WAL` on source databases only, and `PRAGMA synchronous=FULL` on write paths (research R9 — FK enforcement is off by default)
- [ ] T008 [P] Unit tests in `tests/unit/test_state_codec.py` for `state.json`: keys `schema_version: 1`, `next_due`, `last_good_backup`, `last_run`, `offsite`, `retention_counts` exactly as in `contracts/backup-state.md` §2; a write leaves no partially written file (temp + `fsync` + `os.replace()`); `runs.jsonl` is append-only, one JSON object per line
- [ ] T009 [P] Integration tests in `tests/integration/test_app_shell.py` for the app factory in `src/app/main.py` and `src/app/auth.py`: startup with a bad config exits non-zero with an actionable message before any request is served; the session cookie is `HttpOnly`/`SameSite=Lax`/`Secure`; a state-changing request with a mismatched `Origin` is rejected (Principle III: the HTTP boundary needs integration coverage)
- [ ] T010 [P] Integration tests in `tests/integration/test_cli.py` for `mise run crepos backup-now`, `mise run crepos backup-status`, and `mise run crepos backup-verify <file>`: each command's observable output and state files match the same cycle run started through the scheduler, i.e. there is no second implementation path (Principle IV: no parallel routes)
- [ ] T011 Implement startup config parsing in `src/app/backup/config.py`: `cadence` enum restricted to `daily` | `hourly` (default `daily`, FR-008); `retention` fixed as `{daily: 7, weekly: 4, monthly: 12}`; `backup_dir` MUST exist and be writable at startup, otherwise exit with an actionable message naming what failed, where, and how to fix it (Constitution Quality Standards: fail fast, not at request time); `offsite_destination` nullable
- [ ] T012 [P] Implement the shared connection helper in `src/app/backup/connection.py`: every connection sets `PRAGMA foreign_keys=ON`, `PRAGMA busy_timeout=5000`, `PRAGMA journal_mode=WAL` (source databases only), and `PRAGMA synchronous=FULL` on write paths — research R9 measured FK enforcement as off by default, so this is the integrity fix, not a nicety
- [ ] T013 [P] Implement the state codec in `src/app/backup/state.py`: `state.json` with `schema_version: 1`, `next_due`, `last_good_backup`, `last_run`, `offsite`, `retention_counts` exactly as in `contracts/backup-state.md` §2; writes via temp file + `fsync` + `os.replace()`; `runs.jsonl` append-only, one JSON object per line
- [ ] T014 Create the app shell the backup router mounts on: `src/app/main.py` (app factory, startup config checks) and `src/app/auth.py` (session cookie `HttpOnly`/`SameSite=Lax`/`Secure`, `Origin` check on state-changing requests) per the `001` plan — required because Principle III demands integration coverage of the HTTP boundary
- [ ] T015 Add CLI entry points in `src/app/cli.py` (`argparse` subcommands `backup-now`, `backup-status`, `backup-verify <file>`), invoked as `mise run crepos …` via the `[tasks.crepos]` task in `mise.toml` (`run = "python -m app.cli"`, `PYTHONPATH = "src"`); no console-script alias or shim is added — there is no packaging file, and every call MUST route to the same cycle/check functions as the scheduler (Principle IV: clean cutover, no parallel routes)

**Checkpoint**: config, connections, state, app shell, CLI — user stories can now proceed in parallel.

---

## Phase 3: User Story 1 — Backups Happen Without Anyone Running Them (Priority: P1) 🎯 MVP

**Goal**: a scheduled cycle produces a verified copy, prunes to retention, mirrors offsite, and records exactly one run record — with no operator action (FR-001, FR-002, FR-003).

**Independent Test**: run two full cycles with zero operator action and assert a verified copy per cycle, both local and offsite copies present, and older copies retired without ever removing the newest good one (spec §Independent Test for Story 1).

### Tests for User Story 1 (write first, observe failure)

- [ ] T016 [P] [US1] Unit tests in `tests/unit/test_retention.py` for the pure rule in `data-model.md` §Retention rule: kept = newest 7 daily ∪ newest 4 weekly ∪ newest 12 monthly; assert pruning "never removes the newest verified local copy or the newest verified offsite copy" (FR-003) and that selection is "by age/count, never by size"
- [ ] T017 [P] [US1] Unit tests in `tests/unit/test_scheduler.py`: `next_due` computed from the persisted last successful run, not process start; a cadence boundary crossed while the app was down yields exactly one run with `outcome: missed` and `reason: "app-not-running"` (FR-001, edge case "Service interruption")
- [ ] T018 [P] [US1] Unit tests in `tests/unit/test_verify.py`: a copy is `verified` only when `PRAGMA integrity_check` is `ok` AND row counts on `ingredients`, `recipe_version`, `stock_movement`, `production_entry` equal the source counts captured at snapshot time; a seeded kitchen with 0 rows fails; SHA-256 is computed streaming in 64 KiB chunks (FR-002, research R5)
- [ ] T019 [P] [US1] Contract tests in `tests/contract/test_backup_state_schema.py` asserting the cycle output matches `contracts/backup-state.md` §1–§3: exactly one `ScheduledRun` per occurrence, failed copy deleted in the same cycle, each retained copy a single `.db` file with no `-wal`/`-shm` sibling, `runs.jsonl` append-only
- [ ] T020 [P] [US1] Unit tests in `tests/unit/test_offsite.py` for the status classifier and reason taxonomy: `current` / `behind` / `unreachable` from exit code and stderr tail, timeout handling, destination SHA-256 mismatch ⇒ `behind`. Tests MUST use a local fixture destination — no real network (Principle III determinism)
- [ ] T021 [P] [US1] Integration tests in `tests/integration/test_backup_cycle.py` using `tests/fixtures/kitchen_fixture.py`: two cycles → two verified copies, `last_good_backup` points at the newest, `sha256sum` of the file equals the hash in `state.json`, and the snapshot completes while a second connection holds an open `BEGIN IMMEDIATE` write transaction (INV-B6)

### Implementation for User Story 1

- [ ] T022 [US1] Implement snapshotting in `src/app/backup/snapshot.py`: dedicated source connection, fresh destination file named `kitchen-<UTC ISO-8601>-<app_version>.db`, `source.backup(destination)` (research R2; the argument order is source → destination)
- [ ] T023 [US1] Implement verification in `src/app/backup/verify.py`: `PRAGMA integrity_check`, row-count comparison against the captured source counts, streaming SHA-256; return `(verified, reason)` with reasons drawn from `data-model.md` §ScheduledRun (`snapshot-error`, `verification-failed`)
- [ ] T024 [US1] Implement retention in `src/app/backup/retention.py`: pure `select_kept(copies, now)` plus `prune()` enforcing the FR-003 assertions; pruning runs before offsite sync so the mirror matches the local kept set
- [ ] T025 [US1] Implement offsite sync in `src/app/backup/offsite.py`: `subprocess.run(["rsync", "-a", backup_dir, destination], timeout=...)`, executed only after local verification passes; classify `current` / `behind` / `unreachable` from exit code and stderr tail; compare destination SHA-256 against local (INV-B4)
- [ ] T026 [US1] Implement the cycle entry point in `src/app/backup/cycle.py` running in a short-lived subprocess (`python -m app.backup.cycle`) in contract order: snapshot → verify → prune → sync → append run record → atomically write state; non-zero exit and deletion of the failed copy on any failure (research R4)
- [ ] T027 [US1] Implement the scheduler thread in `src/app/backup/scheduler.py`: compute due time from `state.json`, spawn the cycle subprocess, detect and record missed runs at startup, never hold a lock on `kitchen.db`
- [ ] T028 [US1] Wire the scheduler into startup in `src/app/main.py` and log every failed cycle with run id, failing stage, and reason so it is diagnosable without local reproduction (Constitution Quality Standards logging requirement)
- [ ] T029 [US1] Add the user-visible backup behaviour to `CHANGELOG.md` and the `docs/backup.md` §Implementation checklist in the same change as T022–T028 (Principle IV/V: Definition of Done — docs and changelog land with the code, not in a later phase)

**Checkpoint**: US1 alone satisfies FR-001, FR-002, FR-003 — the protection value exists with no UI.

---

## Phase 4: User Story 2 — Any Operator Can See Backup State (Priority: P2)

**Goal**: the dashboard answers "last good backup / next run", flags failed or missed cycles with a reason, and distinguishes local-current from fully-protected (FR-004, FR-005).

**Independent Test**: force one failed cycle and one missed cycle, return to normal service, and read last-good, both flags, and a healthy state from the ordinary dashboard screen without server access.

### Tests for User Story 2 (write first, observe failure)

- [ ] T030 [P] [US2] Contract tests in `tests/contract/test_backup_status_api.py` for `GET /api/backup/status` against `contracts/backup-api.md`: exact response keys; `state` derived from outcome + age vs cadence, never stored; `age_hours > cadence` ⇒ `behind` even when the last outcome was `good`; missing `state.json` or unknown `schema_version` ⇒ HTTP 503 with `state: "unreadable-state"`, never a guessed `"healthy"`
- [ ] T031 [P] [US2] Integration tests in `tests/integration/test_backup_flags.py`: restart across a cadence boundary ⇒ `state: "missed"`, `flag.reason: "app-not-running"`, exactly one missed record in `runs.jsonl`; unreachable offsite destination (a non-existent local fixture path, never a real network) ⇒ `local_current: true` and `fully_protected: false` (FR-005, acceptance scenario 3)
- [ ] T032 [P] [US2] Integration tests in `tests/integration/test_status_without_db.py`: delete `kitchen.db` in the fixture and assert `GET /api/backup/status` still returns 200 with the correct last-good information (FR-007, INV-B5 — the status endpoint MUST never open `kitchen.db`)

### Implementation for User Story 2

- [ ] T033 [US2] Implement `GET /api/backup/status` in `src/app/api/backup.py` returning `contracts/backup-api.md` §1 shape, reading only `state.json`
- [ ] T034 [US2] Implement `GET /api/backup/runs?limit=20` in `src/app/api/backup.py` returning the newest `ScheduledRun` records from `runs.jsonl` (same file as T033, so not parallelizable)
- [ ] T035 [US2] Implement `PUT /api/backup/config` in `src/app/api/backup.py`: cadence change only, `Origin` header must match the configured base URL, invalid cadence ⇒ 422 naming the accepted values (FR-008)
- [ ] T036 [US2] Add the dashboard surface in `src/app/ui/templates/dashboard.html`: last good backup time, expected next run, distinct flag with reason, local vs fully-protected
- [ ] T037 [US2] Enforce access in `src/app/api/backup.py`: any authenticated staff may read; cadence change requires the `001` R7 `Origin` check; no role split (spec assumption)
- [ ] T038 [US2] Add the dashboard to `CHANGELOG.md` and `docs/backup.md` §Dashboard in the same change as T033–T037 (Principle IV/V: user-visible changes require docs + changelog in the same change)

**Checkpoint**: US1 + US2 — protection and visibility both work independently.

---

## Phase 5: User Story 3 — Restore Proves Itself (Priority: P3)

**Goal**: a documented restore returns the latest good backup (from offsite when local storage is affected) and a built-in check confirms the restored data is sound before service resumes (FR-006).

**Independent Test**: run the drill from an offsite copy to a scratch path: restore, run the built-in check, resume — under 15 minutes with the check passing.

### Tests for User Story 3 (write first, observe failure)

- [ ] T039 [P] [US3] Contract tests in `tests/contract/test_restore_reconciliation.py`: a restored copy passes `PRAGMA integrity_check`, its row counts match the `source_row_counts` recorded in `state.json`, and INV-1 reconciliation (balance == Σ movements, `001/data-model.md`) passes; a truncated copy fails and the tool instructs restoring the previous copy rather than serving (FR-006 scenario 2)
- [ ] T040 [P] [US3] Integration tests in `tests/integration/test_restore_drill.py`: full drill from an offsite fixture directory into a scratch `kitchen.db`, asserting startup config/schema checks pass against the restored file and the reconciliation check reports ok

### Implementation for User Story 3

- [ ] T041 [US3] Implement `src/app/backup/restore_check.py` used by `crepos backup-verify <file>`: integrity check + row-count comparison against `state.json` + INV-1 recomputation from movement rows; exit non-zero with an actionable reason on mismatch
- [ ] T042 [US3] Update `docs/backup.md` Restore procedure and Restore drill sections to invoke `crepos backup-verify` as step 5 and record the drill outcome in `state.json` / `runs.jsonl`, with a `CHANGELOG.md` entry for the restore drill (Principle IV: docs updated alongside the code)
- [ ] T043 [US3] Add startup schema/config validation against the restored file in `src/app/main.py` so a bad restore fails fast at boot rather than at request time

**Checkpoint**: all three stories independently functional.

---

## Phase 6: Polish & Cross-Cutting Concerns

- [ ] T044 [P] Run every scenario in `specs/002-db-backup/quickstart.md` (A–G) end to end and record observed cycle duration and peak RSS in `docs/backup.md` §Operations against the plan constraints (cycle ≤ 2 s, snapshot RSS bounded) — an observation record, not a CI assertion
- [ ] T045 [P] Add the pruning regression test in `tests/integration/test_cycle_budget.py` asserting a full cycle on the fixture leaves exactly 23 verified copies after 30 cycles and never prunes a verified copy (scale edge case). Do not assert wall-clock time in a test: Principle III requires all tests to be deterministic
- [ ] T046 [P] Tests for startup destination validation in `tests/integration/test_offsite_validation.py`: an unparseable or unwritable `offsite_destination` aborts startup with an actionable message; a subprocess timeout yields `unreachable`, not a traceback; stderr is captured server-side but never echoed to the browser (write first, observe failure)
- [ ] T047 Security hardening in `src/app/backup/offsite.py` and `src/app/backup/config.py`: destination validation at startup, `backup_dir` permissions, subprocess timeout enforced, stderr captured but not echoed to the browser — MUST follow T046 (Principle II ordering)
- [ ] T048 [P] Delete any scratch/validation scripts left under `scripts/scratch/` (Principle I: no dead code) and record FR-001…FR-008 test coverage mapping in `docs/backup.md` §Implementation checklist
- [ ] T049 [P] Verify the CI gate from T005 reproduces local results: `mise run test` and `mise run lint` pass in the same `.venv` with Python 3.13.18 as local development (Tooling & Environment: divergence is a defect)

---

## Dependencies & Execution Order

### Phase dependencies

- **Phase 1** → no dependencies
- **Phase 2** → requires Phase 1; tests (T006–T010) MUST be written and observed failing before their implementations (T011–T015); **BLOCKS all user stories**
- **Phases 3–5** → require Phase 2; then proceed in priority order (US1 → US2 → US3) or in parallel if capacity allows
- **Phase 6** → requires the stories being shipped

### Story dependencies

- **US1 (P1)**: depends only on Phase 2. Fully independent of US2/US3 — the cycle and its state files are testable via the CLI without any HTTP surface.
- **US2 (P2)**: consumes US1's `state.json` records; independently testable by writing a fixture `state.json` directly (T032 deliberately uses no live cycle).
- **US3 (P3)**: consumes US1's copies and US2's state; independently testable against fixture copies on a scratch path.
- **T014** is the only external precondition: it needs the `001` app factory/auth to exist. If `001` is not yet implemented, T014 creates the minimal app shell and `001`'s tasks must reuse it rather than recreate it.

### Within each story

tests (fail first) → helpers/connections → services → orchestration → endpoints → docs/changelog

### Parallel opportunities

- Phase 1: T002, T003, T004, T005 in parallel after T001
- Phase 2: T006–T010 are five separate test files, all parallel; T012 and T013 in parallel after their tests
- US1 tests T016–T021: six separate test files, all parallel
- US1 services T022, T023, T024, T025: four different files, parallel; T026 joins them
- US2 tests T030–T032 parallel; US3 tests T039–T040 parallel
- US2 and US3 can run concurrently once US1's state format (T013) is settled
- Polish: T044, T045, T046, T048, T049 parallel; T047 depends on T046

---

## Parallel Example: User Story 1

```bash
# Wave 1 — failing tests, six independent files:
Task: "Unit tests for retention rule in tests/unit/test_retention.py"
Task: "Unit tests for scheduler due/missed logic in tests/unit/test_scheduler.py"
Task: "Unit tests for verification chain in tests/unit/test_verify.py"
Task: "Contract tests for cycle/state format in tests/contract/test_backup_state_schema.py"
Task: "Unit tests for offsite status classifier in tests/unit/test_offsite.py"
Task: "Integration two-cycle cycle test in tests/integration/test_backup_cycle.py"

# Wave 2 — four independent service files:
Task: "Implement snapshotting in src/app/backup/snapshot.py"
Task: "Implement verification in src/app/backup/verify.py"
Task: "Implement retention in src/app/backup/retention.py"
Task: "Implement offsite sync in src/app/backup/offsite.py"

# Wave 3 — join and wire (sequential): cycle.py → scheduler.py → main.py wiring → CHANGELOG/docs
```

---

## Implementation Strategy

### MVP first (User Story 1 only)

1. Phase 1 (T001–T005)
2. Phase 2 (T006–T015) — critical, blocks everything
3. Phase 3 (T016–T029)
4. **Stop and validate**: `mise run test` + `mise run lint` green + quickstart Scenario A and B pass
5. Ship: backups now happen and are verified — the core protection value (G1, G4)

### Incremental delivery

1. Setup + Foundational → foundation ready
2. US1 → verify two cycles → deploy (MVP)
3. US2 → dashboard flags visible → deploy
4. US3 → restore drill green → deploy
5. Each story adds value without altering the previous stories' contracts

---

## Notes

- [P] = different files, no dependency on an incomplete task
- Each story phase is a complete, independently testable increment
- Tests must be observed failing before their implementation task starts (Principle II)
- Commit after each checkpoint
- No new runtime Python dependencies anywhere in this task list; the only external tool is `rsync` 3.5.1, justified in research.md R7 and pinned in `docs/backup.md` §Tooling
- Constitution references are to **v1.1.0** (Last Amended 2026-11-17), which includes the *Tooling & Environment (mise)* section
