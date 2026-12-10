# Tasks

## 1. Category data model and schema

- [x] 1.1 RED: add failing tests for the `Category` entity and `recipe.category_id` —
  a category persists with a unique name and display order, a dish references one
  category, an uncategorized dish has none, and the schema addition is idempotent
  (re-running setup does not error). Verify: the tests FAIL against the current
  schema (RED, constitution Principle II).
- [x] 1.2 Add the `Category` model (`id`, unique `name`, `sort_order`, `hidden`) and a
  nullable `Recipe.category_id` FK, with the idempotent `ALTER TABLE` additions in
  `src/app/models/__init__.py` (design D1, D2, D9). Verify: group 1.1's tests pass
  (GREEN).

## 2. Category API — manager CRUD and guarded retirement

- [x] 2.1 RED: add failing tests for the manager-gated category endpoints — create,
  rename, reorder, retire — including: duplicate name refused, retire refused while
  dishes reference the category, and a retired category not assignable (spec R1, R4,
  R5; design D3). Verify: the tests FAIL (RED).
- [x] 2.2 Implement the category endpoints with the guarded retire: refuse to hide a
  category while any `Recipe.category_id` references it, and exclude hidden categories
  from assignment (design D3). Verify: group 2.1's tests pass (GREEN).

## 3. Recipe save carries the category; catalog reports it

- [x] 3.1 RED: add failing tests that `POST /api/recipes` and `PUT /api/recipes/{id}`
  accept `category_id`, and that `recipe_catalog` rows carry `category` =
  `{id, name, sort_order}` or `null` (spec R6; design D5, D7). Verify: the tests FAIL
  (RED).
- [x] 3.2 Carry `category_id` through the recipe save path and add the additive
  `category` key to `recipe_catalog` (design D5, D7). Verify: group 3.1's tests pass
  (GREEN) and the existing catalog contract tests still pass (subset-asserted header).

## 4. Manager categories screen and recipe editor picker

- [x] 4.1 RED: add failing tests for the manager-only categories screen (create,
  rename, reorder, retire, manager-gated) and the recipe editor + new-dish category
  picker offering non-retired categories plus "uncategorized" (design D4, D6, D7).
  Verify: the tests FAIL (RED).
- [x] 4.2 Implement the manager-only categories screen, parallel to the toppings
  catalog screen (design D6). Verify: group 4.1's screen tests pass (GREEN).
- [x] 4.3 Add the category picker to the recipe editor and new-dish form, offering
  "uncategorized" so dishes can be moved out before retirement (design D4). Verify:
  group 4.1's picker tests pass (GREEN).

## 5. Intake grid sections and docs

- [x] 5.1 RED: add failing tests that the order intake grid groups dishes into category
  sections in display order, with uncategorized dishes in one trailing section (spec
  R3; design D8). Verify: the tests FAIL (RED).
- [x] 5.2 Wrap the intake dish cards in per-section containers by category, ordered by
  `sort_order`, uncategorized last, reusing Change 1's section-ready markup (design
  D8). Verify: group 5.1's tests pass (GREEN).
- [x] 5.3 Update `docs/user-guide.md` (managers group dishes; clerks see category
  sections on intake) and add a `docs/changelog.md` entry (constitution Principle V,
  user-visible). Verify: both documents describe the delivered behavior.

## 6. User-vantage verification (constitution Principle III)

- [x] 6.1 Exercise the end-to-end flow through the user's surface: a manager creates a
  category and a dish is assigned to it via the screens; the intake grid shows the dish
  under its category section; a clerk places an order with that dish. Verify:
  observable end-to-end through the screens, not only the API.
- [x] 6.2 Prove the retirement guard through the surface: retiring a category that
  dishes reference is refused; moving the dishes out lets retirement succeed; the
  retired category is not offered in the picker. Verify: observable on screen.
- [x] 6.3 Check the intake grid at 360 px in a browser: category sections render in
  display order, the uncategorized section is last, and there is no horizontal scroll.
  Verify: observable at 360 px.

## Workflow follow-up

- Archive the change after the project's review requirements are satisfied (PR review,
  constitution Principle V).
- Verify the archived result.