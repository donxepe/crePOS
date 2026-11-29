"""Unit tests for recipes that take other recipes (feature 004).

The kitchen's own example: a "Crepa base" made of flour, milk and eggs, and a
"Morra básica" that consumes plates of it alongside strawberries and nutella.
These drive `services/recipes.py::save_version`, `services/costing.py::version_cost`,
`services/recipes.py::requirements` and `services/production.py::log_production`
against the rules the nesting adds to data-model.md §RecipeLine:

* a line names exactly one source — `ingredient_id` or `recipe_id`, never both;
* a nested recipe must already have a saved version, and the version in force is
  snapshotted on the line, so editing the nested dish later cannot reprice a version
  that was already saved (FR-007, INV-3);
* FR-014 / INV-7 hold over the *expanded* recipe: the save is refused naming the
  deepest ingredient nobody has bought, not the dish that hides it;
* cost, the requirement projection and the logged deduction all expand nesting to the
  same leaf ingredients, so what the screen says a plate needs is what logging takes
  (INV-6, SC-002);
* an ingredient reached twice — directly and through a nested dish — is one line with
  the quantities summed, because stock is one balance (INV-1).

Quantities below are integer minor units (research R3): kg -> mg, L -> mL, pieces -> 1,
and a nested dish's quantity is a whole number of plates of it (`app.units.PLATES`).
"""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import build_engine, session_factory
from app.errors import (
    INSUFFICIENT_STOCK,
    MISSING_PRICE,
    NOT_FOUND,
    VALIDATION_ERROR,
    DomainError,
)
from app.models import create_schema
from app.models.ingredient import Ingredient, IngredientPrice, IngredientStock
from app.models.recipe import Recipe, RecipeLine, RecipeVersion
from app.models.user import User
from app.services.costing import version_cost
from app.services.production import log_production
from app.services.recipes import requirements, save_version, version_summary

FLOUR_MG = 1_000_000  # 1.000 kg of flour per batch of Crepa base
MILK_ML = 400  # 0.400 L of milk per batch of Crepa base
EGGS = 3  # 3 eggs per batch of Crepa base
CREPA_BATCH = 10
STRAWBERRY_MG = 500_000  # 0.500 kg per batch of Morra básica
NUTELLA_MG = 200_000  # 0.200 kg per batch of Morra básica
CREPA_PLATES_PER_MORRA_BATCH = 8  # 8 plates of Crepa base per batch of Morra básica
MORRA_BATCH = 4

# What one batch of Morra básica is really made of, once Crepa base is expanded:
# 8/10 of a Crepa batch, plus the fruit and the spread. Quantities are the
# requirement projection's, which round UP (INV-6) — 2.4 eggs becomes 3 — where
# costing the same batch rounds half-up and books 2.
_MORRA_BATCH_LEAVES: tuple[tuple[str, str, str, int], ...] = (
    ("Flour", "kg", "0.800", 60),
    ("Milk", "L", "0.320", 90),
    ("Eggs", "pieces", "3.000", 30),
    ("Strawberries", "kg", "0.500", 100),
    ("Nutella", "kg", "0.200", 300),
)


@pytest.fixture()
def session(tmp_path) -> Session:
    """A session over a throwaway kitchen database with the full schema."""
    engine = build_engine(tmp_path / "kitchen.db")
    create_schema(engine)
    with session_factory(engine)() as session:
        yield session


def _ingredient(session: Session, name: str, unit: str = "kg", unit_cost_cents: int | None = None) -> Ingredient:
    """An ingredient with its 1:1 balance row, optionally already priced."""
    item = Ingredient(name=name, unit_of_measure=unit, min_stock_quantity=0)
    item.stock = IngredientStock(quantity=0)
    session.add(item)
    session.flush()
    if unit_cost_cents is not None:
        session.add(IngredientPrice(ingredient_id=item.id, unit_cost_cents=unit_cost_cents))
    session.commit()
    return item


