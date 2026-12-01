---
description: Task list for feature 006-ingredient-details-page
---

# Tasks: Ingredient Details Page

**Input**: Design documents from `specs/006-ingredient-details-page/`

**Prerequisites**: plan.md, spec.md, research.md (R1–R9), data-model.md, contracts/pages.md, quickstart.md

**Tests**: INCLUDED — constitution Principle II (Test-First, NON-NEGOTIABLE) requires a
failing test before every new observable behaviour. Test tasks are red-first: write the
test, prove the assertions against a throwaway stub, delete the stub, confirm the file
still fails for the missing implementation, then implement. The one exception is T003,
a pure refactor whose green-on-green proof is the unchanged existing suites (Principle IV).

**Organization**: Tasks are grouped by user story so each story can be implemented and
tested independently. Stories here are genuinely sequential: US2 moves its form onto the
page US1 creates, and US3's `/stock` suite runs against markup US2 has already changed.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies)
- **[Story]**: US1 details page, US2 display-unit relocation, US3 `/stock` row link + gates
- Paths are repository-relative; UI code lives under `src/app/ui/`, services under
  `src/app/services/`, tests under `tests/integration/`

## Path Conventions

Single web service (001 structure decision): one process, `src/app/ui/` for pages,
`src/app/services/` for shared query logic, `tests/integration/` for the HTTP-boundary
suite. No frontend tree; no new dependencies; no migration.

---

## Phase 1: Setup (Pre-Implementation Gates)

**Purpose**: The spec's assumptions that must hold before any implementation lands — an
owner sign-off on the HTML ledger surface, and the SC-002 height baseline captured
before `stock.html` is touched at all. No project initialization: the app, schema, seed
and test fixtures already exist (features 001/005).

- [x] T001 Confirm with the owner that they truly want an HTML full-ledger surface for live reconciliation before implementation starts (spec Assumption: "to be confirmed with the owner before implementation begins"); record the confirmation (name + date) at the top of `specs/006-ingredient-details-page/baseline.md`.
- [x] T002 [P] Capture the SC-002 baseline while `src/app/ui/templates/stock.html` is still unmodified: build the seeded kitchen at exactly the scale `tests/integration/test_performance.py` uses (its module seed — demo ingredients plus generated history, ~200 ingredients), sign in, render `/stock`, and record the document height of the rendered page together with the exact measurement method used; write both to `specs/006-ingredient-details-page/baseline.md`. T015 re-measures post-change with the identical seed and method.

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: The feature's one non-additive change — extracting the shared cursor-paged
movement ledger query out of the API route so page and API can never diverge (research
R1, Complexity Tracking). Done as a pure refactor, proven by untouched suites, before
any story code exists.

**⚠️ CRITICAL**: No user story work can begin until this phase is complete.

