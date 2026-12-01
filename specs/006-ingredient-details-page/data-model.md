# Phase 1 Data Model: Ingredient Details Page

Feature branch: `006-ingredient-details-page` | Spec: [spec.md](./spec.md)

**No new entities, tables, columns, indexes or migrations.** The page is a read
surface over the ledger shipped by features 001/005; the only schema-adjacent
change is two additive service read helpers (below). All fields below are as
shipped — this document fixes what the page may print from them.

## Entities reused (unchanged)

### `Ingredient` (`src/app/models/ingredient.py`)

| Field | Type | Used by page for |
|-------|------|------------------|
| `id` | int PK | URL path param; form action target |
| `name` | str, unique | page heading (row name as stored — FR-001) |
| `unit_of_measure` | str | display-unit option set lookup key (`DISPLAY_UNITS[...]`) |
| `min_stock_quantity` | int minor units | not printed on this page (stays a `/stock` concern) |
| `display_unit` | str \| None | selected option in the relocated form; `None` ⇒ registered unit is shown |

### `IngredientStock` (`src/app/models/ingredient.py`)

| Field | Type | Used by page for |
|-------|------|------------------|
| `ingredient_id` | int PK/FK | join key for `get_ingredient_row` |
| `quantity` | int minor units, default 0 | the "current stored balance" line (FR-001), formatted exactly as `/stock`/API format it — never recomputed from the ledger on this surface |

### `StockMovement` (`src/app/models/movement.py`)

| Field | Type | Printed on page via `movement_row` |
|-------|------|------------------------------------|
| `id` | int PK (rowid) | newest-first order + `before=` cursor value |
| `ingredient_id` | int FK | scope filter |
| `type` | `MovementType` enum (receipt / waste / correction, per 005 sales-ledger reuse) | row label |
| `quantity_signed` | int minor units, sign per `type` | displayed quantity + sign cue (FR-001) |
| `unit_cost_cents` | int snapshot at entry (INV-5) | cost cell as printed on `/stock` (SC-003 parity) |
| `price_unknown` | bool | the shared price-unknown marker, same rendering as other surfaces |
| `user_id` | int FK | who entered it (FR-001), via the `user` relationship |
| `created_at` | datetime UTC | when, rendered in local time exactly as `/stock` renders it |
| `source_ref` | str \| None | production-entry id / supplier note / waste reason |

Relationships: `StockMovement.ingredient` and `StockMovement.user` — both eager-
loaded (`joinedload`) by the shared query; unchanged.

## New read paths (additive, in `services/stock.py`)

### `movements_for(session, ingredient_id, *, before=None, limit=None) -> list[dict]`

```text
select(StockMovement)
  options(joinedload(ingredient), joinedload(user))
  where StockMovement.ingredient_id == ingredient_id
  order by StockMovement.id DESC          # rowid ⇒ history order, stable tiebreak
  [where StockMovement.id < before]       # cursor: strictly older pages only (FR-002)
  [limit N]
→ movement_row(entity) per row            # identical dict shape to GET /api/ingredients/{id}/movements
```

- Cursor semantics identical to the API's `before=` (research R2): a movement id;
  pages are strictly earlier, never overlapping, and walking pages returns the
  whole ledger exactly once.
- The page calls it with `limit = DETAILS_PAGE_SIZE + 1` (=51) and discards the
  probe row (research R3).

### `get_ingredient_row(session, ingredient_id) -> dict | None`

One-row version of the join behind `list_stock`, formatted by the same
`ingredient_row`: returns the same field names `/stock` rows carry (`id`, `name`,
`unit_of_measure`, `display_unit`, `quantity`, `display_quantity`, …), or `None`
when the id does not exist (drives the unknown-id branch, research R4).

## Page state & invariants

- **No server-side session or pagination state.** A page is a pure function of
  `(ingredient_id, before)` — idempotent GETs; refreshing any ledger page is safe
  and shareable as a plain URL.
- **FR-003/SC-002 invariant (restated)**: every figure the page prints comes from
  `get_ingredient_row` or `movement_row` output as stored; the page performs no
  arithmetic (no running sums, no recomputed balances). The balance line and each
  row therefore cannot disagree with `/stock`, the API, or each other.
- **Validation**: `before` on the HTML page must be a positive integer movement id;
  absent ⇒ newest page. Malformed hand-typed values degrade to the newest page (the
  rendered links only ever contain valid ids) — recorded in contracts/pages.md;
  the API endpoint's strict `VALIDATION_ERROR` behavior is untouched.
- **Display-unit write path** (unchanged endpoint, relocated form):
  `PATCH /api/ingredients/{id}` with JSON body `{"display_unit": <str>}` where the
  value must be a sub-unit of the ingredient's fixed `unit_of_measure`; refusals
  keep today's error envelope and the select reverts (page reload after failure).

## What does not change

- No movement type, sign rule, or cost-snapshot semantics (INV-5) are touched.
- `/stock`'s inline ledger (`RECENT_MOVEMENTS = 20` + totals + raw-ledger link),
  R6 below-minimum disclosure, and FR-012 confirmation flow are untouched except
  the two permitted diffs (display-form removal, row link — research R7).
