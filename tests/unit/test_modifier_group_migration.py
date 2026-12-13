"""Tests for the `modifier_group` migration that lets a kitchen create a global group.

`modifier_group` shipped (5a3743d) with `recipe_version_id INTEGER NOT NULL`:
groups were per-version snapshots. The shared-topping-catalog rewire made the
column nullable in the model, but SQLite cannot drop a `NOT NULL` in place, so
the rewire's migration added only the `hidden` column and left the constraint
behind, deferring the detach to a manual production step that never ran. A
kitchen that predates the rewire therefore still refuses a global group:
`POST /api/modifier-groups` fails with
`IntegrityError: NOT NULL constraint failed: modifier_group.recipe_version_id`
and the catalog screen's "Create group" returns a 500. Fresh and test databases
are unaffected — `create_all` builds the nullable shape directly.

These tests build the two shapes a real upgraded kitchen can carry by hand — the
exact DDL its `sqlite_master` holds — and assert the externally observable
behaviour:

* `recipe_version_id` is nullable after `create_schema`, and a global group (NULL
  anchor) can be inserted — the ORM path the catalog screen's form uses;
* the legacy version-scoped row keeps its id, name, version anchor and hidden
  flag, and the `recipe_modifier_group` reference to it still resolves;
* `PRAGMA foreign_key_check` is empty — the rebuild left no orphan behind;
* `create_schema` is idempotent: a second run changes nothing.
"""

import pytest
from sqlalchemy import inspect, select, text

from app.db import build_engine, session_factory
from app.models import create_schema
from app.models.modifier import ModifierGroup
from app.models.recipe import RecipeModifierGroup

# The pre-rewire DDL (5a3743d), copied from an upgraded kitchen's `sqlite_master`.
PRE_REWIRE_MODIFIER_GROUP = """CREATE TABLE modifier_group (
    id INTEGER NOT NULL,
    recipe_version_id INTEGER NOT NULL,
    name VARCHAR NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (recipe_version_id, name),
    FOREIGN KEY(recipe_version_id) REFERENCES recipe_version (id)
)"""

# The live shape: the ADD COLUMN migration ran but the detach never did, so
# `hidden` is present and the `NOT NULL` is still there — SQLite appends the
# added column to the stored DDL, which is why `hidden` sits mid-list.
LIVE_MODIFIER_GROUP = """CREATE TABLE modifier_group (
    id INTEGER NOT NULL,
    recipe_version_id INTEGER NOT NULL,
    name VARCHAR NOT NULL, hidden BOOLEAN NOT NULL DEFAULT 0,
    PRIMARY KEY (id),
    UNIQUE (recipe_version_id, name),
    FOREIGN KEY(recipe_version_id) REFERENCES recipe_version (id)
)"""

# The dish-reference join the rewire added. An upgraded kitchen already carries
# it, so the rebuild has to leave its references resolvable.
RECIPE_MODIFIER_GROUP = """CREATE TABLE recipe_modifier_group (
    id INTEGER NOT NULL,
    recipe_id INTEGER NOT NULL,
    modifier_group_id INTEGER NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (recipe_id, modifier_group_id),
    FOREIGN KEY(recipe_id) REFERENCES recipe (id),
    FOREIGN KEY(modifier_group_id) REFERENCES modifier_group (id)
)"""

# The tables the legacy anchor points at, minimal as the `recipe_line` migration
# test builds them: `create_all` leaves an existing table alone, so what matters
# is that the foreign key has something to resolve against.
ANCHOR_TABLES = (
    "CREATE TABLE recipe (id INTEGER PRIMARY KEY, name TEXT UNIQUE)",
    "CREATE TABLE recipe_version (id INTEGER PRIMARY KEY, recipe_id INTEGER, version INTEGER)",
)

# The group the catalog screen's form creates: a global one, NULL anchor.
GLOBAL_GROUP_NAME = "Toppings"


def _pre_rewire_database(engine) -> None:
    """Shape (a): the pure pre-rewire `modifier_group` — no `hidden`, and the
    anchor still `NOT NULL`. A kitchen from before the rewire carries no global
    group and no dish reference, so nothing is seeded."""
    with engine.begin() as connection:
        for ddl in ANCHOR_TABLES:
            connection.execute(text(ddl))
        connection.execute(text(PRE_REWIRE_MODIFIER_GROUP))


