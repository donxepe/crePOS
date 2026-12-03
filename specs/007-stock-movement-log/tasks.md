# Tasks: Stock Movement Log

**Input**: Design documents from `specs/007-stock-movement-log/`

**Prerequisites**: plan.md (required), spec.md (required for user stories), research.md, data-model.md, contracts/pages.md, quickstart.md

**Tests**: INCLUDED — constitution Principle II (Test-First, NON-NEGOTIABLE) requires a failing integration check before every visible behavior lands. Tests are integration-level (`tests/integration/test_stock_overview.py`) per Principle III.

**Organization**: Tasks are grouped by user story to enable independent implementation and testing of each story. US1 and US2 are both P1; they share `tests/integration/test_stock_overview.py` and `src/app/ui/templates/stock.html`, so their tasks run sequentially within the file, not in parallel.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies)
- **[Story]**: Which user story this task belongs to (US1, US2, US3)
- Exact file paths included in every task

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Confirm the baseline is green and record the SC-003 height baseline BEFORE any edit (quickstart.md "SC-003 baseline").

- [X] T001 Run `mise sync`, then `python -m pytest -q tests/integration/test_stock_overview.py` to confirm the current suite is green, and record `/stock`'s rendered document height at the performance-suite seed scale as the SC-003 baseline (quickstart.md)

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Migrate the shared test scaffolding so both stories' new assertions can land on a clean base. This is the clean-cutover half of Principle IV: the old assertions pin markup FR-004/FR-006 remove, so they must go before the new tests are written.

**⚠️ CRITICAL**: No user story work can begin until this phase is complete.

- [X] T002 In `tests/integration/test_stock_overview.py`, replace the per-panel helpers `_items()` (line ~215) and `_history()` (line ~220) with a single parser that reads the one global `ol.history` inside the movement-log `<details>` section, and delete the tests that pin the removed per-ingredient history markup: `test_the_printed_history_sums_to_the_balance_on_the_page` (sums no longer hold under the global 200-cap), `test_history_is_open_only_for_items_below_its_minimum` (no per-item panels remain), `test_a_long_ledger_is_shown_with_its_older_rows_linked_not_dropped` (rewritten as the US1 200-cap test), and the item-head link assertion (line ~670, converted to the US2 `td.name` test)

**Checkpoint**: Suite scaffolding targets the new markup; remaining suite passes except (for now) nothing new is asserted yet.

---

## Phase 3: User Story 1 — Read recent stock movements in one chronological log (Priority: P1) 🎯 MVP

**Goal**: Replace the per-ingredient "Movement history" section with a single collapsed-by-default "Movement log" — the most recent 200 movements across all ingredients, newest-first, each entry naming its ingredient (FR-001..FR-004, FR-008..FR-010).

**Independent Test**: seed several ingredients with movements of mixed types; render `/stock`; verify the single log prints the most recent 200 exactly once in strictly newest-first order with correct ingredient, type, signed quantity + unit, cost or "no price recorded", user, timestamp, and source reference when present; verify `<details>` has no `open` attribute; verify no per-ingredient panels remain; verify the empty state with zero movements.

### Tests for User Story 1 ⚠️ (write FIRST, must FAIL against current code)

- [x] T003 [US1] Add failing integration tests to `tests/integration/test_stock_overview.py`: (a) global log renders movements across several ingredients exactly once in strictly newest-first `id DESC` order, each entry showing ingredient name (as a link to `/ingredients/{id}`), type, signed quantity with unit, unit cost or "no price recorded" when `price_unknown`, user display name, timestamp, and `span.movement-ref` only when `source_ref` exists; (b) the log `<details>` carries NO `open` attribute (FR-002 collapsed by default); (c) a kitchen with zero movements renders a clear empty state naming the first action (record a receipt, waste, or correction) — FR-008; (d) 200-cap: seed >200 movements, assert exactly the newest 200 print and the oldest is still reachable via its ingredient's details page (research R1). Run `python -m pytest -q tests/integration/test_stock_overview.py` and confirm these FAIL against current code

### Implementation for User Story 1