- [x] T003 Extract the cursor-paged movement ledger query from `movement_history` in `src/app/api/ingredients.py` into `movements_for(session, ingredient_id, *, before=None, limit=None) -> list[dict]` in `src/app/services/stock.py`: the same joined query (both relationships), `order_by(IngredientMovement.id.desc())`, optional `id < before` filter, optional `limit`; rows formatted by the same `movement_row` the POST routes already use. The endpoint becomes a thin caller. Request shape, error envelope (`VALIDATION_ERROR` on an invalid `before`), and every returned field stay byte-identical — proof: `tests/integration/test_stock_flow.py` and `tests/contract/test_stock_contract.py` pass untouched (pure refactor, green on green; red-first applies to the stories' new behaviour only).

**Checkpoint**: Shared ledger query exists in the service layer; API suites prove zero drift. User stories can proceed.

---

## Phase 3: User Story 1 - Read an Ingredient's Whole Ledger From a Page (Priority: P1) 🎯 MVP

**Goal**: An HTML page per ingredient: name as heading, stored balance printed verbatim,
the complete movement ledger newest-first paged at `DETAILS_PAGE_SIZE = 50` through the
existing cursor query (`?before=`), the shared unknown-item page for unknown ids, and the
empty-ledger state (FR-001–FR-003, FR-007, FR-009 edge case).

**Independent Test**: Seed an ingredient with > 50 movements; `GET /ingredients/{id}` renders name + stored balance + 50 rows and one "Load older movements" link to `?before=<last shown id>`; following it shows strictly older, non-overlapping rows until the end where no affordance remains; an unknown id gives the unknown-item page for HTML clients and a standard `404` `NOT_FOUND` envelope otherwise; an ingredient with zero movements renders the empty state.

### Tests for User Story 1 (red-first) ⚠️

- [x] T004 [US1] Write `tests/integration/test_ingredient_details_ui.py`, red-first per skill `crepos-red-first-test-task`: quote the pinned rules from contracts/pages.md §1 (`before` cursor rule, Accept negotiation), §2 (balance line "no computed figure", 50-per-page ledger rows, older affordance, empty state) and §4 (unknown-item page) in the module docstring, ending with the exact interfaces `get_ingredient_row(session, ingredient_id) -> dict | None` and the route contract, marked RED until T005–T008 land. Cover: seeded ingredient → 200 with `<h1>` equal to the stored name exactly (data-model: row name as stored — FR-001); balance line text byte-identical to `/stock`'s figure for the same id (SC-003); ledger rows newest-first using the same markup classes as `/stock`'s movement `<li>` rows, at most 50 shown; one `.load-older` "Load older movements" link to `?before=<id of last shown row>`, following it renders strictly older rows with no overlap (FR-002), terminal page has no affordance; a non-positive-integer `before` gives 200 on the newest page, never a 4xx/5xx; unknown id with `Accept: text/html` → 404 shared unknown-item page naming the lookup as unknown and offering back-to-stock (FR-007), same request without HTML in `Accept` → standard 404 `NOT_FOUND` envelope (contracts §1/§4); ingredient with zero movements → `p.empty` empty-ledger state and no computed figure anywhere on the page (FR-012 — every number is service output).

### Implementation for User Story 1

- [x] T005 [US1] Implement `get_ingredient_row(session, ingredient_id) -> dict | None` in `src/app/services/stock.py`: fetches the single row with both relationships joined and formats it with the same `ingredient_row` the `/stock` route already uses (name/balance/unit strings byte-identical — SC-003); returns `None` when the id is unknown.
- [x] T006 [US1] Add `GET /ingredients/{ingredient_id}` to `create_stock_router()` in `src/app/ui/stock.py`: module constant `DETAILS_PAGE_SIZE = 50`; parse the `before` query param as a positive integer (malformed → newest page, never an error response); fetch `DETAILS_PAGE_SIZE + 1` rows from `movements_for(...)` and discard the probe row; context carries the `get_ingredient_row` dict, the shown movement dicts, and the older affordance — present only when the probe row existed — as `?before=<last shown id>` plus the `before` pointer text when paged (contracts/pages.md §1/§2); unknown id with HTML in `Accept` → render `templates/ingredient_unknown.html` at 404, any other `Accept` raises `DomainError(NOT_FOUND)` for the standard envelope (research R1 — parity with the recipe editor).
- [x] T007 [US1] Create `src/app/ui/templates/ingredient.html` extending `base.html`: exactly one `<h1>` equal to the name from context, title "Ingredient — crePOS"; the balance line printed verbatim from the row dict (no computed figure — FR-003); ledger `<li>` rows reusing the exact classes `/stock`'s movement rows already use; the `.load-older` "Load older movements" link only when a probe row was fetched; `p.empty` empty-ledger state for zero-movement ingredients. No new hooks beyond what contracts/pages.md §2/§3 pin and no `app.css` changes — existing rules already cover these classes (FR-012: never compute a figure in template or browser).
- [x] T008 [P] [US1] Create `src/app/ui/templates/ingredient_unknown.html` as a sibling of `recipe_unknown.html`: same shell (research R4 — no second shell), states the ingredient is unknown, offers back to `/stock`; rendered at 404 by T006.

**Checkpoint**: One click from any stock row's ingredient gets its whole ledger; SC-003 parity proven by the suite; unknown and empty states behave per contract.

---

## Phase 4: User Story 2 - Change How an Ingredient Is Displayed From One Place (Priority: P2)

**Goal**: The display-unit edit has exactly one home — the always-visible form on the
details page, posting to the existing `PATCH /api/ingredients/{id}`; `/stock` rows lose
the toggle button and the hidden form block; nothing on either surface creates movements
(FR-004/FR-005; data-model: "no movement is ever created").

**Independent Test**: PATCH a valid sub-unit → reload shows it selected, `/stock` renders in the new preferred unit, and zero movement rows were added; PATCH an invalid value → non-2xx refusal with the endpoint's message, the select still holds the previous value on reload, and neither stock nor movements changed.

### Tests for User Story 2 (red-first) ⚠️

- [x] T009 [US2] Update `tests/integration/test_ingredient_details_ui.py` (add) and `tests/integration/test_stock_overview.py` (migrate out) per research R6: the details page always shows the display form — `form.display[data-method="PATCH"][data-kind="display"]` with action `/api/ingredients/{id}` and `select[name="display_unit"]` whose options are the sub-units of the registered unit in the same order as before, the stored value selected (registered unit when unset); a valid PATCH persists, reload shows it, `/stock` renders balance/movement figures in the new preferred unit, and no movement rows appear for either ingredient; an invalid-value PATCH returns non-2xx with the endpoint's refusal message appearing verbatim in `.display-status`, the select still holds its previous value on reload, and neither stock nor movements changed (FR-004 — refusals keep today's error envelope); `/stock` rows now contain no `button.display-toggle`, no `div.display-forms`, and no `form.display` — delete those hook assertions from `test_stock_overview.py` in this same change (clean cutover). Red on current markup, green after T010–T011.

