# HTTP API Contract: Dark Kitchen Management

**Feature**: `specs/001-dark-kitchen-management` | **Date**: 2026-11-10

JSON over HTTP, served by the same process as the server-rendered UI. All
quantities are decimal strings in the ingredient's unit of measure (e.g.,
`"8.500"`); money is a decimal string in the configured currency (e.g.,
`"2.04"`). Times are ISO-8601 with offset.

The decimal string renders the stored minor-unit integer, which is
authoritative: 3 dp for quantities, 2 dp for money, and no arithmetic is ever
performed on the rendered string.

`quantity` and `quantity_signed` are always in the ingredient's fixed registered
`unit_of_measure`. The `display_*` fields render the same stored minor-unit
integer in the ingredient's preferred display unit (`display_unit`, a sub-unit
of the registered unit — grams for kg, millilitres for litres); with no
preference set, `display_unit` equals `unit_of_measure` and the display strings
equal the registered ones. A display preference changes only rendering: it never
moves stock, changes a price, or rewrites history.

## Error format

Every non-2xx response:

```json
{
  "error": {
    "code": "INSUFFICIENT_STOCK",
    "message": "Cannot log production: stock insufficient for 2 ingredients.",
    "details": [
      {"ingredient_id": 3, "name": "Flour", "available": "8.500", "required": "10.000"}
    ]
  }
}
```

Error codes used by this API: `VALIDATION_ERROR` (400), `MISSING_PRICE` (400),
`UNAUTHORIZED` (401), `NOT_FOUND` (404), `INSUFFICIENT_STOCK` (409).

## Auth

| Method | Path | Request | Success |
|---|---|---|---|
| POST | `/auth/login` | `{login_name, password}` | 200, sets session cookie |
| POST | `/auth/logout` | — | 204 |
| GET | `/auth/me` | — | 200 `{user: {id, login_name, display_name}}` |

All other endpoints require a valid session (else `UNAUTHORIZED`).

The session cookie is `HttpOnly`, `SameSite=Lax`, and `Secure` behind TLS. Every
state-changing request MUST carry an `Origin` matching the configured base URL;
a mismatch returns `UNAUTHORIZED`.

## Ingredients & stock

| Method | Path | Request | Success |
|---|---|---|---|
| GET | `/api/ingredients?low_stock=true\|false\|all` | — | 200 array of `{id, name, unit_of_measure, quantity, min_stock_quantity, is_low_stock, display_unit, display_quantity, display_min_stock_quantity}` (FR-004) |
| POST | `/api/ingredients` | `{name, unit_of_measure, min_stock_quantity?}` | 201 ingredient (creates balance row at 0) |
| PATCH | `/api/ingredients/{id}` | subset of `{name, min_stock_quantity, display_unit}` | 200 updated ingredient. `unit_of_measure` is rejected with `VALIDATION_ERROR` (immutable by design); `display_unit` must be a sub-unit of `unit_of_measure` (kg→kg/g, L→L/mL, pieces→pieces) and only changes how quantities are rendered, never the stored balance |
| POST | `/api/ingredients/{id}/receipts` | `{quantity, total_cost \| unit_cost, supplier?}` | 201 movement; quantity > 0, cost >= 0 (FR-002). Exactly one of `total_cost` (what was paid for the whole delivery) or `unit_cost` (price per unit) is required; the stored unit cost is `total_cost ÷ quantity` rounded half-up to a whole cent when `total_cost` is sent. If the ingredient has no price row yet, the derived `unit_cost` also becomes its first `IngredientPrice` row (FR-014) |
| POST | `/api/ingredients/{id}/waste` | `{quantity, reason}` | 201 movement of type WASTE (FR-003); blocks on shortage per INV-4 |
| POST | `/api/ingredients/{id}/corrections` | `{delta, reason}` | 201 signed movement; `delta` MAY be negative, but the resulting balance MUST stay `>= 0` (INV-4) — otherwise `VALIDATION_ERROR` |
| GET | `/api/ingredients/{id}/movements?before=<cursor>&limit=` | — | 200 newest-first array of `{id, type, quantity_signed, unit_cost, user, created_at, source_ref, display_unit, display_quantity_signed}` (FR-005) |

