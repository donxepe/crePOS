# Proposal

## Why

The order intake API already accepts a line's modifier selections — `POST /api/orders`
and `POST /api/orders/{id}/lines` both carry `modifiers`, validate the options against
the pinned recipe version, snapshot their price deltas, and price the line — but the
intake screen never grew a picker for them. A clerk therefore cannot record toppings at
the point of sale: the build-your-own "empty crepe" (a dish whose only customization is
its topping group) is un-sellable from the one screen that takes orders. The add-line
endpoint's own docstring names the hole — *"The intake screen's modifier picker is out of
this screen's scope (5.1)"* — written in anticipation of exactly this change.

## What Changes

- **Add a topping picker to the order intake screen** (`GET /orders`). When the clerk
  adds a line — and when they start an order with its first line — the selected dish's
  modifier options are offered as checkable toppings, and the checked option ids ride the
  line's existing `modifiers` field.
- **Feed the screen each dish's topping options.** The dish list the screen renders comes
  from `recipe_catalog`, which returns recipe headers and lines but no modifier groups;
  the intake route needs the current version's option ids, names, and price deltas so the
  picker can label and price each topping.
- **Teach `app.js` to post a topping list.** `order-add` currently posts a flat
  `scalarPayload` (repeated field names collapse to one), and `order-start` hardcodes
  `{channel, lines:[{recipe_id, plates}]}`. Both must collect the checked option ids into
  `modifiers: [...]`, and the dish select must swap in the chosen dish's toppings.
- **No API, service, database, or spec change.** The write path, validation, pricing,
  intake-time snapshot, stock deduction, and kitchen ticket already support toppings; this
  change only grows the screen's affordance for behavior that is already specified and
  implemented.

Out of scope, deliberately:

- **Editing toppings on a line already added.** `PATCH /api/orders/{id}/lines/{line_id}`
  stays plates-only; correcting a topping means removing the line and re-adding it, which
  is acceptable inside the edit window. Re-opening this would be an API + spec delta (the
  edit window is plates-only today), a separate change if the counter workflow ever needs
  it.
- **A system-enforced "max 5" toppings.** That is a menu convention, not a rule: the
  picker simply lists the dish's options, and the menu's topping group holds five, so
  "at most five" is true without the system enforcing it.

## Capabilities

### New Capabilities

None. The topping picker is the screen's surface for behavior the system already has —
it introduces no new durable behavior contract. The relevant behavior (modifiers as
catalog entities, options carrying price deltas, order lines snapshotting selections) is
specified by the `order-modifiers` capability, delivered as a delta in the
`order-intake-lifecycle` change; this change does not extend it.

### Modified Capabilities

None. No requirement of any existing capability changes. The picker changes what the
screen offers the clerk, not what the system's behavior contract says — the same line
priced the same way, recorded the same way, whether the toppings arrived through this
picker or through any other API client. Per the project's convention (change 6.1 built the
intake screen itself without a screen-level delta, and openspec specs here are kept at the
behavior level), this change opts out of a spec delta via `skip_specs: true` in
`.openspec.yaml`. Inventing a requirement here would only satisfy validation, not describe
a real change.

## Impact

- `src/app/ui/orders.py` — the intake route must supply the selected dish's topping
  options (likely a small read of the recipe version's modifier groups/options).
- `src/app/ui/templates/order_intake.html` — topping checkboxes on the start-order and
  add-line forms, swapped per dish.
- `src/app/ui/static/app.js` — `order-add` and `order-start` payloads collect `modifiers`;
  dish change reveals that dish's toppings.
- Possibly a topping-options read in `src/app/services/recipes.py` (or a dedicated query)
  if `recipe_catalog` is extended rather than bypassed.
- **Unaffected:** `src/app/api/orders.py`, `src/app/services/orders.py` (the write path
  already accepts `modifiers`), the database schema, and every living spec.
- Known edge, not a new risk: if a recipe version is re-saved between page load and submit,
  the checked option ids may belong to the superseded version and the API refuses them
  (404, "not a modifier of the recipe's version") — the version-pin invariant (INV-3)
  working as designed; the clerk re-loads and re-picks.
