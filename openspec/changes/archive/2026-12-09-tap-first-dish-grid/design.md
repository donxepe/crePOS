# Design

## Context

See proposal.md — Why. Current mechanics that shape the approach (verified
2026-12-09):

- Dish choice on `/orders` is a `<select name="recipe_id">` on both forms.
  `syncToppings` (app.js:995-1010) listens on its `change`, shows the matching
  `.order-toppings[data-recipe-id]` block, hides and unchecks the others.
- `orderPayload` (order-start, app.js:416-441) reads
  `form.elements.recipe_id.value` plus `toppingIds(form)` (checked
  `.order-topping` checkboxes grouped by `data-recipe-id`) and posts
  `{channel, lines:[{recipe_id, plates, modifiers}]}`; `order-add` posts
  `{...scalarPayload(form), modifiers: toppingIds(form)}`.
- `scalarPayload` (app.js:294-313) and `missingRequired` (app.js:316-325)
  iterate `form.elements` and read `.value` per control.
- 401 handling: `savePending(form, scalarPayload(form))` for order-start
  (app.js:583); `refill` (app.js:689-704) writes stored values back via
  `form.elements[name].value = String(value)`; the order-add 401 path re-enables
  the form and refills toppings (app.js:641-649).
- Constraints: every write hits the API immediately and the page reloads
  (FR-012, intake template); server-side open order, no client cart (D8/6.2);
  the API pins the recipe version at submit (INV-3); the frozen 003 contract
  requires no-JS rendering (only form submission needs JS), 360 px with no
  horizontal scroll, and 44 px tap targets; the living specs are behavior-level
  and name no control.

## Goals / Non-Goals

**Goals:**

- Tap-to-select dish cards on both intake forms, stage-then-confirm, with the
  payload and write model unchanged.
- Channel and payment_method as visible radios on the same screen.
- The shared payload helpers become radio-aware without changing behavior for
  the other forms.

**Non-Goals:**

- Production's dish picker, the recipe-line picker, the catalog screen's forms —
  their selects stay as-is.
- Dish grouping/sections — the next change (Decision D7).
- Editing toppings on an added line — `PATCH /api/orders/{id}/lines/{line_id}`
  stays plates-only.
- Any API, service, or database change.

## Decisions

**D1 — Native radio group, not buttons.** The dish grid is
`<input type="radio" name="recipe_id">` cards wrapped in labels. Rationale:
`form.elements.recipe_id` becomes a RadioNodeList whose `.value` getter returns
the checked radio's value and whose setter — used by the 401 refill — checks the
matching radio, so `orderPayload` and `refill` keep working unchanged; radios
carry keyboard and screen-reader semantics and render without JS. Alternative
considered: per-dish `<button>` plus a hidden input — it needs JS selection
state, and `scalarPayload` skips hidden inputs, so `order-add` would lose
`recipe_id`. (Steppers use the button-plus-hidden-input pattern for plates only,
where the value is numeric and the branch is explicit.)

**D2 — Stage-then-confirm, not quick-add.** Tapping a card selects the dish;
toppings, plates, and confirm follow as today. Rationale: toppings ride the line
at add time and Milk substitutions get their explicit resolution. Quick-add
(tap = POST a line with 1 plate, no toppings) is rejected:
`PATCH /api/orders/{id}/lines/{line_id}` is plates-only — topping editing on an
added line was scoped out of `intake-topping-picker` as "an API + spec delta" —
so a quick-added topped dish could only be fixed by removing and re-adding it;
and `modifiers` is optional in the service (`services/orders.py:678`), so the
failure is silent: the line is accepted with no substitution recorded. Cart
revival (tap builds a client cart, one submit) is rejected: it contradicts D8
and the living requirement "Open orders survive reload and session expiry".

**D3 — Two radio-awareness fixes in the shared helpers.** Verified leaks:
`scalarPayload` iterates every control, so each unchecked radio contributes its
own value — `payload["recipe_id"]` ends up as the last radio in DOM order
regardless of which is checked, and `order-add` would post the wrong dish;
`missingRequired` passes an unchecked `required` radio because its `.value` is
non-empty. Fix: skip unchecked radios in both helpers
(`element.type === "radio" && !element.checked`). For forms without radios this
is a no-op; the helpers are shared with the stock, recipes, and catalog forms,
so the full integration suite must stay green. Task 3.3 settled the browser
reachability (Chromium and WebKit, real taps): a tap on the required,
nothing-checked channel group never fires the submit event — the browser's
native interactive validation preempts it, exactly as the pre-change
`required` select did — so the clerk sees the engine's bubble; the fixed
`missingRequired` radio branch is the app-level enforcement for when a
submit does fire (2.3's stubbed-form harness; 3.3's labeled dispatch).

**D4 — Re-point the toppings swap.** `syncToppings` reads the radio group
instead of the select: listen for `change` on the group (radio change events
bubble) and read `RadioNodeList.value`. The `.order-toppings[data-recipe-id]`
blocks and `.order-topping` checkboxes keep their markup, so `toppingIds`, the
block-parsing tests, and the hidden-block behavior are unchanged. The swap still
runs on load (the 401 refill path) and after `form.reset()`.

**D5 — Version-less dishes stay visibly refused.** Disabled radio plus the
"no saved version — save a version on the recipe page first" reason rendered on
the card, mirroring today's disabled `<option>`. The API's 409 for a version-less
recipe is unchanged; the card only prevents the dead tap.

**D6 — Defaults keep parity.** The dish select has no placeholder and defaults to
the first dish, so the first dish card is checked on load. Channel keeps its
placeholder behavior (nothing checked until chosen): the browser's native
interactive validation is the on-screen gate — the pre-change `required`
select and the required radio group are both natively invalid until one is
chosen, so the tap-level behavior is unchanged (task 3.3) — and the fixed
`missingRequired` enforces the choice at the app level when a submit event
fires. Payment_method keeps its current default (first
method checked). The change is deliberately behavior-neutral.

**D7 — Flat grid now, section-ready markup.** Cards render in catalog order
inside one container. The next change adds `Recipe.category` and wraps cards in
per-section containers — no rework needed here. The option-width workaround
(app.css:450) is superseded for intake: card text wraps inside the card instead
of widening the form.

**D8 — Layout.** Card grid via `repeat(auto-fill, minmax(...))` with a card
min-width chosen so two cards fit a 360 px viewport; a card is a label holding
the radio, name, price, and plate unit; tap area ≥ 44 px (the existing phone-width
rule extended to cards); no horizontal scroll at 360 px (frozen 003 contract —
history only, but its tests still enforce the hooks where they exist).

## Risks / Trade-offs

- [RadioNodeList refill/reset edge cases] → Tests cover the 401 pending-refill
  path (stored dish gets checked) and `form.reset()` (server-rendered checked
  dish restored).
- [Shared-helper fixes touch every form] → The radio branch is a no-op without
  radios; run the full integration suite, not only the intake tests.
- [Markup tests break] → Enumerated in the proposal's Impact; updated in the
  same change (clean cutover, constitution I/IV).
- [Page weight grows with cards] → All topping blocks already render hidden
  today; the menu is small; revisit lazy rendering only if the menu outgrows it
  (same trigger as `intake-topping-picker` D2).
- [First-dish default invites an accidental add] → Same as today's select
  default; behavior-neutral by choice (D6).

## Migration Plan

No data, API, or deployment changes — UI, CSS, JS, and tests only. Rollback is
reverting the change. Browser verification at 360 px before archive
(constitution Principle III).

## Open Questions

None that would change the approach. Section order and category semantics belong
to the next change (grouping), not this one.