## Prices

| Method | Path | Request | Success |
|---|---|---|---|
| POST | `/api/ingredients/{id}/prices` | `{unit_cost, effective_from?}` (defaults: now) | 201 price row; appends only (FR-009, INV-2) |
| GET | `/api/ingredients/{id}/prices` | — | 200 array newest-first `{unit_cost, effective_from}` |

## Recipes

A recipe line names **one** source: a purchased ingredient (`ingredient_id`, quantity in
that ingredient's unit) or another recipe (`recipe_id`, quantity as a whole number of
*plates* of that dish). Nesting is resolved server-side into leaf ingredients for cost,
requirements and production, so a dish that takes a "Crepa base" is charged the flour,
milk and eggs that base is made of. The save snapshots the nested dish's version in
force, so editing it later cannot reprice a version already saved (FR-007, INV-3).

| Method | Path | Request | Success |
|---|---|---|---|
| GET | `/api/recipes` | — | 200 array of recipe headers with current version summary, `cost_per_batch`, `cost_per_plate` and `margin` at the prices in force now (FR-010/FR-011) |
| POST | `/api/recipes` | `{name, plates_per_batch, selling_price, lines: [{ingredient_id \| recipe_id, quantity_per_batch}]}` | 201 recipe at version 1 (FR-006); rejects `MISSING_PRICE` naming any ingredient the recipe is finally made of — directly or nested — that has no recorded price (FR-014); rejects a line naming both sources, or neither, and a `recipe_id` with no saved version |
| PUT | `/api/recipes/{id}` | same body as POST minus name changes optional; **any save creates a new version** (FR-007, INV-3) | 201 `{recipe_id, version: N+1}` |
| GET | `/api/recipes/{id}/versions` | — | 200 array of version summaries with `created_at`, `cost_per_batch` and `cost_per_plate` computed from the price in force at `created_at` (not today's price). Each line carries `kind` (`"ingredient"` or `"recipe"`), `name`, `unit_of_measure` and `quantity_per_batch`; a nested line also carries `recipe_id` and `sub_recipe_version`, and its unit is `plates` |
| POST | `/api/recipes/{id}/requirements` | `{plates}` | 200 `{plates, batches, required: [{ingredient_id, quantity}], estimated_cost}` — nested dishes are expanded to the ingredients they are made of (a dish has no stock balance, so it is never a requirement), and an ingredient reached twice is listed once with the quantities summed; quantities use the same round-up rule as production deduction (INV-6), so the projection equals what logging will actually take; cost at current prices (FR-008) |

## Production & reports

| Method | Path | Request | Success |
|---|---|---|---|
| POST | `/api/production` | `{recipe_id, plates}` (uses recipe's current version; the resulting entry pins that version) | 201 production entry with line costs and `total_cost`; creates stock movements atomically. On shortage: 409 `INSUFFICIENT_STOCK` and **no state change** (user story 3, V-1) |
| GET | `/api/production?from&to` | — | 200 array of production entries newest-first |
| GET | `/api/summaries/period?from&to` | — | 200 `{production_cost_by_dish: [{dish, plates, cost}], waste: {quantity_by_item, total_value}, movement_totals: {received, produced, wasted, corrected}, ending_stock_value}` (FR-012). All figures from entry-time snapshots; price changes after `from` do not alter the result (INV-5) |

## Conformance requirements (contract tests, constitution Principle III)

- Response shapes above are guaranteed stable for a given major version.
- `GET /api/ingredients?low_stock=all` plus each item's movement history MUST
  reconcile exactly: `quantity == initial + Σ quantity_signed`.
- A rejected `POST /api/production` leaves zero observable state change; the
  same holds for a recipe save rejected with `MISSING_PRICE`.
- For a batch share that does not divide evenly, `quantity_used` is the
  rounded-up value and the stored movement equals it exactly — no residue is
  dropped (INV-6).
- A correction with a negative `delta` succeeds while the balance stays `>= 0`
  and fails with `VALIDATION_ERROR` when it would not.
- A state-changing request with a mismatched `Origin` is rejected
  `UNAUTHORIZED`.
