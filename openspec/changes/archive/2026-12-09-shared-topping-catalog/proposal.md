# Proposal

## Why

Toppings are definable only through the recipe API (`PUT /api/recipes/{id}` with a `modifiers`
payload); no screen can attach a topping group to a dish, so the order-intake picker renders
nothing for any dish. Production carries zero modifier groups, so every dish — including the
"crepa base" canvas — sells with no customizations. Defining toppings per dish also does not scale:
a beverage line would need one dish per drink x per substitute milk. A shared, globally managed
customization catalog that dishes reference fixes both, and production's empty modifier tables make
the pivot free right now.

## What Changes

- Modifiers move from per-recipe-version snapshots to a **shared customization catalog**: groups and
  options are defined once, globally, and each dish references the groups it offers.
- The "modifier definitions are immutable per version" requirement is **replaced**: catalog entries
  are edited live and removed by **soft-hide** — hidden entries drop out of new orders, while history
  and order-line snapshots are preserved. Order lines still snapshot the delta at order time, so past
  orders are unaffected by later catalog edits.
- New **catalog management** behavior: a manager creates, edits, and hides catalog groups and
  options; a dish is attached to groups by reference at the recipe level, so editing a recipe's
  price or lines can never strip its toppings.
- The order-intake picker is unchanged in behavior — it shows the options of the groups a dish
  references.
- Beverage customization: milk type is an **optional substitution** resolved at intake with an
  **explicit picker** (the default milk is an explicit +0 option), so N drinks x M milks is N+M
  choices, not N*M dishes.

## Capabilities

### New Capabilities

None. All behavior belongs to the existing modifiers capability, whose purpose already covers
modifier entities attached to recipes; the shared catalog broadens that boundary rather than
duplicating it.

### Modified Capabilities

- `order-modifiers`: modifier groups and options become a shared, globally managed catalog that dishes
  reference, instead of being attached per recipe version. The immutable-per-version requirement is
  replaced by live editing plus soft-hide. Catalog management (manager CRUD, dish group references,
  soft-hide) and the explicit milk-substitution picker are added. Price delta snapshotted at order
  time, substitutions recorded on the line, ingredient-consuming stock deduction, and kitchen-ticket
  display are unchanged.

## Impact

- **Spec**: `openspec/specs/order-modifiers/spec.md` (delta). `order-lifecycle` and the frozen
  `specs/001-*…008-*` history are untouched.
- **Code**: `app/services/recipes.py` (`recipe_toppings`, `save_version`), recipe/modifier models, UI
  routers and templates (`order_intake`, `recipes`, a new catalog screen), and `app.js`.
- **API**: catalog CRUD endpoints and dish group-reference management. Recipe save carries group
  references instead of inline modifier definitions.
- **Database**: catalog tables (global groups/options), a dish-to-group reference join, and a
  soft-hide flag. No data migration — production has zero modifier rows and zero order-line modifiers.
- **Constitution**: the end-to-end proof must drive catalog definition, dish reference, and intake
  through the screens (no API-only setup), per the user-vantage guards in Principle III.