### Implementation for User Story 2

- [x] T010 [US2] In `src/app/ui/stock.py`, pass the display-unit options for the page row's `unit_of_measure` plus its stored `display_unit` into the `ingredient.html` context (the router already owns `DISPLAY_UNITS` — it builds `display_options` for `/stock` rows), and add the always-visible display form to `src/app/ui/templates/ingredient.html` exactly per contracts/pages.md §2: fields, names, method and action as pinned, stored value selected; posts through the existing `app.js` JSON-form mechanism — no new JavaScript.
- [x] T011 [P] [US2] Remove from `src/app/ui/templates/stock.html` the per-row `<button class="display-toggle">` and the hidden `<div class="display-forms">` block (FR-004 sole home), and delete the now-dead `.display-toggle` wiring in `src/app/ui/static/app.js` (the `querySelectorAll(".display-toggle")` handler) plus any rule in `src/app/ui/static/app.css` whose last use was that toggle — no dead code survives the move (Principle I, research R6).

**Checkpoint**: Display-unit editing works from one place and nowhere else; `/stock` rows are slimmer; refusal path proven unchanged.

---

## Phase 5: User Story 3 - Keep /stock as the Fast Overview and Link to Details (Priority: P3)

**Goal**: `/stock` keeps every shipped behaviour and changes in exactly two places — the
form-block removal US2 already landed and a details-page link added to each row's head;
the page height at ~200 seeded ingredients stays ≤ the pre-change baseline; the new
route inherits the performance gate (FR-006, FR-010, SC-002).

**Independent Test**: The existing `/stock` integration suite passes against post-change markup with only the two permitted diffs — below-minimum items still open with their 20 rows and R6 state kept (R6), FR-012 confirmation text including stored balance and movement row untouched, each row's head contains exactly one link to `/ingredients/{id}`, and `GET /ingredients/{id}` holds p95 ≤ 500 ms under ten concurrent sessions.

