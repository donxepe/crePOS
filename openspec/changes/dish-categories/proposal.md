# Proposal

## Why

The order intake screen (`tap-first-dish-grid`) presents every dish as one flat
radio-card grid, and dishes carry no grouping attribute — `Recipe` holds only
`id`, `name`, and `current_version_id`. As the menu grows a flat grid is hard to
scan on a phone, so clerks need to find a dish by category. This change adds
manager-defined dish categories and sections the intake grid by them.

## What Changes

- Add a `Category` entity: a unique name, a manager-chosen display order, and a
  hidden flag used to retire it.
- Add a nullable `category_id` on `Recipe`: a dish belongs to at most one category.
- Add manager-gated category management — create, rename, reorder, and retire.
  Retirement is guarded: a category whose dishes still reference it cannot be
  retired until those dishes are moved out, and a retired category cannot be
  assigned to a dish.
- Add a category picker to the recipe editor and the new-dish form so a dish can
  be placed in a category or left uncategorized.
- Report each dish's category on `recipe_catalog` rows, carrying enough to order
  sections.
- Group the order intake grid by category, in display order, with uncategorized
  dishes grouped together after all categorized dishes.
- This is the project's first recipe-domain living spec (`dish-categories`); the
  change writes a spec delta and does NOT set `skip_specs`.

Out of scope: the production picker, the recipe list page, and reports keep
ignoring categories — the field is global, and surfacing it elsewhere is later
work (Change 1 was intake-only too).

## Capabilities

### New Capabilities

- `dish-categories`: manager-defined dish categories — assignment, guarded
  retirement, display order, and grouped presentation of dishes.

### Modified Capabilities

None. The living specs (`order-lifecycle`, `order-modifiers`) describe order
behavior; they mention dishes only as order-line snapshots and modifier
references. No requirement there changes.

## Impact

- **Data**: a new `category` table and a `recipe.category_id` column, added via
  the idempotent schema pattern in `src/app/models/__init__.py` (no migration
  tooling). Existing dishes are uncategorized; no backfill.
- **API**: manager-gated category endpoints; the recipe save path carries the
  category; `recipe_catalog` gains a category key (the catalog contract is
  asserted by subset, so an additive key is safe).
- **UI**: a new manager categories screen, a category picker in the recipe
  editor, and section grouping on the intake grid.
- **Tests**: red-first per Principle II; integration plus one end-to-end flow per
  Principle III, exercised through the intake surface.
- **Docs**: user-guide and changelog entry per Principle V (user-visible).