"""Tests for the `recipe_line` migration that lets a recipe take a recipe (feature 004).

SQLite can neither add a CHECK constraint to an existing table nor drop a NOT NULL, so
a kitchen that already exists has its `recipe_line` table rebuilt in place by
`app.models.create_schema`. These tests build the pre-feature shape by hand — the
exact DDL the shipped `kitchen.db` carries — and assert the externally observable
behaviour:

* every existing row keeps its id, version, ingredient and quantity; the old shape is
  a strict subset of the new one, so nothing is rewritten or dropped;
* the rebuilt table accepts a sub-recipe line and refuses a line with neither source;
* `create_schema` is idempotent: running it again changes nothing.
"""

import pytest
from sqlalchemy import inspect, text

from app.db import build_engine, session_factory
from app.models import create_schema

# The pre-feature DDL, copied from the shipped database's `sqlite_master`.
OLD_RECIPE_LINE = """CREATE TABLE recipe_line (
    id INTEGER NOT NULL,
    recipe_version_id INTEGER NOT NULL,
    ingredient_id INTEGER NOT NULL,
    quantity_per_batch INTEGER NOT NULL,
    PRIMARY KEY (id),
    CHECK (quantity_per_batch > 0),
    FOREIGN KEY(recipe_version_id) REFERENCES recipe_version (id),
    FOREIGN KEY(ingredient_id) REFERENCES ingredient (id)
)"""


def _old_shaped_database(engine) -> int:
    """Create the pre-feature schema and one flour line, returning that line's id."""
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE ingredient (id INTEGER PRIMARY KEY, name TEXT UNIQUE)"))
        connection.execute(text("CREATE TABLE recipe (id INTEGER PRIMARY KEY, name TEXT UNIQUE)"))
        connection.execute(text("CREATE TABLE recipe_version (id INTEGER PRIMARY KEY, recipe_id INTEGER, version INTEGER)"))
        connection.execute(text(OLD_RECIPE_LINE))
        connection.execute(text("INSERT INTO ingredient (id, name) VALUES (1, 'Flour')"))
        connection.execute(text("INSERT INTO recipe (id, name) VALUES (1, 'Crêpe Classique')"))
        connection.execute(text("INSERT INTO recipe_version (id, recipe_id, version) VALUES (1, 1, 1)"))
        connection.execute(
            text("INSERT INTO recipe_line (id, recipe_version_id, ingredient_id, quantity_per_batch) VALUES (7, 1, 1, 1000000)")
        )
    return 7


def _table_sql(engine) -> str:
    """`recipe_line`'s DDL as SQLite stores it."""
    with engine.begin() as connection:
        return connection.execute(text("SELECT sql FROM sqlite_master WHERE name = 'recipe_line'")).scalar()


@pytest.fixture()
def engine(tmp_path):
    return build_engine(tmp_path / "kitchen.db")


def test_an_existing_database_gains_the_sub_recipe_column_without_losing_rows(engine):
    line_id = _old_shaped_database(engine)

    create_schema(engine)

    columns = {column["name"] for column in inspect(engine).get_columns("recipe_line")}
    assert "sub_recipe_version_id" in columns, "the rebuilt table must carry the nested-dish column"
    assert columns == {"id", "recipe_version_id", "ingredient_id", "sub_recipe_version_id", "quantity_per_batch"}

    with session_factory(engine)() as session:
        rows = session.execute(
            text("SELECT id, recipe_version_id, ingredient_id, quantity_per_batch FROM recipe_line")
        ).all()
    assert rows == [(line_id, 1, 1, 1_000_000)], "the existing line must survive unchanged"


def test_the_migrated_table_accepts_a_nested_dish_line_and_refuses_an_empty_one(engine):
    _old_shaped_database(engine)
    create_schema(engine)

    with engine.begin() as connection:
        connection.execute(text("INSERT INTO recipe_version (id, recipe_id, version) VALUES (2, 1, 2)"))
        connection.execute(
            text(
                "INSERT INTO recipe_line (id, recipe_version_id, sub_recipe_version_id, quantity_per_batch) "
                "VALUES (8, 2, 1, 3)"
            )
        )

    with engine.begin() as connection:
        # Neither source: the CHECK the old table could not express.
        with pytest.raises(Exception) as exc:
            connection.execute(text("INSERT INTO recipe_line (id, recipe_version_id, quantity_per_batch) VALUES (9, 2, 1)"))
        assert "CHECK" in str(exc.value).upper()

        # Both sources: the same rule seen from the other side.
        with pytest.raises(Exception) as exc:
            connection.execute(
                text(
                    "INSERT INTO recipe_line (id, recipe_version_id, ingredient_id, sub_recipe_version_id, quantity_per_batch) "
                    "VALUES (10, 2, 1, 1, 1)"
                )
            )
        assert "CHECK" in str(exc.value).upper()


def test_create_schema_is_idempotent_after_the_migration(engine):
    _old_shaped_database(engine)
    create_schema(engine)
    before = [column["name"] for column in inspect(engine).get_columns("recipe_line")]
    before_sql = _table_sql(engine)

    create_schema(engine)

    assert [column["name"] for column in inspect(engine).get_columns("recipe_line")] == before
    assert _table_sql(engine) == before_sql