def _recipe(session: Session, name: str) -> Recipe:
    recipe = Recipe(name=name)
    session.add(recipe)
    session.commit()
    return recipe


def _ingredient_line(ingredient: Ingredient, quantity_per_batch: int) -> dict[str, int]:
    return {"ingredient_id": ingredient.id, "quantity_per_batch": quantity_per_batch}


def _recipe_line(recipe: Recipe, plates: int) -> dict[str, int]:
    return {"recipe_id": recipe.id, "quantity_per_batch": plates}


def _crepa_base(session: Session) -> tuple[Recipe, dict[str, Ingredient]]:
    """The kitchen's base crepe: flour, milk and eggs, 10 plates per batch."""
    flour = _ingredient(session, "Flour", "kg", 60)
    milk = _ingredient(session, "Milk", "L", 90)
    eggs = _ingredient(session, "Eggs", "pieces", 30)
    crepa = _recipe(session, "Crepa base")
    save_version(
        session,
        crepa.id,
        plates_per_batch=CREPA_BATCH,
        selling_price_cents=200,
        lines=[
            _ingredient_line(flour, FLOUR_MG),
            _ingredient_line(milk, MILK_ML),
            _ingredient_line(eggs, EGGS),
        ],
    )
    return crepa, {"flour": flour, "milk": milk, "eggs": eggs}


def _morra(session: Session, crepa: Recipe) -> tuple[Recipe, dict[str, Ingredient]]:
    """The finished dish: 8 plates of Crepa base plus fruit and spread."""
    strawberries = _ingredient(session, "Strawberries", "kg", 100)
    nutella = _ingredient(session, "Nutella", "kg", 300)
    morra = _recipe(session, "Morra básica")
    save_version(
        session,
        morra.id,
        plates_per_batch=MORRA_BATCH,
        selling_price_cents=600,
        lines=[
            _recipe_line(crepa, CREPA_PLATES_PER_MORRA_BATCH),
            _ingredient_line(strawberries, STRAWBERRY_MG),
            _ingredient_line(nutella, NUTELLA_MG),
        ],
    )
    return morra, {"strawberries": strawberries, "nutella": nutella}


def _user(session: Session) -> User:
    user = User(login_name="chef", display_name="Chef", password_hash="x")
    session.add(user)
    session.commit()
    return user


def _balance(session: Session, ingredient: Ingredient) -> int:
    return session.scalar(select(IngredientStock.quantity).where(IngredientStock.ingredient_id == ingredient.id)) or 0


def _stock(session: Session, ingredient: Ingredient, quantity: int) -> None:
    session.execute(
        IngredientStock.__table__.update().where(IngredientStock.ingredient_id == ingredient.id).values(quantity=quantity)
    )
    session.commit()


# --- a line names exactly one source ------------------------------------------


def test_a_line_naming_both_an_ingredient_and_a_recipe_is_refused(session):
    crepa, ingredients = _crepa_base(session)
    morra = _recipe(session, "Morra básica")

    with pytest.raises(DomainError) as exc:
        save_version(
            session,
            morra.id,
            plates_per_batch=4,
            selling_price_cents=600,
            lines=[
                {"ingredient_id": ingredients["flour"].id, "recipe_id": crepa.id, "quantity_per_batch": 4},
            ],
        )

    assert exc.value.code == VALIDATION_ERROR
    assert "one source" in exc.value.message
    assert morra.current_version_id is None


def test_a_line_naming_nothing_is_refused(session):
    morra = _recipe(session, "Morra básica")

    with pytest.raises(DomainError) as exc:
        save_version(
            session,
            morra.id,
            plates_per_batch=4,
            selling_price_cents=600,
            lines=[{"quantity_per_batch": 4}],
        )

    assert exc.value.code == VALIDATION_ERROR
    assert morra.current_version_id is None


