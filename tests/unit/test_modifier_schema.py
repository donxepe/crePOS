"""Schema-level guarantees for the modifier entities (change 1.1 ->
src/app/models/modifier.py; order-modifiers spec, design D6).

The order-modifiers delta requires modifiers to be first-class catalog
entities — "a group of options attached to a recipe version", never a
standalone sellable product — with each option carrying a whole-cent
`price_delta_cents` and optional ingredient-consumption rows mirroring
`RecipeLine`. Design D6 snaps them onto the immutable version: editing a
modifier creates a new recipe version, leaving earlier versions and the order
lines that reference them unchanged (INV-3). These tests pin the schema
contract before the recipe save path (2.1) and the order lines (5.1) that
write and read these tables exist:

* `create_schema` creates `modifier_group`, `modifier_option` and
  `modifier_option_ingredient` on a fresh database, with the columns the spec
  names;
* an existing database gains the three tables on the next `create_schema`
  run, and its existing rows survive unchanged;
* `create_schema` is idempotent: a second run changes nothing;
* a group attaches to a version, an option carries its delta, and the
  consumption rows are optional — and a zero-quantity consumption row is
  refused, the `RecipeLine` CHECK mirrored here.

RED until `src/app/models/modifier.py` exists.
"""

import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

from app.db import build_engine, session_factory
from app.models import create_schema
from app.models.ingredient import Ingredient
from app.models.modifier import ModifierGroup, ModifierOption, ModifierOptionIngredient
from app.models.recipe import Recipe, RecipeLine, RecipeVersion

MODIFIER_TABLES = ("modifier_group", "modifier_option", "modifier_option_ingredient")

CHEESE_MG = 50_000  # "extra cheese": 50 g, in the ingredient's minor unit (research R3)


def _schema_dump(engine) -> list:
    """Every object name and its DDL — the whole-schema fingerprint."""
    with engine.begin() as connection:
        return connection.execute(text("SELECT name, sql FROM sqlite_master ORDER BY name")).all()


@pytest.fixture()
def engine(tmp_path):
    return build_engine(tmp_path / "kitchen.db")


def test_a_fresh_database_gets_the_three_modifier_tables(engine):
    create_schema(engine)
    inspector = inspect(engine)
    assert set(MODIFIER_TABLES) <= set(inspector.get_table_names())
    expected_columns = {
        "modifier_group": {"recipe_version_id", "name"},
        "modifier_option": {"modifier_group_id", "name", "price_delta_cents"},
        "modifier_option_ingredient": {
            "modifier_option_id",
            "ingredient_id",
            "quantity_per_batch",
        },
    }
    for table, expected in expected_columns.items():
        actual = {column["name"] for column in inspector.get_columns(table)}
        assert expected <= actual, f"{table} is missing {sorted(expected - actual)}"


def test_an_existing_database_gains_the_modifier_tables_without_losing_its_rows(engine):
    """The upgrade path a kitchen that predates the change takes: every old
    table is still there, its rows are intact, and the new tables hang off
    them."""
    create_schema(engine)
    with engine.begin() as connection:
        # Drop exactly the three new tables: what remains is the pre-change
        # schema an existing `kitchen.db` carries.
        connection.execute(text("DROP TABLE modifier_option_ingredient"))
        connection.execute(text("DROP TABLE modifier_option"))
        connection.execute(text("DROP TABLE modifier_group"))
    with session_factory(engine)() as session:
        cheese = Ingredient(name="Cheese", unit_of_measure="kg")
        crepe = Recipe(name="Crêpe Classique")
        version = RecipeVersion(version=1, plates_per_batch=10, selling_price_cents=900)
        crepe.versions.append(version)
        version.lines = [RecipeLine(ingredient=cheese, quantity_per_batch=1_000_000)]
        session.add_all([cheese, crepe])
        session.commit()

    create_schema(engine)  # the upgrade run an existing kitchen takes

    assert set(MODIFIER_TABLES) <= set(inspect(engine).get_table_names())
    with session_factory(engine)() as session:
        assert session.scalar(select(Ingredient.name)) == "Cheese"
        version = session.scalar(select(RecipeVersion))
        assert version.version == 1
        assert version.lines[0].ingredient.name == "Cheese"
        # The new tables hang off the existing version, foreign keys intact.
        group = ModifierGroup(name="Onions")
        group.options = [ModifierOption(name="No onions", price_delta_cents=0)]
        version.modifier_groups = [group]
        session.commit()
        reloaded = session.scalar(select(RecipeVersion))
        assert [group.name for group in reloaded.modifier_groups] == ["Onions"]
        assert reloaded.modifier_groups[0].options[0].price_delta_cents == 0


def test_create_schema_is_idempotent_on_an_existing_database(engine):
    create_schema(engine)
    before = _schema_dump(engine)
    create_schema(engine)
    assert _schema_dump(engine) == before, "a second run must change nothing"


def test_a_group_attaches_to_a_version_with_its_delta_and_optional_consumption(engine):
    create_schema(engine)
    with session_factory(engine)() as session:
        cheese = Ingredient(name="Cheese", unit_of_measure="kg")
        crepe = Recipe(name="Crêpe Classique")
        version = RecipeVersion(version=1, plates_per_batch=10, selling_price_cents=900)
        crepe.versions.append(version)
        onions = ModifierGroup(name="Onions")
        no_onions = ModifierOption(name="No onions", price_delta_cents=0)
        extra_cheese = ModifierOption(name="Extra cheese", price_delta_cents=50)
        onions.options = [no_onions, extra_cheese]
        extra_cheese.ingredients = [
            ModifierOptionIngredient(ingredient=cheese, quantity_per_batch=CHEESE_MG)
        ]
        version.modifier_groups = [onions]
        session.add_all([cheese, crepe])
        session.commit()

    with session_factory(engine)() as session:
        version = session.scalar(select(RecipeVersion))
        groups = version.modifier_groups
        assert [group.name for group in groups] == ["Onions"]
        options = groups[0].options
        assert [(option.name, option.price_delta_cents) for option in options] == [
            ("No onions", 0),
            ("Extra cheese", 50),
        ]
        # Consumption rows are optional: "No onions" consumes nothing.
        assert options[0].ingredients == []
        consumed = options[1].ingredients[0]
        assert consumed.ingredient.name == "Cheese"
        assert consumed.quantity_per_batch == CHEESE_MG


def test_a_zero_quantity_consumption_row_is_refused(engine):
    """The consumption rows mirror `RecipeLine`: a quantity of zero or less is
    not a consumption, and the CHECK is the second line of defence."""
    create_schema(engine)
    with pytest.raises(IntegrityError) as exc, session_factory(engine)() as session:
        cheese = Ingredient(name="Cheese", unit_of_measure="kg")
        crepe = Recipe(name="Crêpe Classique")
        version = RecipeVersion(version=1, plates_per_batch=10, selling_price_cents=900)
        crepe.versions.append(version)
        onions = ModifierGroup(name="Onions")
        extra_cheese = ModifierOption(name="Extra cheese", price_delta_cents=50)
        onions.options = [extra_cheese]
        extra_cheese.ingredients = [
            ModifierOptionIngredient(ingredient=cheese, quantity_per_batch=0)
        ]
        version.modifier_groups = [onions]
        session.add_all([cheese, crepe])
        session.flush()
    assert "CHECK" in str(exc.value).upper()
    with session_factory(engine)() as session:
        for table in MODIFIER_TABLES:
            assert session.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar() == 0