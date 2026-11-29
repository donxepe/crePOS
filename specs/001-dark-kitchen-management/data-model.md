# Data Model: Dark Kitchen Management

**Feature**: `specs/001-dark-kitchen-management` | **Date**: 2026-11-10

Numeric conventions (research R3): money is integer cents; quantities are
integers in minor units per the ingredient's fixed unit of measure —
`UNIT_SCALE` = 1_000_000 mg per kg, 1_000 mL per L, 1 per piece. Surfaced with
2 dp (money) / 3 dp (quantities). "Decimal in services, integers at rest" — no
floats anywhere in persistence.

**INV-6 rounding (research R3)**: consumed quantities round **up** to the minor
unit, money rounds **half-up** to cents, totals sum already-rounded line values.
The rounded value is what is written to the line/movement row, so no residue is
ever discarded and INV-1 stays exact.

## Entities

### User
| Field | Type | Notes |
|---|---|---|
| id | int pk | |
| login_name | text unique | attribution key for all writes |
| display_name | text | shown in movement history |
| password_hash | text | session login; see research R7 |
| created_at | timestamptz | |

### Ingredient
One row per physical stock item (flour, butter…).
| Field | Type | Notes |
|---|---|---|
| id | int pk | |
| name | text unique | |
| unit_of_measure | text | fixed for the ingredient's lifetime (kg, L, pieces); changing it would break movement history — no edit path exists in v1 |
| min_stock_quantity | quantity int | low-stock threshold (FR-004); >= 0; editable |

### IngredientStock
Materialized balance (research R5).
| Field | Type | Notes |
|---|---|---|
| ingredient_id | int pk, fk → Ingredient | 1:1 with Ingredient |
| quantity | quantity int | MUST be >= 0 at all times |

**Invariant INV-1**: `IngredientStock.quantity` equals the sum of signed
quantities across that ingredient's StockMovement rows. Enforced by updating
both in one transaction via the single mutation path; verified by a contract
test on every integration run (SC-002/FR-005).

### IngredientPrice
Append-only effective-dated price history (research R4, FR-009).
| Field | Type | Notes |
|---|---|---|
| id | int pk | |
| ingredient_id | int fk | |
| unit_cost_cents | int | >= 0; cost per one full unit of measure |
| effective_from | timestamptz | current price = max(effective_from) per ingredient |

**Invariant INV-2**: rows are never updated or deleted — only appended.

**First price capture**: the first receipt of an ingredient that has no price row
yet records its first `IngredientPrice` row from the receipt's `unit_cost`, so a
newly bought ingredient is immediately usable in a recipe (FR-014, SC-004).
Later receipts only append price rows when the cost differs.

### Recipe
| Field | Type | Notes |
|---|---|---|
| id | int pk | |
| name | text unique | the dish (e.g., "Crêpe Classique") |
| current_version_id | int fk → RecipeVersion | repointed on each save |

### RecipeVersion
Immutable snapshot of how a recipe looks at one point in time (research R6, FR-007).
| Field | Type | Notes |
|---|---|---|
| id | int pk | |
| recipe_id | int fk | versions share recipe name; `version` strictly increases per recipe |
| version | int | 1-based |
| plates_per_batch | int >= 1 | batch definition (FR-008) |
| selling_price_cents | int >= 0 | per plate (FR-011 margin input) |
| created_at | timestamptz | |

**State transition**: `created → superseded` (superseded when a newer version is
saved; flag derived, not stored). **Invariant INV-3**: no UPDATE/DELETE on
RecipeVersion or RecipeLine rows after creation.

**Cost derivation**: `cost_per_batch = Σ round_half_up(unit_cost_cents ×
quantity_per_batch ÷ UNIT_SCALE)`;
`cost_per_plate = round_half_up(cost_per_batch ÷ plates_per_batch)`;
`margin = selling_price_cents − cost_per_plate` (negative is reported as such).
Prices used are the greatest `effective_from` at or before the computation
instant for the live view, and at or before `created_at` for a version's
historical summary — never a mutation of stored rows.

### RecipeLine
| Field | Type | Notes |
|---|---|---|
| id | int pk | |
| recipe_version_id | int fk | 1..n lines per version |
| ingredient_id | int fk nullable | a purchased stock item |
| sub_recipe_version_id | int fk nullable | a nested dish: the `RecipeVersion` in force when this line was saved |
| quantity_per_batch | quantity int > 0 | in the ingredient's unit of measure, or a whole number of **plates** of the nested dish |

**Exactly one source**: a line names an ingredient or a nested recipe, never both and
never neither (a CHECK constraint plus the save path). A nested dish is counted in
plates because a recipe is not stock: it has no `IngredientStock` row and no
`IngredientPrice` history, so the only honest measure of "how much of it" is how many
plates of it the batch consumes.