def _live_shape_database(engine) -> int:
    """Shape (b): the ADD COLUMN migration ran, the detach never did.

    One legacy version-scoped group and one dish referencing it — the rows an
    upgraded kitchen carries. The group's `hidden` is set to 1 on purpose: the
    rebuild must preserve a flag that is not the `DEFAULT 0` the ADD COLUMN
    backfilled, not merely re-emit the default. Returns the group's id.
    """
    with engine.begin() as connection:
        for ddl in ANCHOR_TABLES:
            connection.execute(text(ddl))
        connection.execute(text(LIVE_MODIFIER_GROUP))
        connection.execute(text(RECIPE_MODIFIER_GROUP))
        connection.execute(text("INSERT INTO recipe (id, name) VALUES (1, 'Crêpe Classique')"))
        connection.execute(text("INSERT INTO recipe_version (id, recipe_id, version) VALUES (1, 1, 1)"))
        connection.execute(
            text(
                "INSERT INTO modifier_group (id, recipe_version_id, name, hidden) "
                "VALUES (1, 1, 'Legacy Toppings', 1)"
            )
        )
        connection.execute(
            text("INSERT INTO recipe_modifier_group (id, recipe_id, modifier_group_id) VALUES (1, 1, 1)")
        )
    return 1


def _create_global_group(engine) -> int:
    """Create a global group through the ORM, the way the endpoint the catalog
    screen posts to does. Returns its id.

    Every test leads with this call, because it is the action the defect breaks:
    against the legacy shape it raises
    `IntegrityError: NOT NULL constraint failed: modifier_group.recipe_version_id`.
    """
    with session_factory(engine)() as session:
        session.add(ModifierGroup(name=GLOBAL_GROUP_NAME))
        session.commit()
        return session.scalar(select(ModifierGroup.id).where(ModifierGroup.name == GLOBAL_GROUP_NAME))


def _schema_dump(engine) -> list:
    """Every object name and its DDL — the whole-schema fingerprint."""
    with engine.begin() as connection:
        return connection.execute(text("SELECT name, sql FROM sqlite_master ORDER BY name")).all()


def _foreign_key_check(engine) -> list:
    """The rows SQLite reports as violating a foreign key — empty means clean."""
    with engine.connect() as connection:
        return connection.execute(text("PRAGMA foreign_key_check")).all()


@pytest.fixture()
def engine(tmp_path):
    return build_engine(tmp_path / "kitchen.db")


def test_a_pure_pre_rewire_database_is_healed_so_a_global_group_can_be_created(engine):
    """The constraint alone is the defect: once `create_schema` has run, the
    anchor is nullable and a global group is accepted."""
    _pre_rewire_database(engine)
    create_schema(engine)

    group_id = _create_global_group(engine)

    anchor = next(
        column for column in inspect(engine).get_columns("modifier_group") if column["name"] == "recipe_version_id"
    )
    assert anchor["nullable"], "the legacy NOT NULL is what refuses a global group"
    with session_factory(engine)() as session:
        assert session.get(ModifierGroup, group_id).recipe_version_id is None, "a global group carries no anchor"


def test_the_live_shape_keeps_its_legacy_rows_and_dish_references(engine):
    """The rebuild replaces the table, so what it must not lose is everything an
    upgraded kitchen already carries: the version-scoped row's identity and
    flags, and the dish that references it."""
    group_id = _live_shape_database(engine)
    create_schema(engine)

    _create_global_group(engine)

    with session_factory(engine)() as session:
        legacy = session.get(ModifierGroup, group_id)
        assert (legacy.name, legacy.recipe_version_id, legacy.hidden) == (
            "Legacy Toppings",
            1,
            True,
        ), "the legacy row keeps its id, name, version anchor and hidden flag"
        reference = session.get(RecipeModifierGroup, 1)
        assert reference.group.id == group_id, "the dish reference still resolves to the same group"
        assert reference.group.name == "Legacy Toppings"
    assert _foreign_key_check(engine) == [], "the rebuild left no orphan behind"


def test_create_schema_is_idempotent_after_the_heal(engine):
    """A healed kitchen runs the migration on every later start: the second run
    must be a no-op, schema and rows alike."""
    _live_shape_database(engine)
    create_schema(engine)
    group_id = _create_global_group(engine)
    before = _schema_dump(engine)

    create_schema(engine)

    assert _schema_dump(engine) == before, "a second run must rebuild nothing"
    assert _foreign_key_check(engine) == []
    with session_factory(engine)() as session:
        assert session.get(ModifierGroup, group_id).recipe_version_id is None, "the healed anchor stays healed"