def test_a_nested_recipe_that_has_never_been_saved_is_refused(session):
    strawberry = _ingredient(session, "Strawberries", "kg", 100)
    unsaved = _recipe(session, "Crepa base")
    morra = _recipe(session, "Morra básica")

    with pytest.raises(DomainError) as exc:
        save_version(
            session,
            morra.id,
            plates_per_batch=4,
            selling_price_cents=600,
            lines=[_recipe_line(unsaved, 8), _ingredient_line(strawberry, STRAWBERRY_MG)],
        )

    assert exc.value.code == VALIDATION_ERROR
    assert "no saved version" in exc.value.message
    assert "Crepa base" in exc.value.message
    assert morra.current_version_id is None


def test_a_line_naming_a_recipe_that_does_not_exist_is_not_found(session):
    morra = _recipe(session, "Morra básica")

    with pytest.raises(DomainError) as exc:
        save_version(
            session,
            morra.id,
            plates_per_batch=4,
            selling_price_cents=600,
            lines=[{"recipe_id": 999, "quantity_per_batch": 8}],
        )

    assert exc.value.code == NOT_FOUND
    assert morra.current_version_id is None


def test_the_same_nested_dish_on_two_lines_is_rejected(session):
    crepa, _ = _crepa_base(session)
    morra = _recipe(session, "Morra básica")

    with pytest.raises(DomainError) as exc:
        save_version(
            session,
            morra.id,
            plates_per_batch=4,
            selling_price_cents=600,
            lines=[_recipe_line(crepa, 4), _recipe_line(crepa, 4)],
        )

    assert exc.value.code == VALIDATION_ERROR
    assert "Crepa base" in exc.value.message
    assert morra.current_version_id is None


# --- FR-014 over the expanded recipe ------------------------------------------


def test_a_nested_dish_made_of_an_unpriced_ingredient_cannot_be_saved(session):
    """FR-014 is checked over the expansion, so a version saved outside `save_version`
    cannot smuggle an unpriced leaf into a dish that looks costable.

    Through the API every nested dish is already priced (its own save refused the
    missing price), so this is the second line of defence: the refusal names the
    ingredient nobody has bought, not the dish that hides it.
    """
    flour = _ingredient(session, "Flour", "kg", 60)
    milk = _ingredient(session, "Milk", "L", 90)
    eggs = _ingredient(session, "Eggs", "pieces")  # never bought, so never priced
    crepa = _recipe(session, "Crepa base")
    smuggled = RecipeVersion(recipe_id=crepa.id, version=1, plates_per_batch=CREPA_BATCH, selling_price_cents=200)
    session.add(smuggled)
    session.flush()
    session.add_all(
        [
            RecipeLine(recipe_version_id=smuggled.id, ingredient_id=flour.id, quantity_per_batch=FLOUR_MG),
            RecipeLine(recipe_version_id=smuggled.id, ingredient_id=milk.id, quantity_per_batch=MILK_ML),
            RecipeLine(recipe_version_id=smuggled.id, ingredient_id=eggs.id, quantity_per_batch=EGGS),
        ]
    )
    crepa.current_version_id = smuggled.id
    session.commit()

    strawberry = _ingredient(session, "Strawberries", "kg", 100)
    morra = _recipe(session, "Morra básica")

    with pytest.raises(DomainError) as exc:
        save_version(
            session,
            morra.id,
            plates_per_batch=MORRA_BATCH,
            selling_price_cents=600,
            lines=[_recipe_line(crepa, 8), _ingredient_line(strawberry, STRAWBERRY_MG)],
        )

    assert exc.value.code == MISSING_PRICE
    assert "Eggs" in exc.value.message
    assert "Eggs" in exc.value.details[0]
    assert morra.current_version_id is None


# --- cost, projection and deduction all expand the same way -------------------


