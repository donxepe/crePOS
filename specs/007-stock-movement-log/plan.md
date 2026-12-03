# Implementation Plan: Stock Movement Log

**Branch**: `007-stock-movement-log` | **Date**: 2026-12-02 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `/specs/007-stock-movement-log/spec.md`

## Summary

Replace the per-ingredient "Movement history" section on `/stock` with a single
collapsed-by-default "Movement log" — a chronological feed of the most recent 200
stock movements across the whole kitchen, newest-first — and move the ingredient
details links into the balance table, so each ingredient row links directly to its
details page. A single global query (one `JOIN Ingredient JOIN User`, `ORDER BY id
DESC LIMIT 200`) replaces the per-ingredient batched ledger, and the now-dead
per-ingredient ledger code is removed. No new tables, no new endpoints, one additive
service helper, and the details link is made to match what the live page contract
already documents.

The log is bounded to the most recent 200 movements (matching the API's
`MAX_MOVEMENT_LIMIT = 200`): the performance seed produces ~55,000 movements, so
rendering all of them would break the inherited p95 ≤ 500 ms gate and emit a
multi-MB document. Older movements stay reachable via the per-ingredient details
pages (already paged at 50/page). This small bound is a deliberate spec adjustment,
recorded in `research.md` (R1) and reflected in `spec.md`.

## Technical Context

**Language/Version**: Python 3.13.18 (pinned in `mise.toml`)

**Primary Dependencies**: FastAPI (uvicorn), SQLAlchemy 2.x, Jinja2, Pydantic v2; tests via pytest + TestClient

**Storage**: SQLite single file (`kitchen.db`), WAL mode. **No schema change in this feature.**

**Testing**: pytest; TDD per constitution Principle II — the `/stock` integration checks in
`tests/integration/test_stock_overview.py` are rewritten to pin the new global-log markup
before implementation; the existing suite pins the balance table, cards, and filter that must
not change.

**Target Platform**: server-rendered web app on localhost (uvicorn); browser clients, including
phone width (feature 003 acceptance still applies)

**Project Type**: web-service, single repo — `src/app` (api/, ui/, services/, models/)

**Performance Goals**: inherited gate p95 ≤ 500 ms at ten concurrent staff sessions; `/stock`
must stay under the gate at the ~55,000-movement performance seed (`tests/integration/test_performance.py`),
where the global log is the read most likely to grow with history.

**Constraints**: no inline `<style>`/`<script>`; one stylesheet (`app.css`) + one deferred
script (`app.js`); the page never displays a figure it computed itself (FR-003/SC-004); the log
is read-only and the page adds no write path (FR-009); forms still post directly to existing API
endpoints.

**Scale/Scope**: catalog ceiling ~200 ingredients; hundreds to ~55,000 movements; one global
log section, one relocated details link, one new service helper, and removal of the
per-ingredient ledger.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Gate | Status | Basis |
|------|--------|-------|
| Principle I — Clarity/YAGNI | PASS | The change consolidates a duplicated per-ingredient section into one log and removes the dead per-ingredient ledger code (`ledger`, `_recent_movements`, `LEDGER_COLUMNS`, `RECENT_MOVEMENTS`, `LEDGER_BATCH`); no new write paths, filters, or pagination are added. The only non-additive code is the ledger→global-query replacement, justified below (Complexity Tracking). |
| Principle II — Test-First | PASS | New behaviors (global log render and newest-first ordering, collapsed-by-default, details link in the balance table, removal of the history panels, the empty state, and the 200-cap) get failing integration checks before implementation; the existing `/stock` suite is updated to pin the new markup and drop the removed-history assertions. |
| Principle III — Meaningful Integration Coverage | PASS | An end-to-end flow covers the new behavior (seed movements across ingredients → render `/stock` → expand the log → verify each movement; follow a table link → details page) against the same API endpoints staff use in production; deterministic, isolated (tmp db per test), full-suite-safe. |
| Principle IV — Clean Cutover | PASS | The removal of the per-ingredient history section and the relocation of the details links migrate every template block, JS handler, CSS hook and test assertion in one change; no shim; `contracts/pages.md` updated alongside the code. |
| Performance gate (FR-010) | PASS (carried) | Inherited via the existing performance suite — its `GET /stock` burst already exercises the global log at the ~55,000-movement seed; no performance engineering added. |

