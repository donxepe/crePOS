# Tasks

## 1. Topping picker on the intake screen

- [x] 1.1 Feed the intake route each rendered dish's topping options — option id, name,
  price delta — from a dedicated read of the version in force, **not** the shared
  `recipe_catalog` (design D1), and render a hidden topping-checkbox block per
  topping-bearing dish into **both** the start-order and add-line forms (design D2, D4);
  verify: an integration test extending `tests/integration/test_order_intake_ui.py`
  creates a dish carrying a toppings modifier group and asserts `GET /orders` prints one
  checkbox per option (value = option id, label = name + price delta) in both forms, and
  no topping block for a dish without a group.
- [x] 1.2 Collect the checked topping ids into `modifiers: [...]` on `order-add` and
  `order-start`, keeping topping inputs out of `scalarPayload`'s flat capture (design D3);
  verify: on the real intake screen, selecting toppings and submitting posts the checked
  option ids in the line's `modifiers` — observable in the created order — with no
  unknown-field refusal.
- [x] 1.3 Swap topping blocks when the dish select changes, hiding and unchecking the
  previous dish's toppings (design D2); verify: on the real intake screen, changing the
  dish reveals the new dish's toppings and clears any checks carried over from the
  previous dish.
- [x] 1.4 Add the changelog entry (newest first) and the user-guide note for the topping
  picker; verify: `docs/changelog.md` gains a top section describing the picker in user
  terms, per the constitution's Definition of Done.

## 2. Integration verification

- [x] 2.1 Exercise the whole feature end-to-end on the real screen: start an order and add
  a build-your-own crepe (a base dish plus a five-topping group at +$10 each) with three
  toppings selected; verify: the order line records the three toppings, the charged total
  is base + 3 × $10 per plate, and the kitchen ticket prints them (Principle III). The
  write path's own contract (option validation, price deltas, intake-time snapshot,
  duplicate/unknown refusals) is already covered by `tests/contract/test_orders_lines_contract.py`;
  this checks the picker feeding it.

## Workflow follow-up

- Archive the change once the project's review requirements are satisfied
  (`openspec archive intake-topping-picker`).
- Verify the archived result.
