# Implementation Plan: In-Platform Database Backups

**Branch**: `002-db-backup` | **Date**: 2026-11-16 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/002-db-backup/spec.md`

## Summary

The app itself runs the backup cycle: a stdlib scheduler opens a dedicated
SQLite connection, takes an online consistent snapshot with
`sqlite3.Connection.backup`, verifies it (`PRAGMA integrity_check` **plus** row
counts on the four load-bearing tables **plus** a SHA-256 sidecar), prunes to
the retention rule, mirrors the pruned set to one fixed tailnet destination with
`rsync`, and appends one record to a state file kept **outside** `kitchen.db`.
The dashboard reads that state file — never the database — so FR-007 holds.
Stack: Python 3.13 + FastAPI (already fixed by `001` R1/R2), **zero new runtime
dependencies** (research R1–R9). Every claim below is backed by a measurement run
in this environment (see research "Measured evidence").

Focus requested: performance, memory safety, data integrity. The design answers
each concretely: snapshots stream page-by-page (17 MB peak RSS for a 91 MB DB,
measured), the cycle never holds a write lock (37 ms snapshot while another
connection held an open write transaction, measured), and integrity is layered
because `integrity_check` alone provably cannot detect the WAL-tail loss that
raw copies suffer (measured: a live WAL-mode DB whose main file is 4 KB while
605 KB of committed data sits in `-wal`).

## Technical Context

**Language/Version**: Python 3.13.18 (CPython, pinned in `mise.toml`; the
environment is created by mise — constitution "Tooling & Environment (mise)";
`001` plan pins 3.12 and should be aligned to 3.13, a wording/dependency-pin
change, not a behavior change)

**Primary Dependencies**: unchanged from `001` R1 — FastAPI, Pydantic v2, Jinja2,
SQLAlchemy 2.x. This feature adds **no new packages**: scheduling
(`threading`, `datetime`), snapshot (`sqlite3.Connection.backup`, stdlib since
3.7), hashing (`hashlib`), state codec (`json`), offsite sync (`subprocess` +
host `rsync`). Constitution dependency rule satisfied: no new Python packages
("stdlib suffices"), and the one external tool — host `rsync` 3.5.1 (protocol 33)
— carries its justification in research R7 and is recorded as a pinned tool
requirement in `docs/backup.md` §Tooling, since mise has no rsync backend.

**Storage**: SQLite 3.54.1 (bundled with CPython) in WAL mode for kitchen data;
backup copies as separate SQLite files under `/backups/crepos/`; backup state as
`state.json` + append-only `runs.jsonl` beside the copies.

**Testing**: pytest — unit (due-time math, pruning pure functions, state codec,
reason classification), integration (fixture DB → two full cycles → assert
copies, verification results, state transitions), contract (HTTP status shape,
state-file schema conformance, restore-time INV-1 reconciliation per
`001/data-model.md`).

**Target Platform**: Linux x64, one Proxmox LXC container, tailnet for offsite
reach; `/backups/crepos/` bind-mounted into the container.

**Project Type**: web-service (module inside the existing app + dashboard
surface), not a separate service.

**Performance Goals**: full cycle ≤ 2 s; snapshot ≤ 50 ms at 91 MB (measured
38 ms); verification ≤ 100 ms; dashboard status read ≤ 50 ms; staff request
p95 < 500 ms unaffected by the cycle (snapshot does not block writers —
measured).

**Constraints**: snapshot peak RSS bounded and independent of DB size (measured
17 MB for 91 MB — page streaming, no buffering); never raw-copy a live WAL
database; state must remain readable if `kitchen.db` is lost; a failed cycle
must never be reported as good.

**Scale/Scope**: ≤ 100 MB database over several years; 23 retained copies
(7 daily + 4 weekly + 12 monthly) ≈ 1–2 GB; 1 scheduled cycle per day (hourly
option) for one kitchen; no multi-app or geo-DR.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| # | Principle (crePOS Constitution **v1.1.0**, Last Amended 2026-11-17) | Gate | Result |
|---|------------------------------------------|------|--------|
| I | Clarity and Simplicity | Stdlib-only cycle; scheduler is one thread + one pure function; no framework | PASS — measured evidence in research shows headroom; complexity is confined to the verification chain, justified by the WAL-tail corruption evidence (research R5) |
| II | Test-First (NON-NEGOTIABLE) | Pruning, due-time computation, and failure classification are pure functions testable before wiring; every FR gets a red→green pair | PASS — test taxonomy fixed here; tasks must order failing tests first |
| III | Meaningful Integration Coverage | Cycle touches process boundaries (subprocess `rsync`, filesystem, SQLite) → integration test on a fixture DB plus contract test on the state file and status API | PASS — specified in `contracts/backup-api.md` §Conformance and `quickstart.md` Scenario C/D |
| IV | Maintainability: Six Months From Now | One module per responsibility, no abstraction layer; state file schema versioned in the file itself (`schema_version`) so old copies stay readable after app updates (FR-007) | PASS — no compatibility shims; `docs/backup.md` is the single restore runbook and is not duplicated |
| V | Quality Gates | CI runs pytest + ruff; constitution review is an explicit PR checklist item | PASS — cadence and verification results are machine-readable, so CI can assert "no cycle left a copy unverified" |
| QS | Quality Standards | Startup config errors fail fast with an actionable message; failed cycles log run id + stage + reason; every dependency pinned | PASS — `config.py` aborts startup on an unwritable `backup_dir` or bad cadence; deps pinned in `requirements.txt` (`==`), ruff pinned as a dev dep |
| Tooling | Tooling & Environment (mise) | Python pinned in `mise.toml`, `.venv` created by mise, CI and local use the same interpreter and venv path | PASS — `mise.toml` pins Python 3.13.18 + uv, creates `.venv` (`_.python.venv`), and CI runs `mise install` then `mise run test` / `mise run lint`. Host `rsync` 3.5.1 has no mise backend: justified in research R7 and recorded in `docs/backup.md` §Tooling |
| Workflow | Development Workflow & Review | Changes land via PR with spec reference; this plan states which principles it exercises or relaxes | PASS — exercises I–V, Quality Standards, and the mise section; **no principle is relaxed** |

**Post-Phase-1 re-evaluation**: the design added no component beyond the
scheduler thread, verification, retention, offsite subprocess, and state file —
all required by FR-001–FR-008. Gate remains PASS; Complexity Tracking is empty.

## Project Structure

### Documentation (this feature)

```text
specs/002-db-backup/
├── plan.md              # this file
├── research.md          # Phase 0 — R1–R9 decisions with measurements
├── data-model.md        # Phase 1 — entities, state-file schema, invariants
├── quickstart.md        # Phase 1 — runnable validation scenarios
├── contracts/
│   ├── backup-api.md    # HTTP status/config contract + conformance tests
│   └── backup-state.md  # state.json + runs.jsonl format contract
└── tasks.md             # Phase 2 (NOT created by /speckit.plan)
```

### Source Code (repository root)

```text
src/app/backup/
├── scheduler.py     # thread; computes next due from persisted state; records missed runs on restart
├── cycle.py         # subprocess entry: snapshot → verify → prune → sync → state write (R4)
├── connection.py    # shared connect helper setting the pragmas in R9
├── snapshot.py      # dedicated sqlite3 connection → Connection.backup(target)  (R2, R4)
├── verify.py        # integrity_check + load-bearing table row counts + sha256  (R5)
├── retention.py     # pure prune/candidate-selection functions                  (R8)
├── offsite.py       # subprocess rsync with timeout, status capture             (R7)
├── state.py         # atomic read/write of state.json + append-only runs.jsonl  (R6)
├── restore_check.py # integrity + row-count compare + INV-1 reconciliation for a copy
└── config.py        # cadence, destination, retention parsed at startup; fail fast
src/app/api/backup.py          # GET /api/backup/status, GET /api/backup/runs, PUT /api/backup/config
src/app/ui/templates/dashboard.html   # last good backup, next run, flags, local-vs-offsite
src/app/cli.py                       # `mise run crepos backup-now | backup-status | backup-verify <file>` (mise task wraps `python -m app.cli`)
mise.toml                            # pinned Python 3.13.18 + uv, .venv creation, tasks: venv/install/test/lint/freeze
mise.lock                            # mise lockfile (settings.lockfile = true)
requirements.txt                     # pinned deps (`==`), refreshed by `mise run freeze`; no additions for this feature
.github/workflows/ci.yml             # PR gate: `mise install` then `mise run test` + `mise run lint`
docs/backup.md                       # restore runbook (already written; updated, not duplicated)

tests/
├── unit/          # scheduler due math, missed-run detection, retention pruning, sha256 helper, config fail-fast, offsite classifier
├── integration/   # fixture DB → two cycles: copy verified, pruned, mirrored, state correct; CLI parity; app shell/auth
├── contract/      # status API shape; state.json schema; restore → INV-1 reconciliation passes
└── fixtures/      # kitchen_fixture.py — WAL-mode fixture DB with the four load-bearing tables
```

**Structure Decision**: single project (as in `001`). `backup/` is not a layer —
each module has one externally observable job and is independently testable
without HTTP, which is what Principle II requires for scheduling and retention
logic. The scheduler thread lives in the same process (Option B per
`decision.md`); the accepted fate coupling is documented in the spec, and
restart-time missed-run detection closes the detectability gap while the app is
live.

## Complexity Tracking

> **Fill ONLY if Constitution Check has violations that must be justified**

No violations — table intentionally empty.
