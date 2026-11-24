---

description: "Task list for Dark Kitchen Management (feature 001)"
---

# Tasks: Dark Kitchen Management

**Input**: Design documents from `/specs/001-dark-kitchen-management/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/http-api.md, quickstart.md

**Tests**: REQUIRED. The crePOS constitution (v1.1.0) makes Principle II *Test-First (NON-NEGOTIABLE)* and Principle III *Meaningful Integration Coverage* binding, so every story below has failing tests written before its implementation. `mise run test` (pytest: unit + integration + contract) and `mise run lint` (ruff) are the merge gate (Principle V).

**Organization**: Tasks are grouped by user story so each story is independently implementable and independently testable. Within a story: tests → models → services → endpoints → UI.

**Format**: `[ID] [P?] [Story] Description with file path`
- **[P]** = parallelizable (different files, no dependency on an incomplete task)
- **[USn]** = user story from spec.md (US1 stock, US2 recipes, US3 production, US4 costs/margins)

**Numeric rules to quote into code (research R3 / data-model INV-6)**: integers at rest — money in cents, quantities in minor units (`UNIT_SCALE`: kg = 1_000_000 mg, L = 1_000 mL, pieces = 1); `quantity_used = ceil(quantity_per_batch × plates ÷ plates_per_batch)`; `line_cost_cents = round_half_up(unit_cost_cents × quantity ÷ UNIT_SCALE)`; totals sum already-rounded line values; no floats anywhere in persistence.

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Repo skeleton, pinned tooling, CI gate

- [X] T001 Create the package skeleton per plan.md Project Structure: `src/app/`, `src/app/models/`, `src/app/services/`, `src/app/api/`, `src/app/ui/templates/`, `tests/unit/`, `tests/integration/`, `tests/contract/` (no stub modules beyond `__init__.py`)
- [X] T002 Pin runtime and dev dependencies with exact `==` versions in `requirements.txt`: fastapi, sqlalchemy, jinja2, pydantic, httpx (integration client), pytest, ruff — installed only via `mise run install`; each is justified in research R1/R2 (runtime) and R9 (dev tooling) and plan.md, per the constitution's dependency rule
- [X] T003 [P] Add `ruff.toml` at the repo root with `target-version = "py313"` so `mise run lint` (`ruff check src tests`) covers both trees with the mise-pinned interpreter
- [X] T004 [P] Add `.github/workflows/ci.yml` PR gate that runs `mise install`, then `mise run test` and `mise run lint` — the same pinned Python and repo-root `.venv` as local development (constitution Tooling & Environment; no divergence allowed)

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Numeric core, schema, auth, app factory, CLI — shared by every story

**⚠️ CRITICAL**: No user story work may start before this phase is complete.

- [X] T005 [P] Write failing unit tests for the numeric core in `tests/unit/test_units.py`: `UNIT_SCALE` mapping (kg → 1_000_000, L → 1_000, pieces → 1); `ceil_quantity(100000, 1, 3) == 33334`; `round_half_up(60 * 33334, 1_000_000) == 2`; totals sum already-rounded line values; no float appears in any result (research R3)
- [X] T006 [P] Write the failing contract-test harness `tests/contract/test_conformance.py`: every non-2xx body matches `{"error": {"code", "message", "details"}}` with codes `VALIDATION_ERROR` (400), `MISSING_PRICE` (400), `UNAUTHORIZED` (401), `NOT_FOUND` (404), `INSUFFICIENT_STOCK` (409); quantities render as 3 dp decimal strings, money as 2 dp, times as ISO-8601 with offset (contracts/http-api.md)
- [X] T007 Implement `src/app/units.py`: `UNIT_SCALE`, `to_minor(value, unit)`, `ceil_quantity(quantity_per_batch, plates, plates_per_batch)`, `round_half_up(numerator, scale)` using `Decimal` + `ROUND_HALF_UP` (Principle I: one tiny module, no abstraction layers)
- [X] T008 Implement `src/app/db.py`: SQLite engine over one file, `PRAGMA journal_mode=WAL`, `busy_timeout` of 5000 ms, session factory, and a `begin_immediate()` context manager issuing `BEGIN IMMEDIATE` for the stock mutation path (research R5)
- [x] T009 [P] Create models `src/app/models/ingredient.py`: `Ingredient` (`name` unique, `unit_of_measure` fixed for the ingredient's lifetime — "changing it would break movement history — no edit path exists in v1", `min_stock_quantity` quantity int, low-stock threshold ">= 0; editable"), `IngredientStock` (`ingredient_id` pk/fk, 1:1 with Ingredient, `quantity` quantity int "MUST be >= 0 at all times"), `IngredientPrice` (`ingredient_id` fk, `unit_cost_cents` int ">= 0; cost per one full unit of measure", `effective_from` timestamptz; append-only, INV-2)
- [x] T010 [P] Create models `src/app/models/user.py`: `User` (`login_name` unique — "attribution key for all writes", `display_name`, `password_hash` from stdlib `hashlib.pbkdf2_hmac` with a random per-user salt — no new dependency, research R7, `created_at`)
- [x] T011 [P] Create models `src/app/models/movement.py`: `StockMovement` (`ingredient_id` fk, `type` enum `RECEIPT` (+) / `PRODUCTION_USAGE` (−) / `WASTE` (−, "reason required: e.g. expired/spilled") / `CORRECTION` (±), `quantity_signed` signed quantity int, `unit_cost_cents` int with `0` only when `price_unknown`, `price_unknown` bool, `user_id` fk → User, `created_at`, `source_ref` text nullable), ordered by `id` for history views
- [x] T012 Implement `src/app/auth.py`: session login setting an `HttpOnly`, `SameSite=Lax`, `Secure`-behind-TLS cookie, 12 h inactivity expiry, `current_user` dependency, and the Origin guard — "Every state-changing request MUST carry an `Origin` matching the configured base URL; a mismatch returns `UNAUTHORIZED`" (research R7)
- [x] T013 Implement `src/app/main.py` app factory: read config (DB path, base URL, currency — "One currency, fixed at setup"), validate at startup and fail fast with an actionable message naming what failed, where, and how to fix it (constitution Quality Standards); mount auth, API routers, Jinja UI; register the shared error handler from T006
- [x] T014 Implement `src/app/cli.py` entry point (`python -m app.cli`, invoked as `mise run crepos …`): `init` (create schema + admin user, `--db kitchen.db`), `seed-demo` (the quickstart table: Flour 10.000 kg @ 0.60 min 2.0; Milk 4.000 L @ 0.90 min 1.0; Butter 2.000 kg @ 5.00 min 1.5; Sugar 1.000 kg @ 0.80 min 0.5; recipe Crêpe Classique, batch 20 plates, selling 3.00/plate, lines flour 1.000 / milk 0.400 L / butter 0.200 / sugar 0.100), `serve`
- [x] T015 [P] Write failing integration auth tests `tests/integration/test_auth.py`: unauthenticated API call → 401; `POST /auth/login` sets the cookie and `GET /auth/me` returns `{user: {id, login_name, display_name}}`; `POST /auth/logout` → 204; a state-changing request with a mismatched Origin → 401 (contracts conformance #6)

**Checkpoint**: Schema, numeric core, auth, and CLI exist; every story can be exercised against a seeded database.

---

## Phase 3: User Story 1 — Track Stock Levels (Priority: P1) 🎯 MVP

**Goal**: Record receipts, waste, and corrections; show current balances and low-stock flags; keep a movement history that reconciles exactly with the balance.

**Independent Test**: Record a 10 kg receipt of flour, deduct 2 kg of usage, and verify the displayed balance reads 8.000 with both movements in the item's history (spec US1 independent test; quickstart Scenarios A and D).

### Tests for User Story 1 (write first — must fail) ⚠️

- [x] T016 [P] [US1] Unit tests `tests/unit/test_stock.py`: `apply_movement` validates `balance + delta >= 0` before commit (INV-4, "stock can never display negative quantities"); every mutation writes the movement and the balance in one transaction (INV-1); the first receipt of an ingredient with no price row records its first `IngredientPrice` row from the receipt's `unit_cost` and "Later receipts only append price rows when the cost differs"; a `CORRECTION` with negative `delta` succeeds while the balance stays `>= 0` and raises `VALIDATION_ERROR` when it would not; `WASTE` requires a reason (data-model.md)
- [x] T017 [P] [US1] Contract tests `tests/contract/test_stock_contract.py`: `GET /api/ingredients?low_stock=all` returns exactly `{id, name, unit_of_measure, quantity, min_stock_quantity, is_low_stock}` and reconciles per ingredient `quantity == initial + Σ quantity_signed` (conformance #2); `PATCH /api/ingredients/{id}` accepts only a subset of `{name, min_stock_quantity}` and rejects `unit_of_measure` with `VALIDATION_ERROR`; `POST /api/ingredients/{id}/receipts` validates "quantity > 0, unit_cost >= 0"
- [x] T018 [P] [US1] Integration tests `tests/integration/test_stock_flow.py`: seed → 10.000 kg flour receipt → balance `"10.000"`, one `RECEIPT` movement attributed to the logged-in user with a timestamp; butter waste of 0.500 (reason `"expired"`) against min 1.5 → `is_low_stock: true`; waste appears in summaries separately from production usage (Scenario D, FR-004, FR-003)

### Implementation for User Story 1

- [x] T019 [US1] Implement the single stock mutation path `apply_movement` in `src/app/services/stock.py` (depends on T007–T011): `BEGIN IMMEDIATE` transaction writing `StockMovement` + updating `IngredientStock`, snapshotting the `unit_cost_cents` in force at entry time and setting `price_unknown = true` when no `IngredientPrice` row exists ("possible only for waste/correction — recipe lines are blocked by FR-014"), rejecting any movement that would make the balance negative (research R5, INV-1, INV-4, INV-5)
- [x] T020 [US1] Implement `src/app/api/ingredients.py`: `POST /api/ingredients` (creates a balance row at 0), `PATCH /api/ingredients/{id}`, `GET /api/ingredients?low_stock=true|false|all` computing `is_low_stock` from "quantity falls below its minimum level" with no manual calculation or filtering by the caller (FR-001, FR-004)
- [x] T021 [US1] Implement movement endpoints in `src/app/api/ingredients.py`: `POST /api/ingredients/{id}/receipts`, `POST /api/ingredients/{id}/waste`, `POST /api/ingredients/{id}/corrections`, all routed through `apply_movement` (T019) (FR-002, FR-003)
- [x] T022 [US1] Implement `GET /api/ingredients/{id}/movements?before=<cursor>&limit=` in `src/app/api/ingredients.py`: newest-first rows `{id, type, quantity_signed, unit_cost, user, created_at, source_ref}` — "a complete history of movements whose sum reconciles exactly with the current quantity" (FR-005)
- [x] T023 [US1] Implement the stock overview page `src/app/ui/templates/stock.html` plus its route in `src/app/ui/` (or `src/app/main.py`): balance, unit, min level, low-stock badge visible at a glance (SC-001: "under 10 seconds, without manual arithmetic")
- [x] T024 [US1] Implement receipt / waste / correction entry forms in `src/app/ui/templates/stock.html` posting to the T021 endpoints, showing the stored exact quantity and the user/timestamp of each recorded movement ("history is never silently rewritten")

**Checkpoint**: US1 works end to end via API and UI; balances reconcile to the movement sum (SC-002). This is the shippable MVP.

---

## Phase 4: User Story 2 — Manage Recipes (Priority: P2)

**Goal**: Versioned recipes of ingredient lines per batch plus plate yield, with requirement projections that match exactly what production will deduct.

**Independent Test**: Create a crepe recipe with 5 ingredients and `plates_per_batch = 20`, request requirements for 3 batches, and verify each ingredient amount equals the per-batch quantity × 3 (spec US2 independent test). Depends on Foundational only (ingredients + prices exist as fixtures).

### Tests for User Story 2 (write first — must fail) ⚠️

- [x] T025 [P] [US2] Unit tests `tests/unit/test_recipes.py`: every save appends a new `RecipeVersion` and repoints `Recipe.current_version_id`, `version` "strictly increases per recipe", 1-based; "a version without lines is invalid"; duplicate ingredient lines rejected at input; a line whose ingredient has no `IngredientPrice` row raises `MISSING_PRICE` naming that ingredient (INV-3, INV-7, FR-014); `plates_per_batch >= 1` and `quantity_per_batch > 0` enforced
- [x] T026 [P] [US2] Contract tests `tests/contract/test_recipes_contract.py`: `POST /api/recipes/{id}/requirements` with `{plates}` returns `{plates, batches, required: [{ingredient_id, quantity}], estimated_cost}` where each `quantity` uses the same round-up rule as production deduction, "so the projection equals what logging will actually take" (conformance #4, INV-6); `GET /api/recipes/{id}/versions` returns per-version `cost_per_batch`/`cost_per_plate` "computed from the price in force at `created_at` (not today's price)"; a recipe save rejected with `MISSING_PRICE` leaves zero observable state change (conformance #3)

### Implementation for User Story 2

- [x] T027 [P] [US2] Create models `src/app/models/recipe.py`: `Recipe` (`name` unique, `current_version_id` fk → RecipeVersion), `RecipeVersion` (`recipe_id` fk, `version` int 1-based strictly increasing, `plates_per_batch` int ">= 1", `selling_price_cents` int ">= 0, per plate", `created_at`), `RecipeLine` (`recipe_version_id` fk, `ingredient_id` fk "must reference an existing ingredient", `quantity_per_batch` quantity int "> 0, in the ingredient's unit of measure") — no update or delete path exists on versions/lines (INV-3)
- [x] T028 [US2] Implement `src/app/services/recipes.py`: `save_version(...)` (validate lines non-empty, reject duplicate ingredient lines, reject lines whose ingredient lacks a price by name, append version + lines, repoint current version) and `requirements(recipe_version, plates)` using `ceil_quantity` from T007 (FR-006, FR-007, FR-008, FR-014)
- [x] T029 [US2] Implement `src/app/api/recipes.py`: `GET /api/recipes` (headers + current-version summary with `cost_per_batch`, `cost_per_plate`, `margin` at prices in force now), `POST /api/recipes` → 201 at version 1, `PUT /api/recipes/{id}` → 201 `{recipe_id, version: N+1}` ("any save creates a new version"), `GET /api/recipes/{id}/versions`, `POST /api/recipes/{id}/requirements`
- [x] T030 [US2] Implement the recipe editor and history views `src/app/ui/templates/recipes.html` + routes: dish name, plates per batch, selling price, ingredient lines; editing quantities creates a new version and the UI shows which version is current (SC-004: a new dish is added by data entry alone, "no developer contact")

**Checkpoint**: Recipes exist as immutable versions with requirement projections; US1 stock data untouched by this story.

---

## Phase 5: User Story 3 — Log Production That Automatically Deducts Stock (Priority: P3)

**Goal**: Log N plates of a dish; the system deducts exact rounded-up ingredient shares, snapshots costs at log time, and blocks whole entries on any shortfall.

**Independent Test**: With a known crepe recipe and current prices, log 30 plates (1.5 batches) and verify each ingredient balance decreases by its computed share and the entry's total cost matches a hand calculation (quickstart Scenario B: total 3.06, balances 8.500 / 3.400 / 1.700 / 0.850). Requires US2 (a recipe version to pin).

### Tests for User Story 3 (write first — must fail) ⚠️

- [x] T031 [P] [US3] Unit tests `tests/unit/test_production.py`: `quantity_used = ceil(quantity_per_batch × plates ÷ plates_per_batch)` in minor units — batch 3 plates / 0.100 kg flour / 1 plate → 33334 mg, "not 33333 — the third of a gram is never silently dropped" (INV-6); `line_cost_cents = round_half_up(unit_cost_cents × quantity_used ÷ UNIT_SCALE)`; `total_cost_cents` = sum of already-rounded line values; blocking rule V-1 "a ProductionEntry may be created only if, for every line, IngredientStock.quantity >= quantity_used", reporting every shortfall per ingredient (spec edge case: "each missing item named and its shortfall shown")
- [x] T032 [P] [US3] Contract tests `tests/contract/test_production_contract.py`: on shortage, `POST /api/production` → 409 with `code: "INSUFFICIENT_STOCK"` and `details` rows `{ingredient_id, name, available, required}`, and "A rejected POST /api/production leaves zero observable state change" — balances, movement count, and production entries all unchanged (conformance #3); the stored movement quantity equals the rounded-up value exactly (conformance #4); `POST /api/production` pins the recipe's current version and "the resulting entry pins that version"
- [x] T033 [P] [US3] Integration tests `tests/integration/test_production_flow.py`: Scenario B (30 plates of Crêpe Classique → 201, `total_cost "3.06"`, balances flour 8.500 / milk 3.400 / butter 1.700 / sugar 0.850); Scenario C (200 plates → 409 listing the flour shortfall "needs 10.000, has 8.500" and the others, balances then re-checked unchanged); Scenario H (1 plate of a 3-plate batch → flour balance drops by exactly 33334 mg, line cost `"0.02"`, movement history shows 33334 mg)

### Implementation for User Story 3

- [x] T034 [P] [US3] Create models `src/app/models/production.py`: `ProductionEntry` (`recipe_version_id` fk "the version in force at log time — never repointed", `plates` int ">= 1, may exceed one batch (fractional batches computed)", `user_id` fk, `created_at`, `total_cost_cents` int "sum of lines, from price snapshots at log time"), `ProductionLine` (`production_entry_id` + `ingredient_id` composite pk, `quantity_used` quantity int `ceil(...)` "rounds up, never truncates", `unit_cost_cents` int "snapshot at log time", `line_cost_cents` int)
- [x] T035 [US3] Implement `src/app/services/production.py`: `log_production(recipe_id, plates, user)` in one `BEGIN IMMEDIATE` transaction — resolve current recipe version, compute rounded-up line quantities, validate V-1 against `IngredientStock` raising `INSUFFICIENT_STOCK` with per-ingredient shortfalls before any write, then insert entry + lines + `StockMovement` rows (`type = PRODUCTION_USAGE`, `source_ref` = production entry id) through `apply_movement` from T019 (INV-1, INV-5, INV-6)
- [x] T036 [US3] Implement `src/app/api/production.py`: `POST /api/production` (`{recipe_id, plates}` → 201 entry with line costs and `total_cost`) and `GET /api/production?from&to` (newest-first entries) per contracts/http-api.md (FR-008, FR-003)
- [x] T037 [US3] Implement the production entry page `src/app/ui/templates/production.html` + routes: pick dish, enter plate count, and display the exact quantity taken per ingredient and total cost — "staff see what left stock, not a figure that quietly differs from it"; show the shortfall list on a 409

**Checkpoint**: Production logging keeps stock true without manual reconciliation (SC-002); old entries keep their pinned version and snapshot prices.

---

## Phase 6: User Story 4 — Manage Costs and See Margins (Priority: P4)

**Goal**: Effective-dated unit costs, per-plate cost and margin per recipe version, and period summaries that never drift.

**Independent Test**: Raise butter's unit cost by 10% (5.00 → 5.50) and verify the crepe recipe's per-plate cost and margin recompute in the same session, while earlier summaries and existing production entries keep the old price (quickstart Scenarios E and F). Requires US1 (balances/movements) and US2 (recipe versions); US3 supplies the production rows the summary aggregates.

### Tests for User Story 4 (write first — must fail) ⚠️

- [x] T038 [P] [US4] Unit tests `tests/unit/test_costing.py`: `cost_per_batch = Σ round_half_up(unit_cost_cents × quantity_per_batch ÷ UNIT_SCALE)`; `cost_per_plate = round_half_up(cost_per_batch ÷ plates_per_batch)`; `margin = selling_price_cents − cost_per_plate`, "negative is reported as such"; current price = "max(effective_from) per ingredient", historical price = "greatest `effective_from` at or before the computation instant" (INV-2: price rows never updated or deleted)
- [x] T039 [P] [US4] Contract tests `tests/contract/test_summaries_contract.py`: `GET /api/summaries/period?from&to` returns exactly `{production_cost_by_dish: [{dish, plates, cost}], waste: {quantity_by_item, total_value}, movement_totals: {received, produced, wasted, corrected}, ending_stock_value}`; "All figures from entry-time snapshots; price changes after `from` do not alter the result" (INV-5); waste quantity and value reported separately from production usage (FR-012)
- [x] T040 [P] [US4] Integration tests `tests/integration/test_costing_flow.py`: Scenario E — after `POST /api/ingredients/{butter}/prices` with `"5.50"`, `GET /api/recipes` shows Crêpe Classique batch cost `"2.14"`, per-plate `"0.11"`, margin `"2.89"`, while `GET /api/production` still reports the Scenario B entry at `"3.06"`; Scenario F — same-day summary: production cost by dish `"3.06"`, waste value `"2.50"`, ending stock value `"15.44"` (flour 8.500 kg @ 0.60 = 5.10, milk 3.400 L @ 0.90 = 3.06, butter 1.200 kg @ 5.50 = 6.60, sugar 0.850 kg @ 0.80 = 0.68)

### Implementation for User Story 4

- [x] T041 [P] [US4] Implement `src/app/services/costing.py`: `price_at(ingredient_id, instant)`, `version_cost(recipe_version_id, instant)` → batch cost, plate cost, margin — reading only stored rows, never mutating history (FR-009, FR-010, FR-011)
- [x] T042 [US4] Implement `src/app/api/prices.py`: `POST /api/ingredients/{id}/prices` (`{unit_cost, effective_from?}`, default now, append-only) and `GET /api/ingredients/{id}/prices` newest-first `{unit_cost, effective_from}` (FR-009, INV-2)
- [x] T043 [US4] Wire costing from T041 into `src/app/api/recipes.py` so `GET /api/recipes` and `GET /api/recipes/{id}/versions` return `cost_per_batch`, `cost_per_plate`, and `margin` — migrate the existing summary payload in the same change, no parallel legacy path (Principle IV, FR-010, FR-011)
- [x] T044 [US4] Implement `src/app/services/summaries.py`: period aggregation of production cost per dish, waste quantity and value, movement totals by type (received / produced / wasted / corrected), and ending stock value at current prices, all from entry-time snapshots (FR-012, INV-5)
- [x] T045 [US4] Implement `src/app/api/summaries.py`: `GET /api/summaries/period?from&to` returning the T044 payload (SC-005: 30-day summary "without any manual spreadsheet work")
- [x] T046 [US4] Implement the reports page `src/app/ui/templates/reports.html` + routes: per-dish cost/plate/margin table, period summary picker, current stock value; unpriced movements surfaced as unpriced rather than as a 0 value (data-model `price_unknown`)

**Checkpoint**: Cost and margin answers are computable from recorded prices alone; history is stable under price changes.

---

## Phase 7: Polish & Cross-Cutting Concerns

- [x] T047 [P] Add indexes in `src/app/db.py` / schema init: `stock_movement(ingredient_id, id)`, `ingredient_price(ingredient_id, effective_from)`, `production_entry(created_at)` — keeps FR-012 summaries fast over a year of history (research R8)
- [X] T048 [P] Add a latency test `tests/integration/test_performance.py` asserting stock overview, production logging, and the 30-day summary stay under 500 ms p95 across 10 concurrent sessions against a seeded fixture database (plan.md Performance Goals, research R8)
- [x] T049 Run every scenario A–H in `specs/001-dark-kitchen-management/quickstart.md` against a `seed-demo` database and verify the hand-computed figures (2.04 batch cost, 3.06 entry, 409 with unchanged balances, 2.14/0.11/2.89 margins, 15.44 stock value, 33334 mg residue)
- [x] T050 [P] Add the FR-014 regression test `tests/integration/test_missing_price.py`: create an ingredient with no price, `POST /api/recipes` naming it → 400 `MISSING_PRICE` naming that ingredient, and `GET /api/ingredients` shows its balance untouched (spec edge case "Ingredient without a price")
- [x] T051 [P] Update `docs/` with a user guide (stock, recipes, production, reports) and add the feature's changelog entry — required by the constitution's Definition of Done for user-visible changes
- [X] T052 Constitution compliance sweep over `src/app/` and `tests/`: confirm each FR-001…FR-014 is covered by at least one passing test, that no update/delete path exists for `IngredientPrice` (INV-2) or `RecipeVersion`/`RecipeLine` (INV-3), that all stock writes go through the single `apply_movement` path (INV-1), and that no dead code, shims, or unused config flags remain (Principles I, II, III, V) — FR-001's coverage is now cited in `test_the_ingredient_list_returns_exactly_the_contract_fields`; the only UPDATE/DELETE statements are `IngredientStock` in `apply_movement`; three unreferenced test symbols were removed

---

## Dependencies & Execution Order

### Phase Dependencies

- **Phase 1 (Setup)**: no dependencies
- **Phase 2 (Foundational)**: depends on Phase 1; **blocks all user stories** — numeric core, schema, auth, app factory, CLI
- **Phases 3–6 (User Stories)**: each depends on Phase 2 only, plus the story-level dependencies below
- **Phase 7 (Polish)**: depends on all stories being complete

### User Story Dependencies

- **US1 (P1)**: depends only on Phase 2. Independently testable (receipts, waste, corrections, low-stock, history reconciliation).
- **US2 (P2)**: depends only on Phase 2 (needs ingredients + price rows as fixtures). Independent of US1's mutation endpoints.
- **US3 (P3)**: needs US2 (a recipe version to pin) and Phase 2's `apply_movement`. Its tests seed balances directly rather than relying on US1's UI.
- **US4 (P4)**: needs US1 (balances/movements) and US2 (versions); US3 supplies the production rows the period summary aggregates. Costing code itself can be built from Phase 2 alone.
- **Shared file to watch**: `src/app/api/recipes.py` is created in US2 (T029) and modified in US4 (T043) — do not run those two tasks in parallel.

### Within Each User Story

- Tests (T016–T018, T025–T026, T031–T033, T038–T040) MUST be written first and fail before implementation (Principle II)
- Models → services → endpoints → UI
- Story complete and independently verified before the next priority starts

### Parallel Opportunities

- Phase 1: T003, T004 in parallel with T001/T002
- Phase 2: T005, T006 (tests) and T009, T010, T011 (separate model modules) in parallel; T007 before T019/T028/T035
- Per story: all test tasks marked [P] can run together; all model tasks marked [P] can run together
- After Phase 2: US1 and US2 can proceed in parallel (different files); US3 and US4 follow in priority order

### Parallel Example: User Story 1

```bash
# Tests first (T016, T017, T018 — different files, all fail against an empty implementation):
Task: "Unit tests tests/unit/test_stock.py"
Task: "Contract tests tests/contract/test_stock_contract.py"
Task: "Integration tests tests/integration/test_stock_flow.py"

