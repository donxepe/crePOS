# Tasks

## 1. Regression tests — RED first (constitution Principle II)

- [x] 1.1 RED: add `tests/unit/test_modifier_group_migration.py` following the
  `test_recipe_line_migration.py` pattern (hand-built pre-change DDL,
  `create_schema`, assertions on observable behaviour). Build both database
  shapes a real kitchen can carry: (a) the pure pre-rewire `modifier_group`
  (5a3743d DDL — `recipe_version_id INTEGER NOT NULL`, no `hidden`); (b) the
  live shape after the ADD COLUMN migration ran but the detach never did —
  `hidden` present, `recipe_modifier_group` present with one child row
  referencing a legacy version-scoped group. Run `create_schema`, then assert:
  `recipe_version_id` is nullable afterwards; a global group (NULL anchor) can
  be inserted; the legacy row keeps its id, name, version anchor and hidden
  flag; the child reference still resolves; `PRAGMA foreign_key_check` is
  empty; a second `create_schema` run changes nothing. Verify: every test in
  the file FAILS against current code with
  `IntegrityError: NOT NULL constraint failed: modifier_group.recipe_version_id`
  on the global-group insert (the mechanism is already reproduced against a
  legacy-shaped database).
- [x] 1.2 RED: add the integration check — on a migrated legacy database,
  `POST /api/modifier-groups {"name": "Toppings"}` (the endpoint the catalog
  screen's form posts to) returns 201 with the group row, and the group shows
  up in the catalog listing — reusing the existing manager-auth fixture
  pattern. Verify: the test fails against current code with the endpoint's 500
  (`IntegrityError` envelope), and passes once group 2 lands.

## 2. Migration step — GREEN

- [x] 2.1 GREEN: implement the rebuild inside `_migrate_modifiers`
  (`src/app/models/__init__.py`), after the ADD COLUMN steps, per design
  D2/D3/D4/D5: probe `modifier_group.recipe_version_id` nullability through the
  inspector (existing table only); rebuild in place on an autocommit connection
  — `PRAGMA foreign_keys=OFF`, explicit transaction, `modifier_group_new` with
  the current entity shape (nullable `recipe_version_id` FK, `name`, `hidden
  BOOLEAN NOT NULL DEFAULT 0`, `UNIQUE (recipe_version_id, name)`), rows copied
  with ids preserved, drop + rename — then `PRAGMA foreign_key_check` (abort
  with an actionable error on any violation) and `PRAGMA foreign_keys=ON`
  before returning. Correct the docstring: the detach is no longer "a manual
  schema step" on production. Verify: group 1's unit tests pass;
  `mise run test` is fully green.
- [x] 2.2 Verify the integration check turns green: `mise run test` passes the
  endpoint test from 1.2, and the fresh-database path is unchanged (a
  `create_all` kitchen never triggers the rebuild). Verify: both the legacy and
  the fresh-shape tests pass in the same run.

## 3. Documentation (constitution Principle V)

- [x] 3.1 Add the `docs/changelog.md` entry: catalog group creation works on an
  upgraded kitchen — the startup migration heals the legacy `NOT NULL`
  automatically, no manual production SQL. Check `docs/user-guide.md` §5: it
  already documents group creation as working, so it needs no edit; if the
  check finds otherwise, bring it in line. Verify: the changelog entry
  describes the delivered behaviour and the guide's §5 matches the screen.

## 4. Integration checks

- [x] 4.1 `mise run lint` and `mise run test` both green; grep confirms no
  stale "manual schema step" claim survives in `src/` (constitution Principle
  I: no dead claims, no shims). Verify: both commands exit 0 and the grep is
  empty.
- [x] 4.2 Drive the screen on a locally rebuilt legacy kitchen: start the app
  (`mise run crepos serve`) against a legacy-shape `kitchen.db`, sign in as
  admin, open `/catalog` → "Create group" → the group is created and listed;
  attach it to a dish from `/recipes/{id}`; the dish's options appear in the
  `/orders` intake picker. Verify: the whole flow is observable end-to-end
  through the screens, with no 500 and no horizontal-scroll or console errors.

## Workflow follow-up

- Deploy to the kitchen host per the design's Migration Plan: take the online
  backup snapshot first (`docs/backup.md`), rebuild the image, restart; the
  startup migration heals the live database automatically.
- Verify on the live screen after deploy: `/catalog` → Create group succeeds;
  `PRAGMA foreign_key_check` on the live file is empty.
- Archive the change once the project's review requirements are satisfied.
- Verify the archived result.
