# Tasks: Edit Order Before Recording Sale

**Input**: Design documents from `specs/008-edit-sale-order/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/pages.md

**Tests**: INCLUDED — the constitution makes Test-First non-negotiable (Principle II), and the plan's Constitution Check commits to "tasks phase lands failing tests before the JS/markup changes". Client behavior is pinned the established way: `TestClient` asserts the shipped `sales.html` markup and the shipped `/static/app.js` / `/static/app.css` text (see `tests/integration/test_ui_feedback.py`), and integration tests post the *edited* payload through `POST /api/sales`.

**Organization**: Tasks are grouped by user story. All three stories touch the same three files (`sales.html`, `app.js`, `app.css`), so implementation tasks inside a story are sequential; only test tasks and the CSS/docs tasks are `[P]`.

**Scope guard**: no change under `src/app/api/`, `src/app/services/`, `src/app/models/`, `src/app/ui/sales.py`, or the schema. `POST /api/sales` keeps its payload `{lines: [{recipe_id, plates}], payment_method}` and every existing refusal — an edited order is posted exactly like a tapped one.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies)
- **[Story]**: US1 / US2 / US3 from spec.md
- Paths are repository-relative

---

## Phase 1: Setup

**Purpose**: Establish a trustworthy baseline before any edit.

- [X] T001 Run `mise run test` and `mise run lint` and record the result as the baseline, noting any failure that already exists on this branch (e.g. the `tests/integration/test_signin_ui.py` reports-redirect assertions) so it is not attributed to this change. Do not fix pre-existing failures.

**Checkpoint**: baseline recorded — every later failure is attributable to this feature.

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: The two page-wide mechanisms every story depends on and no single story owns: the cart-row hook the edit controls live in (contracts §4), and the single write-on-change pending-order store that replaces the §7 sales branch (research R2). Persistence is foundational because contracts §7 requires a write after **every** change — tap, `cart-inc`, `cart-dec`, `cart-remove`, `cart-clear`, payment-method change — which spans all three stories.

**⚠️ CRITICAL**: No user story work can begin until this phase is complete.

- [x] T002 [P] Write the RED foundational tests in `tests/integration/test_sales_ui.py`: the shipped `/sales` page renders each pending line as `tr.cart-line[data-recipe-id]` in first-tap order; the shipped `/static/app.js` writes `{lines: [{recipe_id, name, price_cents, plates}], payment_method}` to `sessionStorage` under the key `crepos-cart:/sales` after every cart change and deletes the entry when the cart becomes empty; the shipped `/static/app.css` carries a tap-target rule for the cart edit controls. Follow the asset-assertion style of `tests/integration/test_ui_feedback.py`. Run them and confirm they FAIL.
- [x] T003 Render each cart row as `tr.cart-line[data-recipe-id]` in `renderCart()` in `src/app/ui/static/app.js` (the `Map` is already keyed by recipe id in insertion order, so editing never reorders lines — spec edge case), and update the markup-hook comment block in `src/app/ui/templates/sales.html` to document the row hook.
- [x] T004 Add the shared edit core in `src/app/ui/static/app.js`: `changePlates(recipeId, delta)`, `removeLine(recipeId)`, and `clearOrder()` — each mutates the existing `cart` `Map`, calls `renderCart()` (which recomputes `#sales-total` as the sum of each remaining line's whole-cents price × whole plates, FR-004), and then persists. Every edit path added by the stories goes through this core — no story gets its own mutation path.
- [x] T005 Implement the single pending-order persistence mechanism in `src/app/ui/static/app.js`: write the snapshot `{lines: [{recipe_id, name, price_cents, plates}], payment_method}` to `sessionStorage` under `crepos-cart:/sales` after every change (tap, `cart-inc`, `cart-dec`, `cart-remove`, `cart-clear`, payment-method change); delete the entry when the cart becomes empty, on a successful `POST /api/sales`, and on clear; read it on page load and rebuild the cart from the stored snapshot **without** requiring the dish's button to exist (a dish deleted while the order waited keeps its line — recording is then refused server-side naming it); discard an entry that fails to parse or whose `plates` is not a whole number ≥ 1 (delete the entry, start empty); and state in `form.sales`'s `p.sales-status[role=status]` region that the pending order was recovered when a non-empty cart is restored. Wrap storage access in the existing `storage()` guard so private mode / disabled storage leaves the page working.

