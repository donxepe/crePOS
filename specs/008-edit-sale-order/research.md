# Research: Edit Order Before Recording Sale

**Feature**: `specs/008-edit-sale-order` | **Date**: 2026-12-03

All unknowns in the plan's Technical Context were resolved against the shipped
code (feature 005's sales page, feature 003's shared script and page contract);
none remain open.

## R1 — Edit controls: steppers on the cart rows

**Decision**: each cart row gets native `<button>` controls — decrease (`−`),
increase (`+`), and remove — rendered by `renderCart()` from the existing
`cart` `Map`; plate count changes mutate the map entry in place and re-render.
Decrease at 1 plate removes the line (FR-007).

**Rationale**: the spec's assumption names steppers explicitly; the cart is
already JS state rebuilt by `renderCart()`, so editing is the same
mutate-then-render cycle the tap path already uses (Principle I — reuse, no new
state model). Native buttons are keyboard-operable and focusable for free
(FR-012). `Map` preserves insertion order, so editing never reorders lines, and
re-tapping an existing dish already increments the single line (FR-003 is
existing behavior, restated).

**Alternatives considered**: a free-text quantity input (rejected by spec
assumption — no free-text at the counter); drag-to-reorder (out of scope);
per-row `<input type="number">` with validation (more failure modes than two
buttons, and cannot express "decrease-to-remove").

## R2 — Pending-order persistence: one continuous `sessionStorage` cart, replacing the §7 sales branch

**Decision**: persist the pending order to `sessionStorage` under
`crepos-cart:/sales` after **every** cart change (tap, stepper, remove, clear,
payment-method change) and restore it on page load. The entry is deleted when
the cart becomes empty, when the sale is recorded, and when the order is
cleared. The sales branch of the existing §7 expired-session refill
(`savePending` on 401 for `form.sales`, the `entry.kind === "sales"` refill,
and `refillCart`) is removed in the same change — the continuous cart entry
already holds the order at 401 time, so the expired-session outcome (FR-008)
is the ordinary load-time restore.

**Rationale**: sessionStorage survives reloads and same-tab navigations but
dies with the browser tab — exactly the FR-011/FR-008 lifetime the spec
requires, with no server-side pending-order storage (spec assumption). A
single write-on-change mechanism covers reload, session expiry, and the
recorded/cleared "never restored" scenarios with one code path; keeping the §7
envelope for sales as well would mean two stores of the same order and a
double-restore on sign-in (Principle I/IV). The §7 envelope keeps its current
role for every other form kind, untouched.

**Alternatives considered**:
- *Keep §7 envelope, add reload persistence on top*: two stores, refill clears
  the envelope after restore so a second reload would restore nothing —
  violates FR-011 unless the clear-after-refill rule is forked per kind.
  Rejected: more state, more branches.
- *Server-side pending order (draft-sale row)*: rejected by the spec's
  explicit assumption; adds schema, lifecycle, and cleanup for a per-device
  convenience.
- *`localStorage`*: survives browser restart, which the spec puts out of
  scope; sessionStorage is the smaller guarantee that matches the requirement.

## R3 — Persisted snapshot carries name and price so vanished dishes stay visible

**Decision**: the persisted entry stores each line as
`{recipe_id, name, price_cents, plates}` plus the chosen `payment_method`.
Restore renders lines from this snapshot **without** looking up the dish
button; a dish deleted while the order waited still shows its line, and
recording is refused server-side with the existing refusal naming the dish.

**Rationale**: the spec's edge case requires recovery to *show* the order even
when a dish no longer exists, and the refusal to name it — the old
`refillCart` dropped lines whose button was missing, which would silently
record a different order. The stored `price_cents` is the price shown when the
dish was tapped (the spec's restated price rule); the charged amount remains
the server's snapshot at recording time (FR-009) because the posted payload is
still only `{recipe_id, plates}`.

**Alternatives considered**: persist only `{recipe_id, plates}` and re-derive
name/price from the page (rejected — cannot render a line for a deleted dish);
refuse to restore orders containing vanished dishes (rejected — contradicts the
edge case).

## R4 — An explicit "Clear order" button preserves FR-010

**Decision**: add a `Clear order` button (type `button`, never submits) that
empties the cart and deletes the persisted entry.

**Rationale**: today the only way to discard a whole order is a page reload —
and FR-011 makes reload *restore* the order, so without an explicit control
FR-010 ("clear the entire order at once") would regress. The button is the
minimum addition that keeps the guarantee; it reuses the existing
`cart.clear()` + `renderCart()` path.

**Alternatives considered**: relying on reload (regresses FR-010); a
confirm-dialog before clearing (not required by the spec; adds a step at the
counter — YAGNI).

## R5 — Server surface is unchanged; tests pin markup, assets, and the API flow

**Decision**: no changes to `api/sales.py`, `services/sales.py`, models, or
schema. Tests follow the established convention (`test_ui_feedback.py`):
`TestClient` asserts the shipped markup (`sales.html`) and the shipped
`/static/app.js` / `/static/app.css` text for client behavior, and integration
tests post the *edited* payload shape through `POST /api/sales` to prove the
recorded sale matches it and that the existing refusals (empty order, unknown
dish, dish without a saved version) still fire.

**Rationale**: the write contract already accepts exactly what an edited order
produces (`{lines: [{recipe_id, plates}], payment_method}`), and every refusal
this feature depends on is server-side today (conformance #3). Editing is
purely client state, so the provable boundary is the payload the page posts —
unchanged in shape, changed only in how it is built.

**Alternatives considered**: a JS test harness (jsdom/node) — rejected: the
repo has no JS toolchain, and the constitution pins "no new dependency without
justification"; the asset-assertion convention is established and sufficient.

## R6 — Accessibility reuses the feature 003 bar

**Decision**: edit controls are native `<button>`s with `aria-label` naming the
dish and the action ("Increase plates of Crêpe Classique", "Remove taco from
the order", "Clear the whole order"); `app.css` gives them the same
`min-height: 2.75rem` (44 px) tap-target rule the other controls carry.

**Rationale**: FR-012's "same bar as the rest of the app" is literally the
feature 003 convention (research R13); native buttons + `aria-label` + the
existing CSS rule satisfy keyboard operation and screen-reader announcement
with no new framework.

**Alternatives considered**: a custom widget with roving tabindex (rejected —
native buttons already meet the bar).