- [x] T004 [P] [US1] Add `global_movements(session, limit=200) -> list[dict]` next to `movements_for` in `src/app/services/stock.py`: one `select` of plain columns (not ORM entities) — `StockMovement.id, type, quantity_signed, Ingredient.unit_of_measure, Ingredient.display_unit, Ingredient.name, StockMovement.unit_cost_cents, User.id, User.login_name, User.display_name, StockMovement.created_at, StockMovement.source_ref, StockMovement.price_unknown` — `JOIN Ingredient ON Ingredient.id = StockMovement.ingredient_id JOIN User ON User.id = StockMovement.user_id ORDER BY StockMovement.id DESC LIMIT limit`; format each row with the existing `movement_fields(...)` (UNCHANGED — shared by API and details page), then add `name` and `ingredient_id` to the row dict (research R2/R3)
- [x] T005 [US1] In `src/app/ui/stock.py`: import and call `global_movements()` and pass a single `movements` list to the `stock_overview` render; delete the now-dead `ledger()`, `_recent_movements()`, `LEDGER_COLUMNS`, `RECENT_MOVEMENTS`, `LEDGER_BATCH` and the unused `union_all` import (research R5 — verified no callers outside this file)
- [x] T006 [P] [US1] In `src/app/ui/templates/stock.html`: delete the entire "Movement history" section (`<h2>` at line ~183, the per-ingredient `<article class="item" data-ingredient-id=...>` panels, their `<details>`/`<summary>` blocks, and the "…and N older movements" links at line ~210) with no compatibility path; add one `<h2>Movement log</h2>` + `<details>` (NO `open` attribute) containing `ol.history` of `li.movement[data-movement-id][data-type]` rows, each with `span.movement-item` as `<a class="movement-item" href="/ingredients/{{ move.ingredient_id }}">{{ move.name }}</a>` (research R6), `span.movement-type`, `span.movement-quantity` (signed, with display unit), `span.movement-cost` (or "no price recorded"), `span.movement-user`, `time.movement-time`, and `span.movement-ref` rendered only when `move.source_ref` is present; when `movements` is empty render the empty state naming the first action, matching the existing empty-state convention (e.g. the no-ingredients state)
- [x] T007 [US1] Update the markup-contract comment in the header docstring of `src/app/ui/templates/stock.html` (lines ~24–33) to document the new global log (`<details>` collapsed by default, single `ol.history`, ingredient link) in place of the `article.item[data-ingredient-id]` / per-item `<details open>` wording

**Checkpoint**: `python -m pytest -q tests/integration/test_stock_overview.py` green — US1 works independently: the log is the single history surface, collapsed by default, bounded at 200.

---

## Phase 4: User Story 2 — Reach an ingredient's details page from the stock table (Priority: P1)

**Goal**: Each ingredient row's name in the balance table is exactly one link to `/ingredients/{id}` (FR-005, FR-006). The live contract (003 §4) already documents this; the code is brought into line (research R4).

**Independent Test**: on `/stock`, every `tr.stock-row`'s `td.name` contains exactly one `<a href="/ingredients/{id}">` naming that ingredient; the removed history section contains no such links (it is gone entirely); following one link renders that ingredient's details page (name, balance, full ledger).

### Tests for User Story 2 ⚠️ (write FIRST, must FAIL against current code)

- [x] T008 [US2] Add a failing integration test to `tests/integration/test_stock_overview.py` (converting the deleted item-head assertion): for every `tr.stock-row`, `td.name` wraps the ingredient name in exactly one `<a href="/ingredients/{id}">` with the stored name as its text; follow one link and assert the details page renders that ingredient's name, balance, and ledger. Run the file and confirm it FAILS

### Implementation for User Story 2

- [x] T009 [US2] In `src/app/ui/templates/stock.html` (line ~104), wrap `{{ row.name }}` inside `<td data-label="Ingredient" class="name">` as `<a href="/ingredients/{{ row.id }}">{{ row.name }}</a>` — exactly one link per row, no other markup changes to the table (research R4; FR-007 forbids touching the other columns)

**Checkpoint**: `python -m pytest -q tests/integration/test_stock_overview.py tests/integration/test_ingredient_details_ui.py` green — every ingredient is one click from its details page.

---

## Phase 5: User Story 3 — Keep the stock overview clean and no heavier (Priority: P3)

**Goal**: The overview's default view is unchanged: balance table, filter controls, and the entry/minimum cards intact; the log collapsed by default adds no visible length; all dead code from the cutover is deleted (FR-007, Principle I).

**Independent Test**: with the log collapsed (default), the rendered layout is the balance table + filter + cards; table columns (ingredient, on hand, minimum, status), low-stock badges, filter controls, and the movement-entry/minimum cards render exactly as before; expanding reveals the movement list; `/stock` height ≤ the T001 baseline.

### Tests for User Story 3

- [x] T010 [US3] Extend `tests/integration/test_stock_overview.py` with regression assertions pinning FR-007: the balance-table columns (ingredient, on hand, minimum, status), low-stock badges, the `#stock-filter` filter control, and the movement-entry / minimum cards are unchanged; the movement-log `<details>` has no `open` attribute while its `ol.history` is present in the markup (revealed on expand, hidden when collapsed)

### Implementation for User Story 3

- [x] T011 [US3] Dead-code removal per research R5: in `src/app/ui/static/app.js` delete the `article.item[data-ingredient-id]` selectors from `unitOf` (line ~181), `highlightSelector` (lines ~688–697), and `applyStockVisibility` (line ~779) — keep every `tr.stock-row`/`tr.balance-row` selector — and update the header docstring (line ~62) that documents `article.item`; in `src/app/ui/static/app.css` delete the now-dead rules `.item` (line ~366), `.item h3` (line ~284), `.item h3 .balance` (line ~384), and `.badge.older` (line ~415) after confirming no template or JS still references them (verified: `stock.html` was the only template use)
- [X] T012 [US3] Re-measure `/stock`'s rendered document height at the same seed scale as T001 and confirm it is ≤ the recorded SC-003 baseline (quickstart.md)

