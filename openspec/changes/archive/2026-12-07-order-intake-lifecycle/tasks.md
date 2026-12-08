# Tasks

## 1. Foundation schema (additive, idempotent)

- [x] 1.1 Add `ModifierGroup` and `ModifierOption` entities attached to `RecipeVersion`
  (whole-cent `price_delta_cents`, optional ingredient-consumption rows), following the
  additive idempotent migration pattern in `app/models/__init__.py`; verify: schema test
  creates the tables and `create_schema` is idempotent on an existing database.
- [x] 1.2 Add `Order`, `OrderLine`, and `OrderEvent` entities with `channel` and
  `status` enums and CHECK constraints (plates ≥ 1, non-negative money); verify: schema
  test asserts the tables, enum values, and that a constraint-violating row is refused.
- [x] 1.3 Add `User.role` (clerk/manager) with a migration backfilling existing users to
  `manager`, nullable `sale.order_id` and `production_entry.order_line_id` foreign keys,
  and a `PLATFORM` payment method; verify: migration test upgrades an existing database
  and a fresh one, and pre-existing `Sale` rows stay valid.

## 2. Modifier catalog

- [x] 2.1 Extend recipe-version save/edit to carry modifier groups and options as an
  immutable snapshot, where editing a modifier creates a new version; verify: unit test
  shows a saved version snapshots its modifiers and that editing leaves earlier versions
  and the order lines referencing them unchanged.

## 3. Order lifecycle service

- [x] 3.1 Implement order intake: create an `Order` in `received` with its channel and
  snapshotted lines (recipe version and unit price in force at intake), refusing an
  unknown channel, an empty order, and a plate count below one; verify: unit tests cover
  the happy path and each refusal storing nothing.
- [x] 3.2 Implement editing open order lines (add, remove, adjust plate count) while the
  order is `received` or `accepted`, and refusing edits once `fired`; verify: unit tests
  cover an edit before firing and a refusal after firing.
- [x] 3.3 Implement transitions along the allowed forward path with an `OrderEvent`
  appended per transition, refusing a skipped state; verify: unit tests cover each
  allowed transition and a `received → paid` skip refusal.
- [x] 3.4 Implement cancellation with a required reason and actor: a clerk before
  `fired`, a manager at or after `fired`, refused at or after `handed_off`; verify: unit
  tests cover each permission boundary and the missing-reason refusal.
- [x] 3.5 Implement comp (manager, unpaid only) as an `OrderEvent` carrying the comped
  scope and amount, with the charged total computed as Σ line totals − Σ comp amounts;
  verify: unit tests cover comping a line and a whole order, and refusal once `paid`.
- [x] 3.6 Implement settlement on `paid`: write a `Sale` referencing the order with the
  charged amount and method (`CASH`/`CARD`/`TRANSFER` for whatsapp/counter, `PLATFORM`
  for uber_eats); verify: unit tests cover each channel and the refusal without a valid
  method.

## 4. Order API and persistence

- [x] 4.1 Mount the order endpoints (create, get, list by channel/state, transition,
  cancel, comp, settle) as thin adapters over the service with the shared error envelope;
  verify: contract tests cover the request/response shapes and each refusal's envelope.
- [x] 4.2 Persist the open order server-side so a page reload and a session expiry both
  restore the in-progress order; verify: integration test restores an open order after a
  reload and after signing in again.

## 5. Modifiers on orders, production, and tickets

- [x] 5.1 Record modifier selections on order lines with their deltas snapshotted at
  intake (including a substitution option) and include them in the charged total;
  verify: unit tests show a +50-cent option raising the total, a zero-delta option not
  changing it, and a substitution recorded on the line.
- [x] 5.2 Link `ProductionEntry` to an order line so a linked entry's consumption
  includes the selected options' ingredient rows, while unlinked batch production is
  unchanged; verify: unit tests show "extra cheese" deducting cheese and "no onions"
  deducting nothing extra.
- [x] 5.3 Show the selected modifiers per line on the kitchen ticket; verify: a ticket
  test shows the dish name plus its modifiers for a fired modified order.

## 6. Intake UI and clean cutover

- [x] 6.1 Build the order intake screen (build/edit the open order, choose channel,
  fire, cancel/comp, settle) meeting the app's accessibility bar; verify: browser
  walkthrough of intake → fire → settle.
- [x] 6.2 Remove `POST /api/sales` and the 008 client-side cart, migrating the sales UI
  to the intake screen with no remaining callers; verify: the old endpoint is gone, no
  code references the cart store, and the migrated tests pass.
- [x] 6.3 Add the changelog entry and user docs for the order lifecycle, channels,
  modifiers, and cancel/comp; verify: changelog and docs describe the user-visible
  behavior in user terms.

## 7. Integration verification

- [x] 7.1 Exercise the end-to-end flows: a whatsapp intake → fire → ready → handed off →
  paid (settlement) carrying a modifier, plus a cancellation path and a comp path;
  verify: integration tests cover at least one full flow per capability (Principle III).

## Workflow follow-up

- Archive the change once the project's review requirements are satisfied
  (`openspec archive order-intake-lifecycle`).
- Verify the archived result.
