# Design

## Context

See `proposal.md` — Why. Today an order is a terminal `Sale` written in one
transaction with its payment and total; the kitchen works from a print-only ticket
(`services/sales.py::ticket_lines`) and logs production independently, the only
stock-deduction path (INV-1). Prices are snapshotted at write time (INV-5) and recipe
versions are immutable (INV-3). There are no roles (`User` has none), no tables, no
modifiers, and the 008 pending cart is client-side only. SQLite is the single writer,
deployed on the kitchen LAN. The living spec root is `openspec/specs/` (currently
empty); `specs/001–008` are frozen history and are not touched.

This change exercises constitution Principles II (test-first), III (integration
coverage), and IV (clean cutover — the direct sale-recording endpoint is migrated, not
shimmed). It relaxes none.

## Goals / Non-Goals

**Goals:**
- A mutable, server-side `Order` that carries channel, state, lines, and an auditable
  transition log, with cancellation and comp as explicit, permission-gated transitions.
- Modifiers as first-class, version-scoped catalog entities with price deltas and
  optional ingredient consumption, flowing correctly into reports and stock.
- `Sale` reframed as the settlement record produced when an order is paid.

**Non-Goals:**
- Tables, courses, ticket split/merge (dine-in only).
- Uber Eats Merchant API integration and fee/net-revenue accounting (manual
  transcription now; platform settlement recorded, fees later).
- An in-app kitchen board; tickets stay print-only (now carrying modifiers).

## Decisions

### D1. Separate `Order` from `Sale`
An `Order` (with `OrderLine` and an append-only `OrderEvent` log) becomes the mutable
unit of work; `Sale` becomes the settlement row written when the order reaches `paid`,
referencing the order via a new nullable `sale.order_id`.
*Why:* `Sale` is a revenue record with payment and total fixed at write time; bolting a
mutable status onto it would violate INV-5 and the "recorded sale is final" guarantee.
Separating the two keeps revenue immutable while the order lives.
*Alternative considered:* add a `status` column to `Sale` and mutate it. Rejected — it
conflates the mutable order with the immutable receipt and breaks existing report
queries that treat every `Sale` as settled revenue.

### D2. State machine = status column + event log, enforced in the service
`Order.status` holds the current state; every transition appends an `OrderEvent`
(actor, reason, from→to, timestamp) in the same `BEGIN IMMEDIATE` transaction. The
allowed forward path is `received → accepted → fired → ready → handed_off → paid →
closed`; `cancelled` is terminal and reachable from `received`/`accepted`/`fired`.
```
received --> accepted --> fired --> ready --> handed_off --> paid --> closed
   |            |            |
   +------------+------------+--> cancelled   (reason + actor + permission)
```
*Why:* mirrors the existing `StockMovement` append-only pattern; transitions are
auditable and the current state stays queryable. SQLite `CHECK` constraints cannot
express cross-row transitions, so the service is the enforcement point, with the status
enum as the database's second line of defence.
*Alternative considered:* full event-sourcing (replay events to derive state). Rejected
as over-engineered — a status column plus an event log is the boring, sufficient choice.

### D3. Roles on `User`
Add `User.role` (`clerk` | `manager`). Manager-only: cancelling at/after `fired`, and
comping. Existing accounts migrate to `manager` so no current user is locked out; new
accounts default to `clerk`.
*Why:* the system has no permission model today; a role column is the smallest testable
gate. *Alternative:* a per-transition manager PIN. Rejected — more surface for the same
effect; a PIN can be added later without changing the model.

### D4. Channel is an enum on the order; one manual intake screen
`Order.channel` ∈ {`whatsapp`, `uber_eats`, `counter`}. All three are transcribed by the
clerk on a single intake screen; no external integration.
*Why:* the flows are identical (read message → build order); separate screens would
duplicate code. Channel drives settlement and reporting, so it is stored, not inferred.

