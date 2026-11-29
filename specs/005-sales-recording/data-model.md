# Data Model: Sales Recording & Kitchen Tickets

**Feature**: `specs/005-sales-recording` | **Date**: 2026-12-05

Two entities, following the conventions every other crePOS entity follows:
integer minor units for quantities, integer cents for money, naive UTC
timestamps, CHECK constraints as the second line of defence, and snapshot
columns that never move once written (INV-3, INV-5).

## Sale

One recorded order at the counter.

| Column | Type | Rules |
|---|---|---|
| `id` | int PK | rowid; the ticket number printed on the kitchen ticket |
| `user_id` | int FK → `user.id` | attribution (FR-003); unknown staff account refused |
| `created_at` | datetime | naive UTC (`utc_now`); indexed — the sales list reads by date window (FR-007) |
| `payment_method` | enum text | exactly one of `CASH`, `CARD`, `TRANSFER`; stored as the member name |
| `total_cents` | int | Σ `sale_line.line_total_cents` at write time; `CHECK (>= 0)`; the amount charged (FR-002) |

`total_cents` is a snapshot sum of stored line values, never a re-multiplication:
a later recipe save with a new selling price cannot rewrite it (INV-5, exactly
as `production_entry.total_cost_cents` cannot).

## SaleLine

One dish of one sale. The primary key is the `(sale_id, recipe_version_id)`
pair: one dish appears at most once per sale, because `services/sales.py`
merges repeated taps on the same dish into one plate count before writing —
the same "one source, one line" rule a recipe version enforces (FR-014).

| Column | Type | Rules |
|---|---|---|
| `sale_id` | int FK → `sale.id` (PK) | cascade-free: sales are never deleted |
| `recipe_version_id` | int FK → `recipe_version.id` (PK) | the version in force at sale time, never repointed (INV-3) |
| `plates` | int | whole plates sold; `CHECK (>= 1)` — a plate is the smallest division of a dish (research R3) |
| `unit_price_cents` | int | the pinned version's `selling_price_cents` copied at sale time; `CHECK (>= 0)` |
| `line_total_cents` | int | `unit_price_cents × plates`, exact (both integers, so no rounding rule applies); `CHECK (>= 0)` |

## Relationships

- `Sale` 1—N `SaleLine`; lines ordered by `recipe_version_id` (the stable key).
- `SaleLine` N—1 `RecipeVersion`; the version carries the dish name, so a
  ticket and a receipt read the name through the same snapshot the sale pinned.
- `Sale` N—1 `User` (attribution).

## What a sale does NOT link to

No `StockMovement` rows. A sale is revenue, not a stock mutation: plates are
deducted when they are made (`services/production.py`, FR-008, INV-1), and the
printed ticket is what tells the kitchen to make them. Recording a sale writes
no movement and changes no balance (FR-008, SC-004).

## Migration

`create_schema` adds the two tables via `Base.metadata.create_all`; an existing
database gains them without touching any existing row. No rebuild is needed —
the new tables reference existing ones and nothing references them.