**Checkpoint**: rows carry the edit hook and the pending order survives a reload — user stories can now begin.

---

## Phase 3: User Story 1 — Correct a plate count on a pending order (Priority: P1) 🎯 MVP

**Goal**: Per-line `−`/`+` steppers in the order list; decrease at 1 plate removes the line; the amount to charge recomputes immediately; the recorded sale is exactly the edited order.

**Independent Test**: on `/sales`, tap a dish three times, decrease its line to 2 plates, record the sale; the recorded sale contains that dish with exactly 2 plates and the total equals 2 × its price.

### Tests for User Story 1 ⚠️

- [X] T006 [P] [US1] Write the RED tests: in `tests/integration/test_sales_ui.py` assert the shipped page's cart rows carry `button.cart-dec` with `aria-label="Decrease plates of {name}"` and `button.cart-inc` with `aria-label="Increase plates of {name}"` as native `<button>`s, and that the shipped `/static/app.js` decreases a line by 1, removes the line when it was at 1 plate, and never produces a zero, negative, or fractional count (FR-007); in `tests/integration/test_sales_flow.py` post an edited payload with `plates` lowered from 3 to 2 through `POST /api/sales` and assert the stored lines, plate counts, and total are exactly that edited order (the server's arithmetic over it, FR-005/FR-009). Confirm they FAIL.

### Implementation for User Story 1

- [X] T007 [US1] Render `button.cart-dec` and `button.cart-inc` inside each cart row in `renderCart()` in `src/app/ui/static/app.js` — native `<button type="button">` elements carrying `aria-label="Decrease plates of {name}"` and `aria-label="Increase plates of {name}"` (FR-012: native buttons are keyboard-operable and focusable for free) — and document both hooks in the markup-hook comment block of `src/app/ui/templates/sales.html`.
- [X] T008 [US1] Wire the stepper handlers in `src/app/ui/static/app.js` through the shared edit core (T004): increase → `plates + 1`; decrease → `plates − 1`, and when `plates` was 1 the line is removed from the `cart` `Map` so no zero-plate row exists (FR-007). Re-tapping a dish already in the order keeps incrementing the single existing line (FR-003, existing behavior — do not fork it).
- [x] T009 [P] [US1] Give the cart edit controls the app's tap-target bar in `src/app/ui/static/app.css`: `min-height: 2.75rem` and `min-width: 2.75rem` (44 px at every width, feature 003 research R13), matching the rule already used for the dish buttons.

**Checkpoint**: US1 works on its own — a miscount can be corrected and recorded without discarding the order.

---

## Phase 4: User Story 2 — Remove a line from a pending order (Priority: P2)

**Goal**: One action removes one line; the remaining lines and the amount update immediately; the sale records without the removed dish; an emptied order still shows the empty state and is still refused.

**Independent Test**: tap two different dishes, remove one line, record the sale; the recorded sale contains only the remaining dish, at its tapped count.

### Tests for User Story 2 ⚠️

- [ ] T010 [P] [US2] Write the RED tests: in `tests/integration/test_sales_ui.py` assert the shipped page's cart rows carry `button.cart-remove` with `aria-label="Remove {name} from the order"`, and that the shipped `/static/app.js` deletes only that line (the other line and its count survive), shows `#sales-cart-empty` ("Nothing tapped yet") and hides the cart table when the last line is removed, and keeps the existing on-screen empty-order refusal ("Tap at least one dish…") with nothing sent; in `tests/integration/test_sales_flow.py` post an edited payload with one of two lines removed and assert the stored sale contains only the remaining dish at its tapped count, and re-assert the unchanged empty-order refusal (FR-006). Confirm they FAIL.