def test_a_nested_dish_is_costed_as_the_ingredients_it_is_made_of(session):
    """One batch of Morra básica = 0.8 kg flour + 0.32 L milk + 2 eggs + fruit + spread."""
    crepa, _ = _crepa_base(session)
    morra, _extras = _morra(session, crepa)

    # Crepa base alone: 60 + 36 + 90 = 186 cents per batch.
    crepa_cost = version_cost(session, crepa.current_version, crepa.current_version.created_at)
    assert crepa_cost.batch_cents == 186

    # Morra básica takes 8/10 of a Crepa batch: 48 flour + 29 milk + 60 eggs,
    # plus 50 strawberries + 60 nutella = 247 cents.
    morra_cost = version_cost(session, morra.current_version, morra.current_version.created_at)
    assert morra_cost.batch_cents == 247, f"nested cost must be the expanded leaves, got {morra_cost.batch_cents}"
    assert morra_cost.plate_cents == 62  # round_half_up(247 / 4)
    assert morra_cost.margin_cents == 600 - 62


def test_the_requirement_projection_lists_ingredients_not_nested_dishes(session):
    """`required` answers in things a cook can buy, and sums a leaf reached twice."""
    crepa, ingredients = _crepa_base(session)
    morra, _ = _morra(session, crepa)

    projection = requirements(session, morra.current_version, MORRA_BATCH)  # exactly one batch
    names = {name: quantity for name, _unit, quantity, _cost in _MORRA_BATCH_LEAVES}
    by_name = {
        session.get(Ingredient, row["ingredient_id"]).name: row["quantity"] for row in projection["required"]
    }
    assert by_name == names, "the projection must list the expanded leaves, and only them"
    assert by_name["Flour"] == "0.800", "8 plates of a 10-plate batch takes 0.800 kg"
    assert by_name["Milk"] == "0.320"
    assert by_name["Eggs"] == "3.000", "2.4 eggs round up to 3: a projection never under-states (INV-6)"

    # Flour both directly and inside the base is one requirement, not two rows.
    flour_direct = _ingredient_line(ingredients["flour"], 100_000)
    save_version(
        session,
        morra.id,
        plates_per_batch=MORRA_BATCH,
        selling_price_cents=600,
        lines=[
            _recipe_line(crepa, CREPA_PLATES_PER_MORRA_BATCH),
            flour_direct,
        ],
    )
    summed = requirements(session, morra.current_version, MORRA_BATCH)
    flour_rows = [row for row in summed["required"] if row["ingredient_id"] == ingredients["flour"].id]
    assert len(flour_rows) == 1, "one leaf, one deduction"
    assert flour_rows[0]["quantity"] == "0.900", "0.800 from the base plus 0.100 directly"


def test_a_fractional_run_rounds_up_at_every_level_of_nesting(session):
    """1 plate of a 4-plate batch takes 2 plates of the base, rounded up (INV-6)."""
    crepa, _ = _crepa_base(session)
    morra, _ = _morra(session, crepa)

    projection = requirements(session, morra.current_version, 1)
    by_name = {
        session.get(Ingredient, row["ingredient_id"]).name: row["quantity"] for row in projection["required"]
    }

    assert by_name["Flour"] == "0.200", "ceil(8/4)=2 base plates -> ceil(1.000*2/10)=0.200 kg"
    assert by_name["Milk"] == "0.080"
    assert by_name["Eggs"] == "1.000", "ceil(3*2/10)=1 egg, never 0.6"
    assert by_name["Flour"] != "0.100", "rounding must not drop a residue"


def test_logging_production_deducts_the_leaf_ingredients_of_the_nested_dish(session):
    crepa, ingredients = _crepa_base(session)
    morra, extras = _morra(session, crepa)
    chef = _user(session)
    for ingredient, quantity in (
        (ingredients["flour"], 10_000_000),
        (ingredients["milk"], 4_000),
        (ingredients["eggs"], 30),
        (extras["strawberries"], 10_000_000),
        (extras["nutella"], 10_000_000),
    ):
        _stock(session, ingredient, quantity)

    entry = log_production(session, morra.id, 1, user_id=chef.id)

    used = {line.ingredient_id: line.quantity_used for line in entry.lines}
    assert used[ingredients["flour"].id] == 200_000
    assert used[ingredients["milk"].id] == 80
    assert used[ingredients["eggs"].id] == 1
    assert _balance(session, ingredients["flour"]) == 10_000_000 - 200_000
    assert _balance(session, ingredients["eggs"]) == 29
    assert len(entry.lines) == 5, "one line per leaf ingredient, the nested dish itself is not booked"


