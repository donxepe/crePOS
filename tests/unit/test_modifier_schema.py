"""Schema-level guarantees for the modifier entities (order-modifiers 1.1 and
shared-topping-catalog 1.1 -> src/app/models/modifier.py).

The order-modifiers delta requires modifiers to be first-class catalog
entities, never a standalone sellable product, with each option carrying a
whole-cent `price_delta_cents` and optional ingredient-consumption rows
mirroring `RecipeLine`; its design D6 snapped them onto the immutable recipe
version. The shared-topping-catalog change makes the catalog global (its D1):
a group needs no recipe version to exist, both catalog tables carry a
soft-hide `hidden` flag, and dishes reference the groups they offer through
the `recipe_modifier_group` join (D2). These tests pin the schema contract:

* `create_schema` creates `modifier_group`, `modifier_option` and
  `modifier_option_ingredient` on a fresh database, with the columns the spec
  names;
* an existing database gains the three tables on the next `create_schema`
  run, and its existing rows survive unchanged;
* `create_schema` is idempotent: a second run changes nothing;
* a group attaches to a version, an option carries its delta, and the
  consumption rows are optional — and a zero-quantity consumption row is
  refused, the `RecipeLine` CHECK mirrored here;
* a fresh database gets the global catalog shape: the join table, the two
  `hidden` flags, and the detached nullable version anchor — a global group
  needs no version, a dish references a group through the join, and a
  duplicate reference is refused by the UNIQUE constraint.
"""

import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

from app.db import build_engine, session_factory
from app.models import create_schema
from app.models.ingredient import Ingredient
from app.models.modifier import ModifierGroup, ModifierOption, ModifierOptionIngredient
from app.models.recipe import Recipe, RecipeLine, RecipeModifierGroup, RecipeVersion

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
        # The legacy anchor still works: a group hangs off the existing version
        # through its nullable FK, foreign keys intact.
        group = ModifierGroup(name="Onions", recipe_version_id=version.id)
        group.options = [ModifierOption(name="No onions", price_delta_cents=0)]
        session.add(group)
        session.commit()
        reloaded = session.scalar(
            select(ModifierGroup).where(ModifierGroup.recipe_version_id == version.id)
        )
        assert reloaded.name == "Onions"
        assert reloaded.options[0].price_delta_cents == 0


def test_create_schema_is_idempotent_on_an_existing_database(engine):
    create_schema(engine)
    before = _schema_dump(engine)
    create_schema(engine)
    assert _schema_dump(engine) == before, "a second run must change nothing"


def test_a_group_attaches_to_a_version_with_its_delta_and_optional_consumption(engine):
    """The legacy anchor still works (the nullable column the catalog kept,
    design Migration Plan): a group attaches to a version through its FK, an
    option carries its delta, and the consumption rows are optional."""
    create_schema(engine)
    with session_factory(engine)() as session:
        cheese = Ingredient(name="Cheese", unit_of_measure="kg")
        crepe = Recipe(name="Crêpe Classique")
        version = RecipeVersion(version=1, plates_per_batch=10, selling_price_cents=900)
        crepe.versions.append(version)
        session.add_all([cheese, crepe])
        session.commit()  # version.id is assigned here, for the group's FK
        onions = ModifierGroup(name="Onions", recipe_version_id=version.id)
        no_onions = ModifierOption(name="No onions", price_delta_cents=0)
        extra_cheese = ModifierOption(name="Extra cheese", price_delta_cents=50)
        onions.options = [no_onions, extra_cheese]
        extra_cheese.ingredients = [
            ModifierOptionIngredient(ingredient=cheese, quantity_per_batch=CHEESE_MG)
        ]
        session.add(onions)
        session.commit()

    with session_factory(engine)() as session:
        version = session.scalar(select(RecipeVersion))
        groups = session.scalars(
            select(ModifierGroup).where(ModifierGroup.recipe_version_id == version.id)
        ).all()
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
        session.add_all([cheese, crepe])
        session.flush()  # version.id is assigned here, for the group's FK
        onions = ModifierGroup(name="Onions", recipe_version_id=version.id)
        extra_cheese = ModifierOption(name="Extra cheese", price_delta_cents=50)
        onions.options = [extra_cheese]
        extra_cheese.ingredients = [
            ModifierOptionIngredient(ingredient=cheese, quantity_per_batch=0)
        ]
        session.add(onions)
        session.flush()  # the zero-quantity consumption row trips the CHECK
    assert "CHECK" in str(exc.value).upper()
    with session_factory(engine)() as session:
        for table in MODIFIER_TABLES:
            assert session.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar() == 0