### Tests for User Story 3 (red-first) ⚠️

- [x] T012 [US3] Update `tests/integration/test_stock_overview.py`: keep every existing assertion (panel markup hooks, R6 below-minimum open/collapsed behaviour, entry-form field sets, FR-012 confirmation text including stored balance and the movement row) unchanged; add — each `article.item[data-ingredient-id]` head contains exactly one `<a href="/ingredients/{id}">` naming the ingredient. Red before T014 (the link is absent), green after it; every other assertion must never go red (FR-006).
- [x] T013 [P] [US3] Update `tests/integration/test_performance.py`: add a burst test for `GET /ingredients/{id}` on the same seeded db using the file's existing pattern — the `sessions` fixture plus `_burst(sessions, "GET", f"/ingredients/{seeded_id}", None, 200)` — asserting p95 ≤ 500 ms (FR-010: "inherits the gate"). No performance engineering in scope — a failing gate is investigated like any regression (research R9).

### Implementation for User Story 3

- [x] T014 [US3] In `src/app/ui/templates/stock.html`, wrap each row-head name in `<a href="/ingredients/{{ id }}">` — the only markup added to `/stock` by this feature (research R7); every other pinned hook stays untouched and the existing raw-ledger link (`p.older`) is preserved verbatim (Out of Scope).
- [x] T015 [US3] Re-measure SC-002 exactly as T002 did (identical seed, method, signed-in `/stock` render) after all markup changes have landed; append the post-change figure, date and commit to `specs/006-ingredient-details-page/baseline.md`. It must be ≤ the Phase 1 baseline — the removed form blocks offset the added link's cost (quickstart "Measure it"); if not, investigate before moving on.

**Checkpoint**: `/stock` is unchanged in behaviour, visibly slimmer, and every row one click from its ledger; both gates hold.

---

## Phase 6: Polish & Cross-Cutting Concerns

- [ ] T016 [P] Merge the four sections of `specs/006-ingredient-details-page/contracts/pages.md` into the live page contract at `specs/003-responsive-ui/contracts/pages.md` in the same change as the code: §1 route entry → routes table; §2 page contract (balance line, 50-per-page ledger rows, older affordance, empty state, display form) → page contract section; §3 `/stock` two-diff (removed row block, added link) → hooks section; §4 unknown-item page → that section. Replace the 006 local copy with a pointer to where it landed — no stale second copy of the live contract survives (clean cutover).
- [ ] T017 [P] Update `docs/user-guide.md`: add `/ingredients/{id}` to the pages table (whole movement ledger, paged at 50, display-unit editing) and change the display-unit description so the unit is edited on the ingredient's details page, not from a stock row; every other statement stays true (Principle V).
- [ ] T018 [P] Add the `docs/changelog.md` entry at the top: new `/ingredients/{id}` page with paged ledger and shared unknown-item page; display-unit form relocated from `/stock` rows to its sole home on the details page; `/stock` row link added; shared cursor-paged query extracted to `services/stock.py`; SC-002 result from T015 (Principle V Definition of Done).
- [ ] T019 Run the full gates: `mise run lint` and `mise run test` — everything green, including `test_stock_overview.py` with exactly the two permitted diffs (the FR-006 proof), `test_ingredient_details_ui.py`, the new performance burst in `test_performance.py`, and the untouched `test_stock_flow.py`/`test_stock_contract.py`; confirm no other suite changed.
- [ ] T020 Manual browser pass per quickstart steps 1–6 at phone width (admin/admin): details page + "Load older movements" walk on the seeded ingredient, valid display-unit save and invalid-refusal revert (select unchanged), unknown-id page, `/stock` height impression against the baseline; record that the owner completed one live full-ledger consult and one display-unit change without seeing any raw data view — SC-005's customer bar.

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: no dependencies; both tasks gate all implementation. T002 must land before anything touches `stock.html` (T011, T014).
- **Foundational (Phase 2)**: needs Phase 1 done. T003 blocks US1 (the page route calls `movements_for`).
- **US1 (Phase 3)**: needs T003. T005 before T006; T007/T008 only need the story's test to be red, land in parallel.
- **US2 (Phase 4)**: needs US1 complete — the form's home is the page US1 creates, and T009 removes stock-row assertions that still exist pre-US2.
- **US3 (Phase 5)**: needs US2 landed — its `/stock` suite runs against markup where the form block is already gone; the row link (T014) lands on top.
- **Polish (Phase 6)**: needs all three stories shipped; T019/T020 last.