def test_a_run_short_on_a_nested_ingredient_blocks_the_whole_entry(session):
    """V-1 is checked on the expanded quantities, so the base's eggs can be the blocker."""
    crepa, ingredients = _crepa_base(session)
    morra, _ = _morra(session, crepa)
    chef = _user(session)
    _stock(session, ingredients["flour"], 10_000_000)
    _stock(session, ingredients["milk"], 4_000)
    _stock(session, ingredients["eggs"], 0)  # nothing on the shelf

    with pytest.raises(DomainError) as exc:
        log_production(session, morra.id, 1, user_id=chef.id)

    assert exc.value.code == INSUFFICIENT_STOCK
    assert any(detail["name"] == "Eggs" for detail in exc.value.details)
    assert _balance(session, ingredients["flour"]) == 10_000_000, "a refused run changes nothing"


# --- the nested version is snapshotted, so the parent's cost does not move ----


def test_editing_the_nested_dish_does_not_reprice_a_saved_parent_version(session):
    """A parent line points at the sub-recipe's version in force, not at the dish."""
    crepa, ingredients = _crepa_base(session)
    morra, extras = _morra(session, crepa)
    before = version_cost(session, morra.current_version, morra.current_version.created_at)

    # The base is rewritten to use twice the flour.
    save_version(
        session,
        crepa.id,
        plates_per_batch=CREPA_BATCH,
        selling_price_cents=200,
        lines=[
            _ingredient_line(ingredients["flour"], 2 * FLOUR_MG),
            _ingredient_line(ingredients["milk"], MILK_ML),
            _ingredient_line(ingredients["eggs"], EGGS),
        ],
    )

    assert version_cost(session, morra.current_version, morra.current_version.created_at) == before, (
        "a saved version must keep the sub-recipe it was saved against (FR-007, INV-3)"
    )

    # A new save of the parent picks up the new base.
    save_version(
        session,
        morra.id,
        plates_per_batch=MORRA_BATCH,
        selling_price_cents=600,
        lines=[
            _recipe_line(crepa, CREPA_PLATES_PER_MORRA_BATCH),
            _ingredient_line(extras["strawberries"], STRAWBERRY_MG),
            _ingredient_line(extras["nutella"], NUTELLA_MG),
        ],
    )
    assert version_cost(session, morra.current_version, morra.current_version.created_at).batch_cents > before.batch_cents


def test_a_version_summary_shows_the_nested_dish_as_a_nested_dish(session):
    crepa, _ = _crepa_base(session)
    morra, _ = _morra(session, crepa)

    summary = version_summary(session, morra.current_version, morra.current_version.created_at)
    nested = [line for line in summary["lines"] if line["kind"] == "recipe"]
    assert len(nested) == 1
    assert nested[0]["recipe_id"] == crepa.id
    assert nested[0]["name"] == "Crepa base"
    assert nested[0]["sub_recipe_version"] == 1
    assert nested[0]["unit_of_measure"] == "plates"
    assert nested[0]["quantity_per_batch"] == "8"

    plain = [line for line in summary["lines"] if line["kind"] == "ingredient"]
    assert {line["name"] for line in plain} == {"Strawberries", "Nutella"}