def test_a_fresh_database_gets_the_global_catalog_shape(engine):
    """The shared catalog (shared-topping-catalog 1.1): the schema applies
    cleanly to an empty database and the new tables and columns exist — the
    join, the soft-hide flags on both catalog tables, and the detached,
    nullable version anchor."""
    create_schema(engine)
    inspector = inspect(engine)
    assert "recipe_modifier_group" in set(inspector.get_table_names())
    columns = {
        table: {column["name"]: column for column in inspector.get_columns(table)}
        for table in ("modifier_group", "modifier_option", "recipe_modifier_group")
    }
    assert {"name", "hidden"} <= set(columns["modifier_group"])
    assert {"modifier_group_id", "name", "price_delta_cents", "hidden"} <= set(columns["modifier_option"])
    assert {"recipe_id", "modifier_group_id"} <= set(columns["recipe_modifier_group"])
    # Detached: the legacy version anchor is nullable, the flags are not.
    assert columns["modifier_group"]["recipe_version_id"]["nullable"] is True
    assert columns["modifier_group"]["hidden"]["nullable"] is False
    assert columns["modifier_option"]["hidden"]["nullable"] is False


def test_a_global_group_needs_no_version_and_a_dish_references_it(engine):
    """The catalog is global (D1/D2): a group exists without a version, and a
    dish offers it through the recipe-level join."""
    create_schema(engine)
    with session_factory(engine)() as session:
        crepe = Recipe(name="Crêpe Classique")
        bananas = ModifierGroup(name="Bananas")
        bananas.options = [ModifierOption(name="Extra banana", price_delta_cents=50)]
        session.add_all([crepe, bananas])
        session.commit()

    with session_factory(engine)() as session:
        group = session.scalar(select(ModifierGroup))
        assert group.recipe_version_id is None  # detached: no version owns it
        assert group.hidden is False  # visible by default
        dish = session.scalar(select(Recipe))
        session.add(RecipeModifierGroup(recipe=dish, group=group))
        session.commit()

    with session_factory(engine)() as session:
        reference = session.scalar(select(RecipeModifierGroup))
        assert reference.recipe.name == "Crêpe Classique"
        assert reference.group.name == "Bananas"
        assert reference.group.options[0].price_delta_cents == 50


def test_a_duplicate_group_reference_is_refused(engine):
    """One reference of a group per dish — the UNIQUE constraint is the second
    line of defence, as every other entity's is."""
    create_schema(engine)
    with pytest.raises(IntegrityError) as exc, session_factory(engine)() as session:
        crepe = Recipe(name="Crêpe Classique")
        bananas = ModifierGroup(name="Bananas")
        session.add_all([crepe, bananas])
        session.flush()  # the ids the join rows need
        session.add_all(
            [
                RecipeModifierGroup(recipe_id=crepe.id, modifier_group_id=bananas.id),
                RecipeModifierGroup(recipe_id=crepe.id, modifier_group_id=bananas.id),
            ]
        )
        session.flush()
    assert "UNIQUE" in str(exc.value).upper()
    with session_factory(engine)() as session:
        assert session.execute(text("SELECT COUNT(*) FROM recipe_modifier_group")).scalar() == 0