### Implementation for User Story 2

- [ ] T011 [US2] Render `button.cart-remove` in each cart row in `renderCart()` in `src/app/ui/static/app.js` with `aria-label="Remove {name} from the order"`, wire its handler through `removeLine()` (T004) so the line is deleted, the cart re-renders, the amount recomputes, and the entry persists — an emptied cart shows `#sales-cart-empty` and hides `#sales-cart` — and document the hook in the markup-hook comment block of `src/app/ui/templates/sales.html`.

**Checkpoint**: US1 and US2 both work independently.

---

## Phase 5: User Story 3 — Keep an edited order through a reload or session expiry (Priority: P3)

**Goal**: The edited order survives a reload and an expired-session sign-in exactly as left; a recorded or cleared order is never restored; "Clear order" discards the whole order at once.

**Independent Test**: tap dishes, edit counts and remove a line, reload the page; the cart shows the edited order. Then repeat with a session expiry and sign-in; the cart again shows the edited order, and recording stores the edited lines.

### Tests for User Story 3 ⚠️

- [ ] T012 [P] [US3] Write the RED tests in `tests/integration/test_sales_ui.py`: the shipped `/static/app.js` restores the persisted snapshot on load (edited counts, not the original taps, and not empty), restores a line whose dish button no longer exists on the page, deletes the `crepos-cart:/sales` entry after a successful `POST /api/sales` and after a `cart-clear` so a recorded or cleared order is never restored (FR-011 scenario 4), discards an entry that fails to parse or carries a non-whole/`< 1` `plates` value, states recovery in the `role="status"` region, and no longer carries the deleted §7 sales refill branch (`refillCart`, the `entry.kind === "sales"` path); assert `form.sales` ships `button.cart-clear[type="button"]` with `aria-label="Clear the whole order"`. In `tests/integration/test_sales_flow.py`, record an edited payload read back from the persisted shape and assert the stored sale matches it. Confirm they FAIL.

### Implementation for User Story 3

- [ ] T013 [US3] Add the explicit clear control: `button.cart-clear[type="button"][aria-label="Clear the whole order"]` inside `form.sales` in `src/app/ui/templates/sales.html` (it must never submit — FR-010 exists because FR-011 makes a reload *restore* the order, so reload is no longer a way to discard it), wire it in `src/app/ui/static/app.js` to `clearOrder()` (empties the `cart` `Map`, re-renders, deletes the persisted entry), and give it the 44 px tap-target rule in `src/app/ui/static/app.css`.
- [ ] T014 [US3] Delete the §7 sales branch in `src/app/ui/static/app.js` as a clean cutover (Principle IV): `refillCart`, the `entry.kind === "sales"` branch of `refill()`, and the sales-form 401 `savePending` call — the continuous cart entry already holds the order at 401 time, so the expired-session outcome (FR-008) is now the ordinary load-time restore. Keep the §7 envelope exactly as it behaves for every other form kind, and leave no dead symbol behind.

**Checkpoint**: all three stories independently functional; the pending order has exactly one store.

---

## Phase 6: Polish & Cross-Cutting Concerns