**Gates evaluated post-Phase-1 design**: all still PASS — Phase 1 introduced no new
storage, endpoint, or framework surface beyond what is recorded above and in
Complexity Tracking.

## Project Structure

### Documentation (this feature)

```text
specs/007-stock-movement-log/
├── plan.md              # This file (/speckit.plan command output)
├── research.md          # Phase 0 output (/speckit.plan command)
├── data-model.md        # Phase 1 output (/speckit.plan command)
├── quickstart.md        # Phase 1 output (/speckit.plan command)
├── contracts/           # Phase 1 output (/speckit.plan command)
│   └── pages.md         # additive page-contract entries (merged into specs/003-responsive-ui/contracts/pages.md at implementation)
└── tasks.md             # Phase 2 output (/speckit.tasks command - NOT created by /speckit.plan)
```

### Source Code (repository root)

```text
src/app/
├── services/stock.py             # + global_movements() — the new global read helper; − ledger(), _recent_movements(), LEDGER_COLUMNS, RECENT_MOVEMENTS, LEDGER_BATCH
└── ui/
    ├── stock.py                  # stock_overview() now passes a single `movements` list; − the ledger()/totals path
    ├── static/app.js             # − article.item[...] selectors in highlightSelector/unitOf/applyStockVisibility; keep tr.stock-row[...]
    └── templates/
        ├── stock.html            # − "Movement history" section (per-ingredient panels); + single collapsed "Movement log"; + details link in td.name
        └── ingredient.html       # unchanged
    └── static/app.css            # − .item, .item h3, .item h3 .balance, .badge.older (dead once the panels are gone)

tests/integration/
├── test_stock_overview.py        # migrated: per-ingredient history assertions → global-log assertions; row-link assertion; 200-cap test
└── test_performance.py           # unchanged (the /stock burst already covers the new global log)
```

**Structure Decision**: single existing web app — no new modules. The global log's data
comes from a new `global_movements()` helper in `services/stock.py` (which already owns the
movement formatting via `movement_fields` and the per-ingredient `movements_for`), and the
route lives in `create_stock_router()` in `ui/stock.py`, which already owns the stock rows and
the render. No new endpoint is added.

## Complexity Tracking

| Violation | Why Needed | Simpler Alternative Rejected Because |
|-----------|------------|-------------------------------------|
| Replacing the per-ingredient batched ledger (`ledger()`/`_recent_movements()`/`LEDGER_COLUMNS`/`RECENT_MOVEMENTS`/`LEDGER_BATCH`) with a single global query + a `global_movements()` helper (non-additive removal of shipped code) | The new global log needs the newest 200 movements across all ingredients; one `JOIN Ingredient JOIN User ORDER BY id DESC LIMIT 200` is simpler and faster than the `union_all` batched per-ingredient approach, and it reuses `movement_fields` so the log matches the details page and the API exactly (SC-003/SC-004 parity). | Keeping the per-ingredient ledger and aggregating in Python (loads every ingredient's recent movements, more code, and the per-ingredient `LIMIT 20` cap no longer fits a global view); adding a new read endpoint (forbidden by spec — no new read APIs). |
| Bounding the log to the most recent 200 movements (a deviation from the spec's "every movement") | The performance seed creates ~55,000 movements; rendering all in one page would break the inherited p95 ≤ 500 ms gate and emit a multi-MB document. 200 matches the API's existing `MAX_MOVEMENT_LIMIT`; older movements stay reachable via the per-ingredient details pages (already paged at 50/page). | Rendering every movement (breaks the 500 ms gate at seed scale, multi-MB page); adding pagination to the global log (explicitly out of scope in the spec). |

No other violations.