# Then the mutation path, then endpoints and UI:
Task: "Implement apply_movement in src/app/services/stock.py"
Task: "Implement GET/POST/PATCH ingredient routes in src/app/api/ingredients.py"
Task: "Implement stock overview + forms in src/app/ui/templates/stock.html"
```

---

## Implementation Strategy

### MVP First (User Story 1 only)

1. Phase 1: Setup (T001–T004)
2. Phase 2: Foundational (T005–T015) — critical, blocks everything
3. Phase 3: User Story 1 (T016–T024)
4. **STOP and validate**: `mise run test` green, quickstart Scenario A and D pass, balances reconcile to movement sums (SC-002)
5. Ship: staff can record receipts, waste, and corrections and see low-stock items on one screen (SC-001, SC-006)

### Incremental Delivery

1. Setup + Foundational → foundation ready
2. US1 → independent test → **MVP** (trustworthy stock numbers)
3. US2 → recipes as versions with requirement projections
4. US3 → production logging with automatic deduction and shortfall blocking
5. US4 → prices, per-plate cost, margin, period summaries
6. Phase 7 → indexes, performance, quickstart scenarios A–H, docs/changelog, compliance sweep

### Parallel Team Strategy

- Team A: Phase 1 + Phase 2 (blocking)
- Then: A → US1 (stock), B → US2 (recipes)
- Then: C → US3 (production, needs B's versions), B → US4 (costing/summaries)
- Phase 7 shared

---

## Notes

- [P] = different files, no dependency on an incomplete task
- Tests are mandatory here (constitution Principle II/III), not optional
- Quote constraint text verbatim from data-model.md into code comments/tests: `quantity "MUST be >= 0 at all times"`, `unit_cost_cents ">= 0"`, `plates_per_batch >= 1`, `quantity_per_batch > 0`, reason required for `WASTE`
- Rounding is not a detail: consumption rounds **up**, money rounds **half-up**, totals sum already-rounded lines (INV-6)
- Commit after each task or logical group; every PR references this feature and is reviewed against the constitution (Principle V)

---

## Phase 8: Convergence

- [X] T053 Fix the failing performance gate: `tests/integration/test_performance.py::test_stock_overview_stays_under_500_ms_p95` reports p95 548 ms (limit 500 ms) for `GET /stock` under 10 concurrent sessions — investigate the stock overview path (`src/app/ui/stock.py` / templates) and bring it under the plan.md Performance Goals limit (partial, T048/plan: performance goal) — the ledger now reads printed columns in one compound SELECT instead of building an ORM entity per movement (standalone p95 420→303 ms); the full-suite tail was 13 generation-2 collections over pytest's ~780k live bookkeeping objects (up to ~470 ms each), so the harness freezes that heap before timing
