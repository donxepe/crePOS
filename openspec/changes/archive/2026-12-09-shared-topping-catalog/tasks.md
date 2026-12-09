# Tasks

## 1. Catalog schema and data model

- [x] 1.1 Make the catalog global and add soft-hide: detach `modifier_group` from
  `recipe_version_id`, add a `hidden` flag to `modifier_group` and `modifier_option`, and add a
  `recipe_modifier_group(recipe_id, modifier_group_id)` join. Verify: the schema applies cleanly to an
  empty test DB and the new tables/columns exist. No data migration - production has zero modifier rows.
- [x] 1.2 Rewire `recipe_toppings` to read a dish's referenced, non-hidden groups and their visible
  options with deltas. Verify: unit tests - a dish referencing a group returns its options; a hidden
  group or option is excluded; a dish with no references returns nothing.

## 2. Catalog management and dish references (API)

- [x] 2.1 Add manager-gated catalog endpoints to create, edit, and hide groups and options (soft-hide,
  never delete). Verify: API tests - a manager can create/edit/hide, a non-manager is refused, and a
  hidden entry stays in the DB but is excluded from `recipe_toppings`. Document the catalog endpoints in
  the API docs and verify the documented calls work.
- [x] 2.2 Add recipe-level dish group references (attach/detach) stored in the join, independent of
  version saves. Verify: API tests - attaching a group makes its options appear in `recipe_toppings`, and
  saving a recipe version does not change the references.

## 3. Recipe save rewire

- [x] 3.1 Split recipe save so version fields (price/lines) append a new version while group references
  upsert into the join in place. Verify: test - saving a recipe's price does not strip or alter its group
  references (the carry-forward trap stays fixed).

## 4. Milk substitution

- [x] 4.1 Support an optional substitution group with an explicit zero-delta default: Dairy as a +0
  option shown in the picker, paid alternatives marked `is_substitution`, and selecting an alternative
  adds its delta at intake and records the substitution on the line. Verify: test with a fixture dish
  referencing a Milk group - dairy appears as an explicit +0 option; selecting almond adds its delta and
  the line records the substitution.

## 5. Manager catalog screen

- [x] 5.1 Add a manager-only catalog screen to list, create, edit, and hide groups and options. Verify:
  an integration/UI test (or a browser check) shows CRUD works and that hiding an entry removes it from
  the intake picker while it persists in the catalog.
- [x] 5.2 Update the user guide for managing the topping/substitution catalog. Verify: the documented
  steps run as written against a running instance.

## 6. Recipe page and order intake

- [x] 6.1 Add a "topping groups" section to the recipe page to toggle which groups a dish references.
  Verify: toggling a group changes the dish's `recipe_toppings` and the intake picker reflects it.
- [x] 6.2 Confirm the order-intake picker renders a dish's referenced visible options, and an order with
  a modified line charges the delta, snapshots it, shows it on the ticket, and deducts any
  ingredient-consuming options. Verify: integration test covering charge, snapshot, ticket, and stock.
- [x] 6.3 Update the user guide for attaching groups to a dish and ordering with toppings and a milk
  substitution. Verify: the documented steps run as written against a running instance.

## 7. End-to-end

- [x] 7.1 End-to-end through the screens (constitution Principle III - no API-only setup): a manager
  defines a topping group and a Milk group, attaches them to dishes, a clerk places an order selecting
  toppings and a milk substitution, and the charge, line snapshot, ticket, and stock are all correct.
  Verify: the E2E test drives the whole flow through the UI and passes.

## Workflow follow-up

- Archive the change after the project's review requirements are satisfied.
- Verify the archived result.
