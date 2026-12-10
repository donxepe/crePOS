"""Schema-level guarantees for dish categories (dish-categories 1.1 -> src/app/models/category.py).

The dish-categories spec delta pins the data contract this change is built on:

* "Categories are managed by managers. Managers SHALL be able to create, rename,
  and reorder categories. Each category SHALL have a unique name and a
  manager-chosen display order." (spec R1)
* "A dish belongs to at most one category. Each dish SHALL have at most one
  category; a dish SHALL be assignable to a category or left uncategorized."
  (spec R2)
* Design D1: "`Category` entity: `id`, `name` (unique), `sort_order`, `hidden`."
* Design D2: "`Recipe.category_id` nullable FK, one category per dish. Null
  means uncategorized."
* Design D9: "Schema via the idempotent pattern. A `category` table and a
  `recipe.category_id` column are added in `src/app/models/__init__.py` with
  the existing `ALTER TABLE … ADD COLUMN` style." — re-running setup does not
  error, and an existing kitchen gains the schema without losing its rows.

These tests pin that schema contract:

* a fresh database gets the `category` table with the columns D1 names, and
  `recipe` carries `category_id`;
* a category persists with its unique name and display order, and a duplicate
  name is refused by the database;
* a dish references one category, and an uncategorized dish has none;
* `create_schema` is idempotent: a second run changes nothing;
* an existing database gains the category schema without losing its rows.

RED until `app/models/category.py` (dish-categories 1.2) exists: the interface
the implementation task must provide is `Category` on `app.models.category`
(table `category`; columns `id`, unique `name`, `sort_order`, `hidden`),
`Recipe.category_id` — a nullable `ForeignKey("category.id")` — on
`app.models.recipe.Recipe`, and the idempotent additions registered by
`app.models.create_schema`.
"""

import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

from app.db import build_engine, session_factory
from app.models import create_schema
from app.models.category import Category
from app.models.recipe import Recipe


@pytest.fixture()
def engine(tmp_path):
    return build_engine(tmp_path / "kitchen.db")


def _schema_dump(engine) -> list:
    """Every object name and its DDL — the whole-schema fingerprint."""
    with engine.begin() as connection:
        return connection.execute(text("SELECT name, sql FROM sqlite_master ORDER BY name")).all()


def test_a_fresh_database_gets_the_category_schema(engine):
    create_schema(engine)
    inspector = inspect(engine)
    assert "category" in inspector.get_table_names()
    category_columns = {column["name"] for column in inspector.get_columns("category")}
    assert {"id", "name", "sort_order", "hidden"} <= category_columns, (
        "category is missing " + str(sorted({"id", "name", "sort_order", "hidden"} - category_columns))
    )
    recipe_columns = {column["name"] for column in inspector.get_columns("recipe")}
    assert "category_id" in recipe_columns, "recipe is missing category_id"


def test_a_category_persists_with_its_unique_name_and_display_order(engine):
    create_schema(engine)
    with session_factory(engine)() as session:
        session.add_all([
            Category(name="Dulces", sort_order=2),
            Category(name="Bebidas", sort_order=1),
        ])
        session.commit()

    # A fresh session reads the rows back from the database, not from an
    # identity map: name and display order survive the commit.
    with session_factory(engine)() as session:
        assert session.scalar(select(Category).where(Category.name == "Dulces")).sort_order == 2
        assert session.scalar(select(Category).where(Category.name == "Bebidas")).sort_order == 1

    # The unique name (D1) is enforced by the database, not just the API.
    with session_factory(engine)() as session:
        session.add(Category(name="Dulces", sort_order=5))
        with pytest.raises(IntegrityError):
            session.commit()


def test_a_dish_references_one_category(engine):
    create_schema(engine)
    with session_factory(engine)() as session:
        category = Category(name="Postres", sort_order=1)
        session.add(category)
        session.flush()
        category_id = category.id
        session.add(Recipe(name="Crêpe Classique", category_id=category_id))
        session.commit()

    with session_factory(engine)() as session:
        recipe = session.scalar(select(Recipe).where(Recipe.name == "Crêpe Classique"))
        assert recipe.category_id == category_id


def test_an_uncategorized_dish_has_no_category(engine):
    create_schema(engine)
    with session_factory(engine)() as session:
        session.add(Recipe(name="Crêpe Classique"))
        session.commit()

    with session_factory(engine)() as session:
        recipe = session.scalar(select(Recipe).where(Recipe.name == "Crêpe Classique"))
        assert recipe.category_id is None


def test_create_schema_is_idempotent_on_an_existing_database(engine):
    create_schema(engine)
    before = _schema_dump(engine)
    create_schema(engine)
    assert _schema_dump(engine) == before, "a second run must change nothing"


def test_an_existing_database_gains_the_category_schema_without_losing_its_rows(engine):
    """The upgrade path a kitchen that predates the change takes: strip the
    two additions, plant an ordinary dish, and let the next `create_schema`
    run bring the schema back around it."""
    create_schema(engine)
    with session_factory(engine)() as session:
        session.add(Recipe(name="Crêpe Classique"))
        session.commit()

    with engine.begin() as connection:
        # SQLite refuses to drop a column named in a table-level FOREIGN KEY
        # clause, so the pre-change recipe table is rebuilt without
        # `category_id` — the same table-rebuild idiom the repo's own
        # migrations use for constrained tables.
        connection.execute(text(
            "CREATE TABLE recipe_prechange ("
            "id INTEGER NOT NULL, name VARCHAR NOT NULL, current_version_id INTEGER,"
            " PRIMARY KEY (id), UNIQUE (name),"
            " FOREIGN KEY(current_version_id) REFERENCES recipe_version (id))"
        ))
        connection.execute(text(
            "INSERT INTO recipe_prechange (id, name, current_version_id)"
            " SELECT id, name, current_version_id FROM recipe"
        ))
        connection.execute(text("DROP TABLE recipe"))
        connection.execute(text("ALTER TABLE recipe_prechange RENAME TO recipe"))
        connection.execute(text("DROP TABLE category"))
    create_schema(engine)  # the upgrade run an existing kitchen takes

    inspector = inspect(engine)
    assert "category" in inspector.get_table_names()
    assert "category_id" in {column["name"] for column in inspector.get_columns("recipe")}
    with session_factory(engine)() as session:
        recipe = session.scalar(select(Recipe).where(Recipe.name == "Crêpe Classique"))
        assert recipe is not None, "the pre-change dish must survive the upgrade"
        assert recipe.category_id is None