**Snapshot, not a live reference**: the line points at a specific `RecipeVersion`, so
editing the nested dish afterwards cannot reprice a version that was already saved —
the same guarantee a price row gives (FR-010, INV-3). Nesting is therefore acyclic by
construction: a version can only reference versions created before it.

**Validation**: a version without lines is invalid (empty recipe = zero-cost dish,
which would corrupt costing). Duplicate lines — the same ingredient, or the same nested
dish — are rejected at input. Every ingredient a version is finally made of, directly
or through any nesting, MUST already have at least one `IngredientPrice` row (FR-014);
otherwise the save is rejected naming that ingredient, so recipe cost is never computed
from an unknown price. Nesting deeper than 10 dishes is refused rather than expanded.

**Expansion**: cost, the requirement projection and the logged deduction all resolve
nesting to leaf ingredients, rounding up (`ceil`) at each level for what a run takes out
of stock and half-up (`round_half_up`) for what a stored batch is worth. An ingredient
reached by two paths (flour directly and inside a nested base) is summed into one
requirement and one deduction, because stock is one balance (INV-1).
### StockMovement
One row per stock change (FR-003).
| Field | Type | Notes |
|---|---|---|
| id | int pk | ordered for history views |
| ingredient_id | int fk | |
| type | enum | `RECEIPT` (+), `PRODUCTION_USAGE` (−), `WASTE` (−, reason required: e.g. expired/spilled), `CORRECTION` (±) |
| quantity_signed | quantity int signed | negative for the two deduction types; positive for receipts and up-corrections |
| unit_cost_cents | int | price in force at entry time (research R4 snapshot); 0 only when `price_unknown` |
| price_unknown | bool | true when no `IngredientPrice` row existed for the ingredient at entry time (possible only for waste/correction — recipe lines are blocked by FR-014); summaries report these rows as unpriced rather than as a 0 value |
| user_id | int fk → User | attribution (FR-003) |
| created_at | timestamptz | |
| source_ref | text nullable | e.g., production entry id for PRODUCTION_USAGE rows; supplier note for receipts |

### ProductionEntry
What was made (FR-008, user story 3).
| Field | Type | Notes |
|---|---|---|
| id | int pk | referenced by StockMovement.source_ref |
| recipe_version_id | int fk → RecipeVersion | the version in force at log time — never repointed |
| plates | int >= 1 | may exceed one batch (fractional batches computed) |
| user_id | int fk | |
| created_at | timestamptz | |
| total_cost_cents | int | sum of lines, from price snapshots at log time |

### ProductionLine
| Field | Type | Notes |
|---|---|---|
| production_entry_id | int pk part | 1:1 with entry for its ingredient |
| ingredient_id | int pk part | |
| quantity_used | quantity int | `ceil(quantity_per_batch × plates ÷ plates_per_batch)` in minor units — rounds up, never truncates (research R3, INV-6); nested dishes are expanded to their leaf ingredients first, so one entry books flour, not "plates of Crepa base" |
| unit_cost_cents | int | snapshot at log time |
| line_cost_cents | int | `round_half_up(unit_cost_cents × quantity_used ÷ UNIT_SCALE)` (research R3) |

**Validation / blocking rule (V-1)**: a ProductionEntry may be created only if,
for every line, `IngredientStock.quantity >= quantity_used`. Any shortfall
blocks the whole entry with per-ingredient shortfalls reported (user story 3,
edge case "insufficient stock"). Enforced inside the transaction before commit.

## Relationships summary

- Ingredient 1—1 IngredientStock; 1—n IngredientPrice; 1—n StockMovement
- Recipe 1—n RecipeVersion; RecipeVersion 1—n RecipeLine; RecipeLine n—1 Ingredient
  (nullable) and n—1 RecipeVersion (nullable: the nested dish's snapshotted version)
- ProductionEntry n—1 RecipeVersion (immutable reference); 1—n ProductionLine; generates n StockMovement rows (source_ref)

## Cross-entity invariants

| # | Invariant | Enforcement |
|---|-----------|-------------|
| INV-1 | balance == Σ movements (per ingredient) | single mutation path + contract test (SC-002) |
| INV-2 | price history append-only | no update/delete API or service method exists |
| INV-3 | recipe versions immutable | no update/delete API or service method exists |
| INV-4 | balances never negative | transactional check in mutation path (V-1); stock can never display negative |
| INV-5 | historical summaries use entry-time snapshots | `unit_cost_cents` stored on every movement and production line at write time (research R4) |
| INV-6 | consumption rounds up, money rounds half-up; residue never discarded | rounding applied inside the mutation path and costing before rows are written (research R3) |
| INV-7 | every ingredient a recipe version is made of — directly, or through any nesting — has ≥1 price row | validated at recipe save over the expanded lines (FR-014); no cost computation can divide by a missing price |