### D5. Settlement and comp keep price snapshots immutable
`PaymentMethod` gains a `PLATFORM` member used only for `uber_eats` settlement;
`whatsapp`/`counter` keep `CASH`/`CARD`/`TRANSFER`. A comp is an `OrderEvent` carrying
the comped scope and amount — it is **not** a mutation of `OrderLine`. The order's
charged total is computed as Σ(line totals) − Σ(comp amounts) at settlement.
*Why:* preserves INV-5 (snapshots never rewritten) while allowing revenue adjustment;
the receipt shows the comp rather than hiding it.

### D6. Modifiers attach to `RecipeVersion`; consumption flows through production
`ModifierGroup` and `ModifierOption` are snapshotted onto a `RecipeVersion` (immutable,
INV-3): editing a modifier creates a new version. An option carries `price_delta_cents`
(integer) and optional ingredient-consumption rows (ingredient + quantity, mirroring
`RecipeLine`). `OrderLine` records selected options with their deltas snapshotted at
intake. `ProductionEntry` gains a nullable `order_line_id`; when the kitchen logs
production against an order line, the entry's consumption = the version's lines **plus**
the selected options' ingredient rows. Unlinked (batch) production is unchanged.
*Why:* modifiers are not products, so they never appear as dishes or sales; ingredient
consuming options ("extra cheese") deduct through the one stock path (INV-1).
*Alternative considered:* model consumption as sub-recipe `RecipeLine`s. Rejected — that
conflates catalog composition with order-time customization and would make modifiers
costable as dishes.

### D7. Editable until fired, then immutable
Lines are editable while the order is `received`/`accepted`; at `fired` they are frozen
(post-firing adjustment is only manager comp/cancel). This carries 008's edit behavior
onto the server-side order and fixes its reload/session-expiry limits (D8).

### D8. Server-side open order replaces the 008 client cart
The intake screen creates/updates a real `Order`; reload and re-sign-in restore it from
the server. The 008 localStorage cart mechanism is removed in the same change (clean
cutover, Principle IV) — no compatibility shim.

### D9. Direct sale recording is migrated, not kept
`POST /api/sales` is superseded by the order endpoints (create, transition, cancel/comp,
settle). The sales UI moves to the order intake screen. Every caller migrates in this
change; no dual paths.

## Risks / Trade-offs

- [Concurrent edits of one open order on LAN SQLite] → `BEGIN IMMEDIATE` serializes
  writers; last-write-wins with no merge. Accepted for a single-kitchen deployment; a
  per-order optimistic lock can be added later without changing the model.
- [Modifier ingredient consumption complicates costing] → only production entries linked
  to an order line expand modifier consumption; base recipes and unlinked batches are
  unaffected, keeping existing cost reports stable.
- [New role model could lock out existing staff] → all current accounts migrate to
  `manager`; only new accounts start as `clerk`.
- [Removing `POST /api/sales` is breaking] → clean cutover per Principle IV; the UI and
  any tests are migrated in the same change, so no caller is left on the old path.
- [Uber Eats fees are not modeled] → platform settlement is recorded as-is; fee/net
  accounting is an explicit later change, not silently dropped.

## Migration Plan

1. Additive schema via the existing idempotent pattern in `app/models/__init__.py`:
   new tables `order`, `order_line`, `order_event`, `modifier_group`,
   `modifier_option` (+ option ingredient links); new columns `user.role`,
   `sale.order_id` (nullable), `production_entry.order_line_id` (nullable); new enums
   for channel, status, role, and the `PLATFORM` payment method.
2. Backfill: existing `User` rows → `role=manager`. Existing `Sale` rows stay valid
   (`order_id` nullable; they predate orders).
3. Code cutover: add order endpoints and the intake screen; migrate the sales UI;
   remove `POST /api/sales` and the 008 client cart.
4. Rollback: the schema is additive, so the previous build still reads existing tables;
   a full rollback is a redeploy of the prior version (the removed endpoint is not
   shimmed, so rollback is code-level, not data-level).

## Open Questions

- Exact trigger that moves an order `paid → closed` (archive vs. manual) — deferrable;
  does not change the specs or task breakdown.
- Whether `accepted` requires an explicit customer confirmation or is clerk discretion —
  deferrable.
- In-app kitchen board vs. continued print-only tickets — print-only for now; a board is
  a later change.
