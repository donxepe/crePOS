# Implementation Plan: Ingredient Details Page (Movement Ledger & Display Unit)

**Branch**: `006-ingredient-details-page` | **Date**: 2026-11-30 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `/specs/006-ingredient-details-page/spec.md`

## Summary

Add one HTML page per ingredient — `GET /ingredients/{id}` — modeled on the recipe
pages: name, current stored balance, and that ingredient's complete movement ledger
newest-first, paged through the existing cursor-paged movements query (`before=` +
fixed page size). The display-unit form moves out of every `/stock` row onto this
page as its sole home, posting to the existing `PATCH /api/ingredients/{id}` with the
same field name (`display_unit`). Unknown identifiers get the shared unknown-item
page. `/stock` keeps every shipped behavior (R6 history panels, FR-012
confirmation, raw-ledger link) — only the per-row display form is removed and a
details-page link is added to each row. No new tables, no new endpoints, one modest
service-level extraction of the shared paging query so API and page print identical
figures (SC-003 lineage).

## Technical Context

**Language/Version**: Python 3.13.18 (pinned in `mise.toml`)

**Primary Dependencies**: FastAPI (uvicorn), SQLAlchemy 2.x, Jinja2, Pydantic v2; tests via pytest + TestClient

**Storage**: SQLite single file (`kitchen.db`), WAL mode. **No schema change in this feature.**

**Testing**: pytest; TDD per constitution Principle II — new integration tests in `tests/integration/test_ingredient_details_ui.py` before implementation; existing `/stock` suite (`test_stock_overview.py`) pins what must not change.

**Target Platform**: server-rendered web app on localhost (uvicorn); browser clients, including phone width (feature 003 acceptance still applies)

**Project Type**: web-service, single repo — `src/app` (api/, ui/, services/, models/)

**Performance Goals**: inherited gate p95 ≤ 500 ms at ten concurrent staff sessions, extended to the new route in `tests/integration/test_performance.py`; `/stock` vertical height at ~200 seeded ingredients ≤ pre-change baseline (SC-002)

**Constraints**: no inline `<style>`/`<script>`; one stylesheet (`app.css`) + one deferred script (`app.js`); forms post directly to existing API endpoints (INV-1, no page-only write route); the page never displays a figure it computed itself (FR-003/SC-002)

**Scale/Scope**: catalog ceiling ~200 ingredients; hundreds of movements per ingredient; one new page, one relocated form, two additive service helpers

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Gate | Status | Basis |
|------|--------|-------|
| Principle I — Clarity/YAGNI | PASS | Additive page on the proven in-house recipe-page pattern; Out of Scope list enforced; the only non-additive code is one shared paging helper justified below (Complexity Tracking). No dead code survives: `display-toggle` wiring removed with its last call site. |
| Principle II — Test-First | PASS | New behaviors (page render, paging, unknown-id page, display-unit relocation/refusal, /stock row link) get failing integration checks before implementation; every bug fix carries a regression test. Existing 25-test `/stock` suite pins R6/FR-012. |
| Principle III — Meaningful Integration Coverage | PASS | Flows seed → render → page through ledger → save display unit → re-render against the same endpoints staff use in production; deterministic, isolated (tmp db per test), full-suite-safe. |
| Principle IV — Clean Cutover | PASS | FR-004 relocation migrates every template block, JS handler, CSS hook and test assertion in one change; no shim; `contracts/pages.md` updated alongside the code. |
| Performance gate (FR-010) | PASS (carried) | Inherited via the existing performance suite + new burst test for `GET /ingredients/{id}`; no performance engineering added. |

**Gates evaluated post-Phase-1 design**: all still PASS — Phase 1 introduced no new
storage, endpoint, or framework surface beyond what is recorded above and in
Complexity Tracking.

## Project Structure

### Documentation (this feature)

```text
specs/006-ingredient-details-page/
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
├── api/ingredients.py            # movement_history delegates to the shared service query (behavior unchanged)
├── services/stock.py             # + get_ingredient_row(), + movements_for() — the two additive helpers
└── ui/
    ├── stock.py                  # create_stock_router(): + GET /ingredients/{id} page route (R2 cursor param)
    ├── static/app.js             # − dead .display-toggle wiring; nothing else
    └── templates/
        ├── stock.html            # − per-row display form block; + one <a> to /ingredients/{id} in the row head
        ├── ingredient.html       # NEW: the details page (shell via base.html, ledger, display form)
        └── ingredient_unknown.html  # NEW: sibling of recipe_unknown.html

tests/integration/
├── test_ingredient_details_ui.py   # NEW: US1/US2/US3 acceptance checks (test-first)
├── test_stock_overview.py          # migrated display-form hooks; row-link assertion; everything else untouched
└── test_performance.py             # + GET /ingredients/{id} under the p95 ≤ 500 ms gate
```

**Structure Decision**: single existing web app — no new modules. The page route
joins `create_stock_router()` in `src/app/ui/stock.py`, which already owns the
ingredient rows, the ledger data and the `DISPLAY_UNITS` context; a dedicated
`ui/ingredients.py` for one route would be an extra surface (research R1).

## Complexity Tracking

| Violation | Why Needed | Simpler Alternative Rejected Because |
|-----------|------------|-------------------------------------|
| Extracting `movements_for()` into `services/stock.py` and refactoring the API route to call it (non-additive touch on shipped code) | SC-003: every ledger row MUST match what other surfaces print for the same movement; duplicating the ORM query in the UI route would let two shapes diverge. Spec assumption explicitly permits "exactly one modest addition". | Copying the query into `ui/stock.py` (divergence risk, second copy of cursor logic); adding a new read endpoint (forbidden by spec — no new read APIs). |

No other violations. `get_ingredient_row()` is additive only.