- [ ] T015 [P] Merge this feature's contract rows into the live page contract: the §4 extension (cart-row edit controls) and the §7 replacement (pending-cart contract) from `specs/008-edit-sale-order/contracts/pages.md` into `specs/003-responsive-ui/contracts/pages.md`, replacing/extending the existing sales rows so the live contract states the shipped behavior (clean cutover, Principle IV).
- [ ] T016 [P] Document the user-visible change: the stepper / remove / "Clear order" controls and reload + expired-session recovery in the Sales section of `docs/user-guide.md`, and a `docs/changelog.md` entry (Principle V Definition of Done).
- [ ] T017 Run the focused suite `python -m pytest -q tests/integration/test_sales_ui.py tests/integration/test_sales_flow.py tests/integration/test_ui_feedback.py`, then `mise run test` and `mise run lint`; everything green except the failures recorded in T001.
- [ ] T018 Walk `specs/008-edit-sale-order/quickstart.md` steps 1–7 in a browser against a `seed-demo` database: miscount correction, line removal, keyboard-only operation, reload recovery, expired-session recovery, clear-at-once, and the vanished-dish edge case.

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: no dependencies — start immediately.
- **Foundational (Phase 2)**: depends on Setup — **BLOCKS all user stories**. T003 → T004 → T005 are sequential (all in `src/app/ui/static/app.js`); T002 is the RED test that precedes them.
- **User Stories (Phase 3–5)**: each depends on Foundational. US1 → US2 → US3 in priority order; US2 and US3 extend the cart row and edit core US1 establishes, so they follow rather than run in parallel.
- **Polish (Phase 6)**: depends on all delivered stories.

### User Story Dependencies

- **US1 (P1)**: Foundational only. No dependency on other stories.
- **US2 (P2)**: Foundational + US1's cart-row markup and edit core (the remove button lives in the row US1 renders).
- **US3 (P3)**: Foundational + US1/US2 (recovery must restore edited counts and removals) — and it owns the §7 sales-branch deletion, which must land after the load-time restore exists.

### Within Each User Story

- Tests written first and FAIL before implementation (Principle II).
- Markup hook → handler wiring → styling.
- Story complete and green before the next priority starts.

### Parallel Opportunities

- T001 → then T002 alone (nothing else runs concurrently in Phase 2).
- T006 [US1] tests ∥ nothing else in Phase 3 at start; T009 (CSS) ∥ T007/T008 (JS).
- T010 [US2] tests ∥ nothing else; T011 is single-file.
- T012 [US3] tests ∥ nothing else; T013/T014 are single-file and sequential.
- T015 ∥ T016 (different files) — both after the stories land.
- Different stories can be staffed to different developers only in sequence, because they share `app.js`.

---

## Parallel Example: User Story 1

```bash
# RED tests first (one file, one task):
Task: "RED US1 tests in tests/integration/test_sales_ui.py and tests/integration/test_sales_flow.py"

# Then the JS work is sequential (same file), while CSS proceeds alongside it:
Task: "Render cart-dec/cart-inc in src/app/ui/static/app.js"   # T007
Task: "Wire stepper handlers through the edit core in src/app/ui/static/app.js"  # T008
Task: "44 px tap-target rule in src/app/ui/static/app.css"      # T009  [P]
```

---

## Implementation Strategy

### MVP First (User Story 1 Only)

1. Complete Phase 1: baseline recorded.
2. Complete Phase 2: row hook + edit core + persistence.
3. Complete Phase 3: steppers.
4. **STOP and VALIDATE**: quickstart walkthrough step 1 + the focused suite. The counter can now fix a miscount without discarding the order — the whole point of the feature.
5. Deploy/demo.

### Incremental Delivery

1. Setup + Foundational → rows and one pending-order store exist.
2. + US1 (steppers) → validate independently → deploy (MVP).
3. + US2 (remove a line) → validate independently → deploy.
4. + US3 (recovery + Clear order + §7 sales-branch deletion) → validate independently → deploy.
5. Polish: contract merge, docs/changelog, full suite, quickstart steps 1–7.

### Notes

- The charged amount is never client-dictated: the posted payload stays `{lines: [{recipe_id, plates}], payment_method}`; `name`/`price_cents` are display-only snapshot values that never leave the device (FR-009).
- `sessionStorage` lifetime is the requirement's lifetime — survives reload and the sign-in round-trip, dies with the browser tab. Do not switch it to `localStorage`.
- Commit after each task or logical group; stop at any checkpoint to validate a story independently.
