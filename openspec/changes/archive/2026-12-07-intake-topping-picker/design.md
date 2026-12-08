# Design

## Context

See proposal.md — Why. The state that shapes the approach:

- **The write path is done.** `POST /api/orders` (`intake_order` → `_parse_lines`) and
  `POST /api/orders/{id}/lines` (`add_order_line`) already accept each line's `modifiers`
  (option ids), validate them against the version the line pins, snapshot the price
  deltas, and price the line. Validation, stock deduction, and the kitchen ticket all
  work. Nothing here touches them.
- **The screen has no picker.** `GET /orders` (`src/app/ui/orders.py`) renders dishes from
  `recipe_catalog`, which returns recipe headers and lines but **no modifier groups**. The
  start-order and add-line forms post only `recipe_id` + `plates`.
- **`app.js` cannot post a topping list today.** `orderPayload` hardcodes `order-start`'s
  body as `{channel, lines:[{recipe_id, plates}]}`, and `order-add` falls through to
  `scalarPayload` — a flat name→scalar map that collapses repeated field names to one and
  skips hidden inputs, buttons, and anything inside `.line`.
- **The screen's contract.** Every figure is server-rendered and re-read from the database
  after each write; forms post JSON to the endpoint that owns the operation; the screen
  holds no order state of its own (INV-1, FR-012). Any client-side behaviour must not
  invent a figure the database did not produce.
- **Constraints.** `recipe_catalog` is a shared contract (`GET /api/recipes`, the
  production picker, the reports table — SC-002: no screen builds its own dish list or
  cost). A line pins the recipe version in force (INV-3), and an option must belong to
  that version or the API refuses it.

## Goals / Non-Goals

**Goals:**

- The clerk selects a dish's topping options when adding a line — or when starting an
  order with its first line — and the selection rides the line's existing `modifiers`
  field.
- Toppings are per-dish, labelled with their price delta, and swap when the dish changes.

**Non-Goals:**

- Editing toppings on a line already added (`PATCH /lines/{id}` stays plates-only).
- A system-enforced "max 5" (menu convention; the picker lists whatever the dish offers).
- Any API, service, database, or spec change.
- Toppings on any screen other than order intake.

## Decisions

**D1 — Topping data comes from a dedicated intake-screen read, not `recipe_catalog`.**
The intake route reads the current version's modifier groups/options for the dishes it
renders (option id, name, price delta) and passes them to the template. *Why:*
`recipe_catalog` is a shared contract; bolting toppings onto every catalog row would
bloat it for the API, production, and reports consumers that never render a picker, and
would widen a contract this change does not need to touch. A focused read keeps SC-002
intact — it duplicates no dish list and no cost, only the customization catalog the
picker needs. *Alternative considered:* extend `recipe_catalog` (rejected — shared-contract
bloat, irrelevant payload for other consumers). The read must use the same version pin
(the version in force) the dish list uses, so the picker and the line cannot disagree.

**D2 — Toppings are server-rendered per dish and swapped by visibility, not fetched.**
The template renders, for each dish that has modifier groups, a hidden block of its
topping checkboxes (name + price delta, `value` = option id). On dish change, `app.js`
shows the selected dish's block and hides/unchecks the rest. *Why:* it keeps every figure
server-rendered (the screen's contract) — JS toggles visibility and reads checks, it never
produces a price or an id. *Alternatives considered:* (a) fetch toppings from the API on
dish change (rejected — adds a client-side data path and a figure the page did not render;
the screen has no such pattern); (b) a two-step "add dish, then add toppings" write
(rejected — toppings must be part of the single add-line POST, and line editing is a
Non-Goal). Because toppings are per-dish, changing the dish clears the previous dish's
checks — carrying them over would select options that do not belong to the new version.

**D3 — The order branches collect `modifiers`; topping inputs stay out of `scalarPayload`.**
`order-add` and `order-start` get dedicated handling in `orderPayload` that gathers the
checked topping inputs into `modifiers: [id, …]` (whole numbers, in DOM order). The
topping checkboxes are excluded from `scalarPayload` the same way `.line` internals
already are, so they never leak as a stray scalar key the endpoint would refuse. *Why:*
`scalarPayload` is shared by the stock, recipe, and other forms; teaching it to aggregate
repeated names into arrays would change behaviour for every form. A targeted collection in
the two order branches is the smaller blast radius. *Alternative considered:* generalise
`scalarPayload` for repeated names (rejected — affects unrelated forms).

**D4 — Both the start-order and add-line forms carry the picker.**
The same topping-block markup is rendered into both forms. *Why:* start-order adds the
first line, and there is no other way to give that first line toppings (line editing is a
Non-Goal); a picker on add-line alone would make the first dish un-topable. *Alternative
considered:* add-line only (rejected — inconsistent, and silently restricts the first
dish).

**D5 — No cap in the picker.** The checkboxes list the dish's options as-is; "max 5"
stays a menu convention honoured by the group holding five options. *Why:* enforcing it
in the UI would re-introduce, client-side, the very rule the proposal scopes out, and a
soft counter is a figure the database does not own. *Alternative considered:* disable
further checks past 5 (rejected — out of scope; revisit only if the convention ever needs
teeth).

## Risks / Trade-offs

- **[Stale option ids after a re-save]** If a recipe version is re-saved between page
  load and submit, a checked id may belong to the superseded version and the API refuses
  it (404, "not a modifier of the recipe's version"). → This is INV-3 working as designed;
  the clerk re-loads and re-picks. No mitigation needed beyond surfacing the refusal
  verbatim (app.js already shows `error.message`).
- **[Topping inputs leaking into the payload]** A checkbox named `modifiers` would be
  captured by `scalarPayload` as a single string. → D3 excludes topping inputs from
  `scalarPayload` and collects them explicitly; the endpoint's unknown-field refusal is
  the backstop.
- **[Page weight on a large menu]** Rendering every topping-capable dish's block hidden
  grows the page. → Only dishes with modifier groups render a block, and a dark-kitchen
  menu is small; revisit with lazy rendering only if the menu outgrows it.
- **[No JS test harness]** `app.js` is vanilla with no test runner, so the dish-swap and
  collection logic is not unit-tested. → Verify on the real intake screen (the surface
  that changed); the API behaviour the picker feeds is already covered by existing
  contract tests, so the new surface is the page, not the write path.
- **[Dish-swap surprises the clerk]** Changing the dish silently clears checked toppings.
  → Intended (toppings are per-dish); the swap is visible because the topping set changes
  with the dish.

## Migration Plan

None — UI-only and additive. No data migration, no API change, no rollback concern beyond
reverting the deploy; an order recorded before or after the change is shaped identically.
