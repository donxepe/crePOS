# Design

## Context

See proposal.md — Why. The state that shapes the approach:

- Schema evolution lives in hand-written startup migrations
  (`src/app/models/__init__.py`: `_migrate_recipe_lines`,
  `_migrate_ingredient_display_unit`, `_migrate_order_lifecycle`,
  `_migrate_modifiers`, `_migrate_categories`), run by `create_schema` before
  `Base.metadata.create_all`. There is no migration tooling, by design.
- `modifier_group` shipped (5a3743d) with `recipe_version_id INTEGER NOT NULL`
  (groups were per-version snapshots). The shared-topping-catalog rewire made
  the column nullable in the model but could not drop the `NOT NULL` in place —
  SQLite has no such ALTER — so `_migrate_modifiers` added only the
  `hidden`/`is_substitution` columns and left the constraint to a manual
  production step that never ran. The live kitchen (192.168.1.112) therefore
  still carries the legacy shape; a fresh `create_all` database never does.
- Precedent for exactly this problem: `_migrate_recipe_lines` rebuilds
  `recipe_line` in place ("SQLite can neither add a CHECK constraint to an
  existing table nor drop a NOT NULL"), and
  `tests/unit/test_recipe_line_migration.py` establishes the test pattern —
  hand-built pre-change DDL, `create_schema`, assertions on observable
  behaviour.
- Constraint the rebuild must respect: `recipe_modifier_group.modifier_group_id`
  references `modifier_group`, and connections carry `PRAGMA foreign_keys=ON`
  (`app.db._apply_pragmas`). With FKs on, `DROP TABLE` runs an implicit
  `DELETE FROM`, so child rows would fire an FK violation mid-rebuild.
  `_migrate_recipe_lines` could skip this dance because nothing referenced
  `recipe_line`; `modifier_group` has a referencing table.

## Goals / Non-Goals

**Goals:**

- An existing kitchen whose `modifier_group` still carries the legacy `NOT NULL`
  is healed at startup, automatically: global group creation works afterwards,
  with no manual production SQL.
- Existing modifier rows (if any) survive the rebuild with their ids, so every
  `recipe_modifier_group` reference and order-line snapshot keeps resolving.
- The migration is idempotent like every other one here, and fails loudly
  (not silently) if the rebuilt schema cannot satisfy referential integrity.
- RED-first regression coverage: the tests fail against the pre-fix code
  (constitution Principle II).

**Non-Goals:**

- No model, endpoint, or payload change — the entity shape is already correct.
- No migration framework (alembic or similar): one proven in-place rebuild
  pattern, no new dependency (constitution Principle I, YAGNI).
- No conversion of legacy version-scoped groups into global ones: they are
  immutable version snapshots and stay out of the catalog listing, as today.
- No removal of the `recipe_version_id` column itself: it stays as the nullable,
  unused legacy anchor the model documents.

## Decisions

### D1 — Rebuild `modifier_group` in place; do not work around it elsewhere

The `NOT NULL` sits on the legacy column, and SQLite's only in-place route is
create-new / copy / drop / rename — the pattern `_migrate_recipe_lines` already
ships. Alternatives considered and rejected:

- **Manual SQL on the production database** — the deferral that caused this bug;
  making operators run hand SQL again repeats the failure mode.
- **Inserting a non-NULL `recipe_version_id` (e.g. 0) for global groups** —
  corrupts the legacy-anchor semantics and collides in the `UNIQUE
  (recipe_version_id, name)` namespace with real version snapshots.
- **Adopting alembic** — a new dependency and tooling surface for one rebuild;
  the manual pattern is proven and documented in-repo.

### D2 — Probe on the column's nullability, not on `hidden`

The rebuild runs only when the inspector reports an existing `modifier_group`
table whose `recipe_version_id` column is `nullable=False`. Rationale: the live
database already carries `hidden` (the ADD COLUMN migration ran) *and* the
`NOT NULL` — probing for `hidden` would wrongly skip it. A database with no
`modifier_group` at all is left to `create_all`, the house idempotence rule.
After the rebuild the probe is false forever, so the step is a no-op on every
later start and on fresh databases.

### D3 — Copy rows with ids preserved; new DDL mirrors the current entity

`INSERT INTO modifier_group_new (id, recipe_version_id, name, hidden) SELECT ...`
— the old shape is a strict subset of the new one (id, recipe_version_id, name,
plus `hidden` appended by the earlier ADD COLUMN step), so nothing is rewritten
or dropped. Ids survive, which is what keeps `recipe_modifier_group` and the
order-line snapshots valid. The new DDL is hand-written to mirror what
`create_all` emits for the current `ModifierGroup` (id PK, nullable
`recipe_version_id` FK to `recipe_version`, name, `hidden BOOLEAN NOT NULL
DEFAULT 0`, `UNIQUE (recipe_version_id, name)`), so a later `create_all` sees
the table already present and in agreement. Legacy rows keep their version
anchor: a version-scoped group stays version-scoped and invisible to the global
catalog listing, exactly as it reads today.

### D4 — Foreign-key safety: off around the rebuild, checked after, loud on violation

`PRAGMA foreign_keys` is a no-op inside a transaction and `DROP TABLE` with FKs
on fires FK actions against `recipe_modifier_group` child rows, so the rebuild
runs on an autocommit connection: `PRAGMA foreign_keys=OFF` → rebuild in one
explicit transaction → `PRAGMA foreign_key_check` → `PRAGMA foreign_keys=ON`.
A non-empty `foreign_key_check` aborts the migration with an actionable error
(constitution: startup failures must fail fast with a message that says what
failed and how to fix) rather than leaving a half-healed schema. The pragma is
restored to ON before the migration returns, so no connection is left weaker
than `app.db` promises.

### D5 — The step lives inside `_migrate_modifiers`, after the ADD COLUMN steps

One function owns the catalog schema state, so the false "the detach is a manual
schema step" docstring claim is corrected in the same place it was wrong, and
`create_schema`'s call list does not grow. Order inside the function matters:
the ADD COLUMN steps first (so an upgraded table carries `hidden` before the
copy reads it), the rebuild last. A separate `_migrate_*` function was
considered and rejected as an organizational split the house pattern does not
use (one function per feature's schema batch — `_migrate_order_lifecycle`
carries three unrelated additions).

### D6 — Test placement: unit migration tests plus an integration check on the endpoint

`tests/unit/test_modifier_group_migration.py`, following
`test_recipe_line_migration.py`: hand-built legacy DDL (the 5a3743d shape), one
legacy version-scoped group and one `recipe_modifier_group` child row to prove
references survive. RED first — against current code the global-group insert
raises `IntegrityError`. Asserts, on observable behaviour only:

- after `create_schema`, `recipe_version_id` is nullable and a global group can
  be inserted (the ORM path the endpoint uses);
- the legacy row keeps its id, name, version anchor and hidden flag;
- the child reference still resolves;
- `create_schema` is idempotent: a second run changes nothing and
  `foreign_key_check` stays clean.

Plus integration coverage through `POST /api/modifier-groups` on a migrated
legacy database — the exact endpoint the catalog screen's form posts to
(constitution Principle III: the flow exercised through the surface its user
uses), reusing the existing manager-auth fixture pattern.

## Risks / Trade-offs

- [Rebuild momentarily replaces the table; a concurrent writer could see
  "no such table"] → migrations run at startup before the app serves requests,
  on a single-writer SQLite file — the same window the shipped `recipe_line`
  rebuild already carries, unobservable in practice.
- [FK-off window could mask a genuine orphan] → `foreign_key_check` runs after
  the rebuild and aborts loudly on any violation; the pragma is restored to ON
  before returning, so nothing downstream inherits a weaker connection.
- [Legacy version-scoped groups stay invisible to the catalog screen after the
  heal] → deliberate (Non-Goals): converting snapshots into global groups would
  rewrite per-version history; they remain readable through their versions.
- [The live database's exact shape is assumed (legacy `NOT NULL` + `hidden`
  present)] → the probe keys on the inspector's nullability flag, so any
  database carrying the legacy constraint is rebuilt regardless of which ADD
  COLUMN steps already ran; fresh and already-healed databases skip the step
  entirely.

## Migration Plan

1. Merge the change (migration step + RED-first tests + changelog entry).
2. Deploy to the kitchen host (rebuild the image, restart the container):
   `create_schema` runs at startup and heals the table automatically. Take the
   existing online backup snapshot before deploying, per `docs/backup.md`.
3. Verify on the live screen: catalog "Create group" succeeds; the new group is
   listed; attaching it to a dish makes its options appear in the order-intake
   picker; `PRAGMA foreign_key_check` on the live file is empty.
4. Rollback: the healed schema (nullable column, same unique constraint) is
   accepted by the pre-fix code as-is — rolling the code back does not re-break
   the database, and the backup snapshot covers the rest.