def test_nesting_three_deep_expands_to_the_leaves(session):
    """Crepa base -> Crepe Classique -> Galette: the galette is still just flour."""
    flour = _ingredient(session, "Flour", "kg", 60)
    crepa = _recipe(session, "Crepa base")
    save_version(
        session, crepa.id, plates_per_batch=10, selling_price_cents=100, lines=[_ingredient_line(flour, FLOUR_MG)]
    )
    crepe = _recipe(session, "Crepe Classique")
    save_version(
        session, crepe.id, plates_per_batch=2, selling_price_cents=300, lines=[_recipe_line(crepa, 4)]
    )
    galette = _recipe(session, "Galette")
    save_version(
        session, galette.id, plates_per_batch=1, selling_price_cents=500, lines=[_recipe_line(crepe, 2)]
    )

    # 2 plates of Crepe Classique = 4 plates of Crepa base = 0.4 kg flour per batch,
    # and one galette plate takes 2 plates of Crepe Classique = the same 0.4 kg.
    projection = requirements(session, galette.current_version, 1)
    assert projection["required"] == [{"ingredient_id": flour.id, "quantity": "0.400"}]
    assert version_cost(session, galette.current_version, galette.current_version.created_at).batch_cents == 24


def test_rewriting_a_base_to_nest_the_dish_built_from_it_does_not_loop(session):
    """Nesting is acyclic by construction: a version only references earlier versions."""
    flour = _ingredient(session, "Flour", "kg", 60)
    milk = _ingredient(session, "Milk", "L", 90)
    base = _recipe(session, "Base")
    save_version(session, base.id, plates_per_batch=1, selling_price_cents=100, lines=[_ingredient_line(flour, FLOUR_MG)])
    derived = _recipe(session, "Derived")
    save_version(session, derived.id, plates_per_batch=1, selling_price_cents=200, lines=[_recipe_line(base, 1)])
    # The base is rewritten to take the derived dish it was built from; the old base
    # version is what `Derived` keeps, so nothing loops.
    save_version(
        session,
        base.id,
        plates_per_batch=1,
        selling_price_cents=150,
        lines=[_ingredient_line(milk, MILK_ML), _recipe_line(derived, 1)],
    )

    # Base v2 = 0.400 L milk (36) + one plate of Derived, which is one plate of
    # Base v1 = 1 kg flour (60).
    assert version_cost(session, base.current_version, base.current_version.created_at).batch_cents == 36 + 60
    # Derived still costs what Base v1 cost: the snapshot did not move.
    assert version_cost(session, derived.current_version, derived.current_version.created_at).batch_cents == 60


def test_a_line_may_name_an_ingredient_and_a_recipe_with_the_same_id(session):
    """The two id spaces overlap, so the line's kind — not its number — decides the source."""
    flour = _ingredient(session, "Flour", "kg", 60)
    dish = _recipe(session, "Crepa base")
    assert flour.id == dish.id, "the collision is the point of the test"
    save_version(session, dish.id, plates_per_batch=10, selling_price_cents=100, lines=[_ingredient_line(flour, FLOUR_MG)])

    morra = _recipe(session, "Morra básica")
    save_version(
        session,
        morra.id,
        plates_per_batch=4,
        selling_price_cents=600,
        lines=[_ingredient_line(flour, 100_000), _recipe_line(dish, 8)],
    )

    leaves = requirements(session, morra.current_version, MORRA_BATCH)["required"]
    flour_total = next(row["quantity"] for row in leaves if row["ingredient_id"] == flour.id)
    assert flour_total == "0.900", "0.100 direct plus 0.800 through the base"


def test_recipe_lines_cannot_have_neither_source_in_the_database(session):
    """The CHECK constraint is the second line of defence behind the service."""
    from sqlalchemy.exc import IntegrityError

    version = RecipeVersion(
        recipe_id=_recipe(session, "Anything").id, version=1, plates_per_batch=1, selling_price_cents=0
    )
    session.add(version)
    session.flush()

    with pytest.raises(IntegrityError):
        session.add(RecipeLine(recipe_version_id=version.id, quantity_per_batch=1))
        session.flush()
