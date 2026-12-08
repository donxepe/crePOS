# Proposal

## Why

crePOS records an order as a terminal sale at the counter, but real orders arrive
remotely — WhatsApp messages and Uber Eats — full of customizations ("sin cebolla",
"extra queso", "change fries for salad"). The current model cannot hold these orders
faithfully: there is no order state between "tapped" and "recorded", modifiers can only
be faked as separate products (which would show up as sellable dishes and corrupt sales
reports and stock), and once a sale is recorded there is no way to cancel or comp it.
The clerk transcribes each message into a client-side cart that vanishes on reload and
has no life beyond "recorded".

## What Changes

- Introduce a server-side `Order` entity with a delivery-shaped lifecycle:
  `received → accepted → fired → ready → handed off → paid → closed`, plus explicit
  `cancelled` and `comp` transitions carrying a reason, an actor, and a permission rule.
- Add channel attribution on the order (`whatsapp` / `uber_eats` / `counter`). All three
  are transcribed manually by the clerk on one intake screen; no external integration.
- Model modifiers as first-class catalog entities — modifier groups and options attached
  to a recipe version as an immutable snapshot — with a price delta and substitution
  support ("X for Y"). Modifiers are NOT separate products.
- Carry modifier selections on order lines with the price delta snapshotted at order
  time; a modifier that consumes ingredients (extra cheese) flows into production and
  stock deduction.
- Reframe sale recording as order settlement: paying an order writes the settlement
  (cash/transfer at handoff for WhatsApp; platform settlement for Uber Eats).
  **BREAKING** — the direct `POST /api/sales` counter flow is superseded by the order
  flow; there is one order model, not two parallel ones.
- Replace the client-side pending cart (feature 008) with the server-side open order:
  an order survives a page reload and session expiry, and the clerk can step away from
  the register mid-order.
- Out of scope: tables, courses, and ticket split/merge (dine-in-only concepts);
  Uber Eats Merchant API integration (manual transcription first, API later).

## Capabilities

### New Capabilities

- `order-lifecycle`: order intake by channel, the order state machine and its allowed
  transitions, cancellation and comp as explicit transitions with reason/actor/permission,
  and settlement (payment) recorded when the order is paid.
- `order-modifiers`: modifier groups and options as first-class recipe-version entities,
  their attachment to order lines, price deltas and substitutions snapshotted at order
  time, and ingredient consumption by modifiers.

### Modified Capabilities

None. `openspec/specs/` holds no living capabilities yet; `specs/001–008` are frozen
Spec Kit history (already implemented) and are not revised by this change.

## Impact

- **Models**: new `Order`, `OrderLine`, `OrderEvent` (transition log), `ModifierGroup`,
  `ModifierOption`; `Sale`/`SaleLine` reframed as the settlement record; a link from
  `ProductionEntry` to order lines so modifier ingredients deduct from stock.
- **API**: new order endpoints (create, transition, cancel/comp, settle); the direct
  `POST /api/sales` recording endpoint is superseded.
- **UI**: an order intake screen replaces the sales-page cart; kitchen tickets carry the
  modifiers of each line.
- **Database**: additive SQLite schema following the existing idempotent migration
  pattern in `app/models/__init__.py`; no migration tooling introduced.
- **Invariants preserved**: price snapshot at write time (INV-5), immutable recipe
  versions (INV-3), integer cents, stock deducted only via production (INV-1).
