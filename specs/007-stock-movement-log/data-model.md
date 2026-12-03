# Phase 1 Data Model: Stock Movement Log

Feature branch: `007-stock-movement-log` | Spec: [spec.md](./spec.md)

**No new entities, tables, columns, indexes or migrations.** The global log is a read surface over
the ledger shipped by features 001/005; the only schema-adjacent change is one additive service
read helper (below). All fields below are as shipped — this document fixes what the log may print
from them.

## Entities reused (unchanged)

### `StockMovement` (`src/app/models/movement.py`)

| Field | Type | Printed on the global log via `movement_fields` |
|-------|------|-----------------------------------------------|
| `id` | int PK (rowid) | newest-first order (`ORDER BY id DESC`); `data-movement-id` attribute |
| `ingredient_id` | int FK | scope for the join; exposed on the row so the template can link to `/ingredients/{id}` |
| `type` | `MovementType` enum (receipt / waste / correction) | row label (`span.movement-type`), `data-type` attribute |
| `quantity_signed` | int minor units, sign per `type` | displayed signed quantity (FR-003) |
| `unit_cost_cents` | int snapshot at entry (INV-5) | cost cell (or "no price recorded") |
| `price_unknown` | bool | the shared price-unknown marker, same rendering as the details page and the API |
| `user_id` | int FK | who entered it (FR-003), via the `User` join |
| `created_at` | datetime UTC | when, rendered in local time exactly as the details page and `/stock` render it |
| `source_ref` | str \| None | production-entry id / supplier note / waste reason; shown only when present |

### `Ingredient` (`src/app/models/ingredient.py`)

| Field | Type | Used by the global log for |
|-------|------|----------------------------|
| `id` | int PK | join key; exposed on each row as `ingredient_id` (the details-page link target) |
| `name` | str, unique | the ingredient name printed (and linked) on each log entry — the one column the current `LEDGER_COLUMNS` did not select |
| `unit_of_measure` | str | formatting key for the signed quantity (`format_quantity`) |
| `display_unit` | str \| None | the row's preferred display unit (`display_unit` / `display_quantity_signed`) |

### `User` (`src/app/models/user.py`)

| Field | Type | Used by the global log for |
|-------|------|----------------------------|
| `id` | int PK | join key; `user.id` in the row dict |
| `login_name` | str | `user.login_name` in the row dict |
| `display_name` | str | the "who entered it" cell (`span.movement-user`) |

`IngredientStock` is not read by the log (the balance table already shows balances); the log reads
only the movement history.

## New read path (additive, in `services/stock.py`)

### `global_movements(session, limit=200) -> list[dict]`

```text
select(StockMovement.id, type, quantity_signed,
       Ingredient.unit_of_measure, Ingredient.display_unit, Ingredient.name,
       StockMovement.unit_cost_cents,
       User.id, User.login_name, User.display_name,
       StockMovement.created_at, StockMovement.source_ref, StockMovement.price_unknown)
  join Ingredient on Ingredient.id = StockMovement.ingredient_id
  join User       on User.id = StockMovement.user_id
  order by StockMovement.id DESC          # rowid ⇒ history order, stable tiebreak
  limit 200                               # the bounded global log (research R1)
→ movement_fields(...) per row, then + name, + ingredient_id
```

- The `limit` defaults to 200 (`MAX_MOVEMENT_LIMIT`); the route passes the default. This is the
  only place the cap is applied, so the log's bound is a single, explicit value (research R1).
- Rows are formatted by the same `movement_fields` the details page and the API use, so the log
  cannot disagree with them (SC-003/SC-004 parity). `name` and `ingredient_id` are added only to
  the row dict in this helper; `movement_fields` itself is unchanged.
- Reading plain columns (not ORM entities) avoids constructing an entity per movement — the same
  approach the current ledger uses and the one that keeps the read cheap at ~55,000 rows (research R2).

## Page state & invariants

- **No server-side session or pagination state.** The log is a pure function of the database at
  render time — idempotent GETs; refreshing `/stock` is safe. A new movement appears on the next
  reload (the page never recomputes or silently rewrites figures).
- **FR-003/SC-004 invariant (restated)**: every figure the log prints comes from
  `movement_fields` output as stored; the log performs no arithmetic (no running sums, no
  recomputed balances). Each row therefore cannot disagree with the details page, the API, or the
  balance table.
- **Bounded log (research R1)**: the log prints the most recent 200 movements. Older movements are
  not lost — they remain reachable via the per-ingredient details pages (already paged at 50/page).
  The page shows no count of total movements and no pagination control for the global log.

## What does not change

- No movement type, sign rule, or cost-snapshot semantics (INV-5) are touched.
- The per-ingredient details page (`/ingredients/{id}`), its cursor paging, display-unit form, and
  unknown-id page are untouched.
- The balance table columns (ingredient, on hand, minimum, status), the low-stock badges, the
  filter controls, and the movement-entry / minimum cards are untouched except the single added
  `td.name` details link (research R4).
- The movement POST endpoints and `movements_for` are untouched.
