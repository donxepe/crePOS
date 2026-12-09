# Proposal

## Why

The order intake screen — the counter's primary ordering surface, used mostly on
phones — hides dish choice behind `<select>` dropdowns: on a phone the clerk opens
a picker, scrolls a long list, and reads option text that wraps badly (the
stylesheet already fights the dish picker's option width at app.css:450). The
channel and payment-method selects hide a fixed choice of three behind the same
interaction. The rest of the screen already works by tapping: order-line steppers
are buttons, and the pre-6.2 sales screen offered tap-to-order dish buttons before
the client cart was deliberately replaced by the server-side open order.

## What Changes

- Replace the dish `<select>` on both intake forms (start order, add line) with a
  tap-to-select radio-card grid: one native radio per dish (`name="recipe_id"`),
  card showing name, price, and plate unit; tapping a card selects the dish and
  reveals that dish's toppings block exactly as the select's change handler does
  today. Stage-then-confirm — no new write path: the existing "Start order" /
  "Add line" submit posts the same `{recipe_id, plates, modifiers}` payload.
- Dishes without a saved version stay unselectable: a disabled radio with the
  "no saved version" reason visible on the card, mirroring today's disabled
  `<option>`.
- Replace the channel and payment-method selects (three fixed choices each, same
  screen) with visible radio controls.
- Fix two shared form helpers in `app.js` that assume single-value fields:
  unchecked radios currently leak into `scalarPayload` (order-add would post the
  last radio in DOM order, not the checked one) and slip past `missingRequired`
  validation. `orderPayload` and the 401 pending-refill keep working unchanged via
  RadioNodeList.
- Keep: the server-side open-order model (every write hits the API immediately and
  the page reloads, per the intake screen's FR-012 rule), the per-dish topping
  blocks, the plate steppers, and the comp/cancel/settle forms. No client-side
  cart — the 6.2/D8 decision stands.
- No API, service, database, or spec changes. This change opts out of spec deltas
  with `skip_specs: true` in `.openspec.yaml`: the living specs (`order-lifecycle`,
  `order-modifiers`) describe behavior — channel, lines, plate counts, price
  snapshots — and nothing there names a control. Same opt-out as the archived
  `intake-topping-picker` change.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

None — no requirement changes. The interaction swap keeps the behavior contract
intact (same endpoints, payloads, validation, version pinning at submit); it
changes what the screen offers the clerk, not what the system promises. The
`skip_specs: true` marker records the opt-out.

## Impact

- **UI**: `src/app/ui/templates/order_intake.html` (both forms),
  `src/app/ui/static/app.css` (card-grid styles; the dish-picker option-width
  workaround is superseded for intake), `src/app/ui/static/app.js` (swap handler
  re-pointed at the radio group; `scalarPayload`/`missingRequired` radio handling).
- **Tests**: markup assertions that pin the selects —
  `tests/integration/test_order_intake_ui.py:365-372` (channel/dish/orphan
  options) and `DISH_OPTION_RE` in `tests/integration/test_shared_catalog_e2e.py:91`
  (parses `<option>` to find dishes) — update to the radio markup. Topping-block,
  stepper, and payload tests are unchanged.
- **Out of scope**: production's dish picker (its `select[name=recipe_id][data-batch]`
  hook and tests stay as-is), the recipe-line picker, the catalog screen's forms,
  and dish grouping/sections — grouping needs a `Recipe.category` field that does
  not exist yet and lands as the next change (forward reference in design.md).
- **Docs**: `docs/changelog.md` and `docs/user-guide.md` entries (user-visible
  screen change, constitution Principle V).