### Within Each User Story

- Tests red-first before implementation (Principle II).
- The story's route context and its template wire up in the same story phase.

### Parallel Opportunities

- T001 ∥ T002 (different artifacts: owner confirmation vs baseline measurement).
- After Phase 2, within US1: T007 ∥ T008 (disjoint templates); T006 may start once T005 lands.
- Within US2: T010 ∥ T011 (disjoint files: `ui/stock.py` + `ingredient.html` vs `stock.html` + `app.js`/`app.css`).
- Within US3: T012 ∥ T013 (different test files).
- Polish: T016 ∥ T017 ∥ T018.

The three stories themselves are sequential by design (file overlap on `stock.html` and
priority order) — do not attempt to interleave them.

---

## Parallel Example: Inside One Story's Phase

```bash
# US1, after T005 lands (route template targets exist as names):
Task: "T006 route in ui/stock.py (US1)"     # needs T005 + T003
Task: "T007 ingredient.html (US1)"           # ∥ with T008
Task: "T008 ingredient_unknown.html (US1)"   # ∥ with T007

# US2, once US1 is checkpointed:
Task: "T010 form into ingredient.html + context (US2)"  # ∥ with T011
Task: "T011 strip toggle from stock.html/app.js (US2)"  # ∥ with T010

# US3 tests, once US2 is checkpointed:
Task: "T012 row-link assertion in test_stock_overview.py (US3)"  # ∥ with T013
Task: "T013 performance burst in test_performance.py (US3)"      # ∥ with T012
```

---

## Implementation Strategy

### MVP First (User Story 1 Only)

1. Phase 1: owner confirmation + SC-002 baseline captured.
2. Phase 2: shared ledger query extracted, API suites prove no drift — CRITICAL.
3. Phase 3: details page red → green → checkpoint per quickstart steps 1–3 plus the unknown-id and empty-state walks at phone width.
4. **STOP and VALIDATE**: seed an ingredient past 50 movements; walk pages until none remain; verify every figure matches `/stock` byte-for-byte (SC-003).

### Incremental Delivery

1. US2 → display-unit editing has one home; `/stock` form hooks gone; refusal path unchanged.
2. US3 → row link lands, `/stock` suite green with exactly two diffs, both gates hold, SC-002 recorded.
3. Polish → live contract merged, user guide + changelog updated, full suite and lint green, manual pass recorded.

Each story stops independently at its checkpoint; nothing later depends on an earlier
story's internals — only on the shipped page/contract surface it names.

---

## Notes

- Red-first protocol per skill `crepos-red-first-test-task`: quote the pinned contract text in the test module docstring, prove assertions against a throwaway stub, delete the stub, keep the file red until its implementation task lands; `ruff check src tests` clean; commit after each task or logical group.
- T003 is deliberately green-on-green: Principle IV keeps pure refactors separate from behaviour changes, so no failing test belongs to it.
- `/stock` changes in exactly two places across the whole feature (form-block removal, row link) — any third change to `stock.html` fails FR-006 and stops the task.
- Every figure on the new page is service output from `get_ingredient_row`/`movements_for`; nothing is computed in template or browser (FR-012).
- Narrow runs: `mise exec -- python -m pytest -q <file>`; the full gate runs once, at T019.
