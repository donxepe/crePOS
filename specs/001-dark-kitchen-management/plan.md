# Implementation Plan: Dark Kitchen Management

**Branch**: `001-dark-kitchen-management` | **Date**: 2026-11-10 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/001-dark-kitchen-management/spec.md`

## Summary

Build a self-contained web application for a single dark kitchen: track
ingredient stock (receipts, production usage, waste, corrections), manage
versioned recipes starting with the crepe menu, log production that deducts
stock automatically and prices each batch from effective-dated ingredient
costs, and report per-dish cost, margin, and period summaries. Approach
(research.md R1–R9): Python 3.13.18 (mise-pinned) + FastAPI single process serving a JSON API
and server-rendered pages over SQLite (WAL), with integer minor-unit money and
quantities, append-only price history, immutable recipe versions, one
transactional stock-mutation path, and entry-time cost snapshots so historical
reports never drift.

## Technical Context

**Language/Version**: Python 3.13.18, pinned in `mise.toml` and installed/activated
through mise (`mise install`, `mise run venv` → `.venv` at repo root). Re-pinned
from 3.12 when constitution v1.1.0 added *Tooling & Environment (mise)* — a tool
pin change, not a behavior change, so the existing suite is expected to pass
unchanged (Principle IV).

**Primary Dependencies**: FastAPI, SQLAlchemy 2.x, Jinja2, Pydantic v2; dev:
pytest, httpx (integration client), ruff (lint) — see research R1/R2 for the
runtime choices and R9 for why each dev tool earns its place and what was
rejected. All pinned with exact `==` versions in `requirements.txt` and
installed via `mise run install` (uv); no dependency is
added without a stated justification, per the constitution's dependency rule.

**Storage**: SQLite single file, WAL mode, via SQLAlchemy ORM

**Testing**: pytest — unit (services/math), integration (API+DB end-to-end per
user story), contract (API shape conformance + balance reconciliation)

**Target Platform**: Linux x64; one process on a VPS/container; browser UI over
local HTTP. Zero external services (self-contained per spec assumption).

**Project Type**: web-service (JSON API + embedded server-rendered UI)

**Performance Goals**: any page/endpoint < 500 ms p95 at 10 concurrent staff
sessions (research R8)

**Constraints**: offline-capable; all state in one database file; a backup is a
consistent online snapshot taken through the SQLite backup API (feature
`002-db-backup`), never a raw copy of the live file; backup *state* is stored
outside the database file so it survives loss of that file

**Scale/Scope**: single location, ~10 staff accounts, <200 ingredients,
<100 recipes, ~1k production entries/month (research R8)

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| # | Principle (crePOS Constitution **v1.1.0**, Last Amended 2026-11-17) | Gate | Result |
|---|------------------------------------------|------|--------|
| I | Code Quality: Clarity and Simplicity | One boring stack, no speculative abstractions; complexity in data model (snapshots, materialized balance) must carry justification | PASS — justifications recorded in research R4/R5 (financial-data integrity); nothing else added |
| II | Test-First (NON-NEGOTIABLE) | Tasks MUST order failing tests before implementation per story; every requirement gets a red-green pair | PASS — enforced in task generation (Phase 2); test taxonomy fixed here (unit/integration/contract) |
| III | Meaningful Integration Coverage | Contract changes and inter-component boundaries need integration tests | PASS — API contract tests (shape + reconciliation + rejected-write atomicity) specified in contracts/http-api.md conformance section |
| IV | Maintainability: Six Months From Now | Modules independently testable; public changes migrate all callers; no compatibility paths | PASS — services layer holds business rules and is unit-testable without HTTP; append-only entities mean zero migration debt by construction |
| V | Quality Gates | CI (pytest + lint) mandatory for every merge; PR review checks this constitution explicitly | PASS — CI workflow is a task deliverable (Phase 2, `/speckit.tasks`, not yet generated); quickstart Scenario G documents the required green state |
| QS | Quality Standards | Startup config/DB errors fail fast with an actionable message; naming conventions applied consistently; no unpinned dependency | PASS — `src/app/main.py` app factory validates config before serving; deps pinned `==` in `requirements.txt` |
| Tooling | Tooling & Environment (mise) | Python pinned in `mise.toml`; venv created by mise at repo-root `.venv`; CI and local use the same interpreter and venv path | PASS — `mise.toml` pins Python 3.13.18 + uv with `_.python.venv = .venv`; CI runs `mise install` then `mise run test` / `mise run lint`. No deviation from mise is required, so no written spec justification applies |
| Workflow | Development Workflow & Review | PRs carry a spec/task reference; the plan states which principles it exercises or relaxes | PASS — exercises I–V, Quality Standards, and the mise section; **no principle is relaxed** |

**Post-Phase-1 re-evaluation**: design artifacts introduced no new complexity
beyond research-recorded decisions R1–R9; no principle requires amendment.
Gate remains PASS; Complexity Tracking is empty (no unjustified violations).

## Project Structure

### Documentation (this feature)

```text
specs/001-dark-kitchen-management/
├── plan.md              # This file (/speckit.plan command output)
├── research.md          # Phase 0 output (/speckit.plan command)
├── data-model.md        # Phase 1 output (/speckit.plan command)
├── quickstart.md        # Phase 1 output (/speckit.plan command)
├── contracts/           # Phase 1 output (/speckit.plan command)
│   └── http-api.md      # HTTP API contract + conformance requirements
└── tasks.md             # Phase 2 output (/speckit.tasks command - NOT created by /speckit.plan)
```

### Source Code (repository root)

```text
src/
└── app/
│   ├── main.py          # app factory; startup config checks fail fast (constitution Quality Standards)
│   ├── cli.py           # `python -m app.cli` entry point: init | seed-demo | serve | backup-* (invoked as `mise run crepos …`)
│   ├── db.py            # SQLite engine/session setup, WAL mode (research R2)
│   ├── auth.py          # staff session login + attribution dependency (research R7)
│   ├── models/          # SQLAlchemy entities per data-model.md (one module per entity)
│   ├── services/        # business rules: stock.py (apply_movement — single mutation path),
│   │                    # recipes.py, costing.py, summaries.py; unit-testable without HTTP
│   ├── api/             # JSON routes grouped by resource, matching contracts/http-api.md
│   └── ui/              # Jinja2 templates: stock overview, entry forms, recipe editor, reports

mise.toml                # pinned Python 3.13.18 + uv, .venv creation, tasks: venv/install/test/lint/freeze
mise.lock                # mise lockfile (settings.lockfile = true)
requirements.txt         # deps + ruff config pin, exact `==` versions
.github/workflows/ci.yml # PR gate: `mise install` then `mise run test` + `mise run lint`

tests/
├── unit/                # costing math, fractional-batch division, invariant checks (Principle II)
├── integration/         # per-user-story end-to-end: seed → act → assert on DB+API state
└── contract/            # response-shape conformance; balance reconciliation for ALL ingredients;
                         # rejected production entry leaves zero state change (Principle III)
```

**Structure Decision**: single project (template Option 1, expanded): the UI is
server-rendered inside the same process as the API, so there is one package and
one test suite — no separate `backend/`/`frontend/` trees. The `services/` layer
exists because business rules (deduction blocking, costing, versioning) must be
unit-testable without HTTP; it is the minimum structure that satisfies
Principles II and IV, not an organizational partition.

## Complexity Tracking

> **Fill ONLY if Constitution Check has violations that must be justified**

No violations — table intentionally empty (see Constitution Check).