**Checkpoint**: All three user stories independently functional; overview visually unchanged with the log collapsed.

---

## Phase 6: Polish & Cross-Cutting Concerns

- [x] T013 [P] Merge the entries in `specs/007-stock-movement-log/contracts/pages.md` into the live contract `specs/003-responsive-ui/contracts/pages.md` §4: replace the `article.item[data-ingredient-id]` stock row with the new collapsed global-log row, and confirm the `td.name` row matches the shipped code (Principle IV — contract updated alongside the code)
- [x] T014 [P] Documentation (Principle V Definition of Done): add a changelog entry to `docs/changelog.md` describing the movement log and the table links; rewrite the per-item history prose in `docs/user-guide.md` (the "Under each form the page prints that item's history…" passage around lines 214–254 and the `/stock` descriptions at lines ~76/141) to describe the collapsed global movement log and the ingredient-name links
- [x] T015 Run the quickstart validation set in order: `mise run lint`, `python -m pytest -q tests/contract/test_stock_contract.py tests/integration/test_stock_flow.py`, `python -m pytest -q tests/integration/test_performance.py` (FR-010 inherited gate, ~55k-movement seed), then `python -m pytest -q tests` full suite last, once
- [x] T016 Manual walkthrough of `specs/007-stock-movement-log/quickstart.md` in a browser: expand/collapse the log, verify entry fields, follow a row link to the details page, check the empty state and the 200 cap

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: No dependencies — start immediately (baseline height MUST be recorded before edits)
- **Foundational (Phase 2)**: Depends on Setup — BLOCKS all user stories (shared test-file scaffolding migration)
- **User Stories (Phase 3+)**: All depend on Foundational
- **Polish (Phase 6)**: Depends on all delivered stories

### User Story Dependencies

- **US1 (P1)**: After Foundational. Owns the log render, the service helper, the template section swap, and the route change.
- **US2 (P1)**: After Foundational; its template edit (`td.name` link) is a one-line change independent of US1's section swap, but both edit `stock.html` and `test_stock_overview.py`, so run US2 after US1 when one agent works both.
- **US3 (P3)**: After US1 and US2 — its dead-code removal (T011) requires the history section gone (US1) and the JS/CSS hooks obsolete; its height check (T012) requires the final markup.

### Within Each User Story

- Tests MUST be written and FAIL before implementation (Principle II)
- Service helper (T004) before route wiring (T005); template (T006) needs the route's `movements` contract from the plan
- Story complete before moving to next priority

### Parallel Opportunities

- T004 (services/stock.py) ∥ T006 (templates/stock.html) — different files, shared contract fixed by the plan
- T013 (003 contract) ∥ T014 (docs) — different files
- All other tasks serialize on shared files (`test_stock_overview.py`, `stock.html`)

---

## Parallel Example: User Story 1

```bash
# After T003 (failing tests) lands, launch together:
Task: "Add global_movements() in src/app/services/stock.py"          # T004
Task: "Swap history section for collapsed Movement log in src/app/ui/templates/stock.html"  # T006
# Then sequentially (same files):
Task: "Wire movements through create_stock_router() in src/app/ui/stock.py"  # T005
Task: "Update stock.html header docstring"                                     # T007
```

---

## Implementation Strategy

### MVP First (User Story 1 Only)

1. Complete Phase 1: Setup (record SC-003 baseline)
2. Complete Phase 2: Foundational (test scaffolding cutover)
3. Complete Phase 3: User Story 1
4. **STOP and VALIDATE**: `python -m pytest -q tests/integration/test_stock_overview.py` green; expand the log in a browser and read it
5. Deploy/demo if ready — the core value (one true log, history section gone) ships here

### Incremental Delivery

1. Setup + Foundational → scaffolding ready
2. US1 → global log green → deploy (MVP!)
3. US2 → row links green → deploy
4. US3 → dead code gone, height ≤ baseline → deploy
5. Polish → contract merged, docs updated, full suite + lint + performance gate green

---

## Notes

- [P] tasks = different files, no dependencies; everything else serializes on `test_stock_overview.py` / `stock.html`
- Verify tests fail before implementing (Principle II is non-negotiable)
- Commit after each story checkpoint
- FR-009: this feature adds NO write path — do not touch the POST routes or `movements_for`
- The details page (`ingredient.html`) is out of scope; its pre-existing contract discrepancy (`article.item` wording) is NOT fixed here (contracts/pages.md note)

## Phase 7: Convergence

- [X] T017 Update the docstrings that still describe the removed per-ingredient history: the module docstring of `src/app/ui/stock.py` (the feature-003 passage "history opens only for items below minimum (research R6)") and the `movement_fields` docstring of `src/app/services/stock.py` (which calls the stock page's read "the stock page's ledger") to describe the single collapsed global movement log per Constitution IV (partial)
