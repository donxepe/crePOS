# Data Model: Edit Order Before Recording Sale

**Feature**: `specs/008-edit-sale-order` | **Date**: 2026-12-03

This feature adds **no server-side entities and no schema change**. The
recorded `Sale` / `SaleLine` (feature 005) are unchanged: editing happens on
the client's pending order, and the server still snapshots prices at recording
time. What is new is the client-side pending-order state and its persisted
form.

## PendingOrder (client state, existing — extended)

The in-progress order in `app.js`, keyed by recipe id in a `Map` (insertion
order = tap order; editing never reorders — spec edge case).

| Field | Type | Rules |
|---|---|---|
| `lines` | `Map<recipe_id, Line>` | one line per dish (FR-003); re-tapping increments the existing line |
| `payment_method` | one of `CASH`, `CARD`, `TRANSFER` | the form's select value; persisted with the order |

## Line (client state, existing — extended)

| Field | Type | Rules |
|---|---|---|
| `recipe_id` | int | the dish's id; stable identity of the line |
| `name` | string | dish name shown when tapped (rendered from snapshot on restore) |
| `price_cents` | int | price shown when the dish was tapped; display only — the charged amount is the server's snapshot at recording (FR-009) |
| `plates` | int | whole, ≥ 1 (FR-007); decrease at 1 removes the line; no control can produce 0, negative, or fractional |

**State transitions**: tap → new line (plates 1) or existing line +1;
increase → plates +1; decrease → plates −1, or line removed when plates was 1
(FR-007); remove → line deleted; clear → all lines deleted; record → order
becomes a server `Sale` and the pending order is destroyed (cart emptied,
persisted entry deleted — FR-011 scenario 4).

## PersistedPendingOrder (sessionStorage entry, new)

Written after **every** pending-order change; deleted when the cart is empty,
on successful record, and on clear. Survives reload and same-tab navigation
(including the expired-session sign-in round-trip); dies with the browser tab
(FR-011 lifetime, spec assumption).

| Field | Type | Rules |
|---|---|---|
| storage key | `crepos-cart:/sales` | one entry per device per tab; private mode / storage disabled ⇒ persistence off, page still works |
| `lines` | array of `{recipe_id, name, price_cents, plates}` | snapshot values as left; restore renders these **without** requiring the dish button to exist (spec edge case: a deleted dish's line stays visible and recording is refused server-side naming it) |
| `payment_method` | string or null | restored into the select when present |

Validation on restore: entries that fail to parse, or whose `plates` is not a
whole number ≥ 1, are discarded (the entry is deleted and the cart starts
empty) — a corrupt store must never record a wrong order.

## Relationships

- `PendingOrder` → `Sale`: one-shot at recording. The posted payload stays
  `{lines: [{recipe_id, plates}], payment_method}` (feature 005 contract,
  unchanged); `name`/`price_cents` never leave the device.
- `PersistedPendingOrder` mirrors `PendingOrder` exactly; it is deleted, not
  updated, once the order leaves the pending state.
