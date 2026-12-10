# Design

## Context

See `proposal.md` — Why. Current state that shapes the approach:

- `Recipe` carries no grouping attribute — only `id`, `name`, `current_version_id`
  (`src/app/models/recipe.py`). Grouping needs a new field.
- `recipe_catalog` (`src/app/services/recipes.py`) is the single shared dish list:
  it feeds `GET /api/recipes`, the production picker, and the reports table, so a
  dish's category must ride on it rather than on a per-screen read.
- Change 1 (`tap-first-dish-grid`, archived) left the intake grid **section-ready**:
  its D7 renders dish cards in one container precisely so a later change can wrap
  them in per-section containers with no rework.
- Schema additions use the idempotent `ALTER TABLE … ADD COLUMN` pattern in
  `src/app/models/__init__.py`; there is no migration tooling.
- `ModifierGroup` (`shared-topping-catalog`) is the in-repo managed-catalog
  precedent: global entity, manager CRUD, removal by soft-hide.
- Living specs are order-domain only (`order-lifecycle`, `order-modifiers`); this
  is the first recipe-domain living spec. Frozen `specs/001-008` are never revised.

Requirements live in `specs/dish-categories/spec.md`; this design explains how they
are met, not restates them.

## Goals / Non-Goals

**Goals:**

- Manager-defined categories with a curated display order.
- One category per dish; uncategorized dishes supported.
- Retirement guarded by dish references; retired categories not assignable.
- Category exposed on `recipe_catalog`.
- Intake grid grouped into category sections.

**Non-Goals:**

- Surfacing categories on the production picker, recipe list page, or reports.
- Hard delete of categories (retire only).
- Many-to-many dish ↔ category assignment.
- Category icons, colors, or section styling beyond grouping.

## Decisions

**D1 — `Category` entity: `id`, `name` (unique), `sort_order`, `hidden`.**
Mirrors `ModifierGroup` minus the legacy version anchor and options. `name` is
trimmed and unique; `sort_order` is an integer the manager controls; `hidden`
defaults to `False` and marks retirement. Alternatives: a free-text category on
`Recipe` (rejected — the user chose a managed list); no `sort_order` (rejected —
curated ordering was requested).

**D2 — `Recipe.category_id` nullable FK, one category per dish.**
Null means uncategorized. A join table for many-to-many is rejected: sections need
a single home per dish, and many-to-many is machinery the menu does not require.

**D3 — Retirement is a guarded soft-hide, and deliberately diverges from
`ModifierGroup` soft-hide.** Retiring sets `hidden`; the API refuses to hide a
category while any `Recipe.category_id` still references it, and a hidden category
is not offered when assigning a dish (spec R4, R5). `ModifierGroup` soft-hide lets
dishes keep referencing a hidden group; categories will not. Rationale: a category
is a dish's section *home*, not an offer — silently orphaning dishes out of a
section is worse than refusing the retirement. This divergence is recorded here so
a later maintainer does not "fix" it back to soft-hide.

**D4 — Reassignment is the unblock path.** The recipe editor's category picker
offers "uncategorized" as a real choice, so a manager can move dishes out of a
category before retiring it. Without this, a referenced category could never be
retired.

**D5 — `recipe_catalog` carries the category per dish: `category` = `{id, name,
sort_order}` or `null`.** Additive key; the contract tests assert the catalog header
by subset (`<= set(header)`), so adding it is safe. Carrying `sort_order` lets the
intake grid order sections without a second read. Alternatives: a separate
categories list at the catalog's top level (rejected — changes the shared dish-list
shape, and `SC-002` wants one dish list); a name-only key (rejected — cannot order
sections).

**D6 — A new manager-only categories screen, parallel to `ui/catalog.py`.**
Manager-gated create / rename / reorder / retire, mirroring how the toppings
catalog screen is gated. Folding into the toppings catalog screen is rejected
(different domain); folding into the recipe page is rejected (categories are global,
not per-recipe).

**D7 — The recipe save path carries the category.** `POST /api/recipes` (new dish)
and `PUT /api/recipes/{id}` (editor save) accept `category_id`; both forms gain a
picker listing non-retired categories plus "uncategorized". This follows the
topping-groups section pattern but is simpler — a single FK on the recipe, so no
attach/detach endpoints like `/{recipe_id}/modifier-groups`.

**D8 — Intake grid sections reuse Change 1's section-ready markup.** Dish cards are
wrapped in per-section containers by category, sections ordered by `sort_order`,
the uncategorized section last. No change to Change 1's card/payload mechanics.

**D9 — Schema via the idempotent pattern.** A `category` table and a
`recipe.category_id` column are added in `src/app/models/__init__.py` with the
existing `ALTER TABLE … ADD COLUMN` style. No migration tooling exists or is added.

## Risks / Trade-offs

- **[Retirement diverges from the modifier soft-hide precedent; maintainers may
  "correct" it back]** → D3 records the divergence explicitly; spec R4/R5 encode the
  guard; a test pins "retire refused while dishes reference the category."
- **[`recipe_catalog` gains a key, touching three consumers]** → the catalog contract
  is subset-asserted, so the additive key is safe; an integration test pins the new
  key and shape; production picker and reports simply ignore it.
- **[Curated order is a maintenance burden managers must keep up]** → the manager
  screen exposes reorder; new categories append at the end (`sort_order` = max+1).
- **[All uncategorized dishes collapse into one trailing section as the menu grows
  uncategorized]** → spec R3 encodes "together last"; accepted as the intended
  landing spot, not a defect.

## Migration Plan

Additive only: a new `category` table and a nullable `recipe.category_id` column.
No backfill — existing dishes are uncategorized and group into the trailing section.
Rollback is dropping the column and table; both are additive and nullable, so no
recorded data is lost.