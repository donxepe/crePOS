# Proposal

## Why

On a kitchen whose database predates the shared-topping-catalog rewire,
`POST /api/modifier-groups` fails with an unhandled `IntegrityError`: the legacy
`modifier_group.recipe_version_id` column is still `NOT NULL`, and the rewire's
migration deliberately left it that way, deferring the detach to "a manual schema
step" on production (shared-topping-catalog design, Migration Plan) that was never
run. The catalog screen renders and lists "0 group(s) on file", but **Create group
returns a 500**, so a manager cannot create a topping group at all — and the
order-intake topping picker stays empty for every dish. Fresh and test databases
are unaffected (`create_all` builds the nullable shape directly), which is why the
suite never caught it.

## What Changes

- Add a startup migration step that rebuilds `modifier_group` in place when
  `recipe_version_id` is still `NOT NULL`: the current shape (nullable
  `recipe_version_id`, `hidden`, `UNIQUE (recipe_version_id, name)`), rows copied
  with their ids preserved, drop + rename — the same in-place rebuild pattern the
  `recipe_line` migration already uses, including the foreign-key safety steps
  (`foreign_keys` off/on around the rebuild, `foreign_key_check` after) because
  `recipe_modifier_group` references the table.
- Correct the now-false `_migrate_modifiers` docstring claim that the detach stays
  a manual production step (constitution Principle I: no stale claims, no dead
  deferrals).
- Regression test, RED first (constitution Principle II), following the
  `tests/unit/test_recipe_line_migration.py` pattern: build the pre-rewire
  `modifier_group` shape by hand, run `create_schema`, and assert the column is
  nullable, a global group can be created through `POST /api/modifier-groups` (the
  endpoint the catalog screen's form posts to), existing rows survive with their
  ids, and a second `create_schema` run changes nothing.
- `docs/changelog.md` entry (Principle V: user-visible effect — group creation
  works on an upgraded kitchen).
- No spec delta: `order-modifiers` already requires that "Managers SHALL be able
  to create, edit, and hide modifier groups and options"; this change restores
  that promised behavior on upgraded databases without altering any requirement.
  The change therefore sets `skip_specs: true`.

## Capabilities

### New Capabilities

- None.

### Modified Capabilities

- None. `order-modifiers` ("The customization catalog is managed by managers")
  already owns this behavior; the defect is that an upgraded database fails to
  deliver it, not that the requirement changes. The change opts out of spec deltas
  with `skip_specs: true` rather than inventing a requirement.

## Impact

- `src/app/models/__init__.py`: new migration step wired into `create_schema`,
  before `Base.metadata.create_all`; `_migrate_modifiers` docstring corrected.
- `src/app/models/modifier.py`: no model change — the entity shape is already
  correct; the defect lives only in databases created before the rewire.
- Tests: new `tests/unit/test_modifier_group_migration.py` (legacy-shape fixture
  in the established pattern), plus integration coverage through the endpoint the
  catalog screen uses.
- `docs/changelog.md`.
- The live database (192.168.1.112): heals automatically at startup once the fix
  is deployed — no manual production SQL, which is exactly how this was missed.
- No API surface, endpoint, or payload change.
