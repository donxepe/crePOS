"""Unit tests for recipe versioning (T025; tests first — Principle II).

These drive `src/app/services/recipes.py::save_version` (T028) against the rules
data-model.md states for the recipe entities:

* INV-3 / FR-007 — every save appends an immutable `RecipeVersion` and repoints
  `Recipe.current_version_id`; no version or line is updated in place;
* `version` is 1-based and strictly increases per recipe;
* "a version without lines is invalid" and duplicate ingredient lines are
  rejected at input;
* INV-7 / FR-014 — every line ingredient must already have an
  `IngredientPrice` row; otherwise the save raises `MISSING_PRICE` naming that
  ingredient;
* `plates_per_batch >= 1` and `quantity_per_batch > 0` are enforced before a
  version is written.

Interface these tests pin (RED until T028 exists):

    save_version(session, recipe_id, *, plates_per_batch,
                 selling_price_cents, lines) -> RecipeVersion

`lines` is a sequence of mappings with the contract-shaped keys `ingredient_id`
and `quantity_per_batch`, where quantities are integer minor units (research R3).
A refused save raises `DomainError` and leaves no `RecipeVersion` or
`RecipeLine` row and does not repoint the recipe.

Change 3.1 (shared-topping-catalog) removed that keyword: a version carries no
modifier definitions — the customization catalog is global and a dish references
the groups it offers through the recipe-level join, which the recipe save upserts
in place (D5).
"""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import build_engine, session_factory
from app.errors import MISSING_PRICE, VALIDATION_ERROR, DomainError
from app.models import create_schema
from app.models.ingredient import Ingredient, IngredientPrice, IngredientStock
from app.models.recipe import Recipe, RecipeLine, RecipeVersion
from app.services.recipes import save_version


@pytest.fixture()
def session(tmp_path) -> Session:
    """A session over a throwaway kitchen database with the full schema."""
    engine = build_engine(tmp_path / "kitchen.db")
    create_schema(engine)
    with session_factory(engine)() as session:
        yield session


def _ingredient(session: Session, name: str, unit: str = "kg") -> Ingredient:
    """An ingredient with its 1:1 balance row, created for recipe-line tests."""
    item = Ingredient(name=name, unit_of_measure=unit, min_stock_quantity=0)
    item.stock = IngredientStock(quantity=0)
    session.add(item)
    session.commit()
    return item


def _recipe(session: Session, name: str) -> Recipe:
    """A recipe row without its first version yet."""
    recipe = Recipe(name=name)
    session.add(recipe)
    session.commit()
    return recipe


def _line(ingredient: Ingredient, quantity_per_batch: int) -> dict[str, int]:
    return {"ingredient_id": ingredient.id, "quantity_per_batch": quantity_per_batch}


def _versions(session: Session, recipe_id: int) -> list[RecipeVersion]:
    return list(
        session.scalars(
            select(RecipeVersion).where(RecipeVersion.recipe_id == recipe_id).order_by(RecipeVersion.version)
        ).all()
    )


def _has_no_version_state(session: Session, recipe: Recipe) -> None:
    """A rejected save must not have appended a version or repointed the recipe."""
    assert _versions(session, recipe.id) == []
    session.refresh(recipe)
    assert recipe.current_version_id is None


# --- INV-3 / FR-007: saves append versions and repoint the current pointer ----


def test_the_first_save_creates_version_one_and_repoints_the_recipe(session):
    flour = _ingredient(session, "Flour")
    session.add(IngredientPrice(ingredient_id=flour.id, unit_cost_cents=60))
    session.commit()

    recipe = _recipe(session, "Crêpe Classique")

    version = save_version(
        session,
        recipe.id,
        plates_per_batch=20,
        selling_price_cents=300,
        lines=[_line(flour, 1_000_000)],
    )

    assert version.version == 1, "versions are 1-based"
    session.refresh(recipe)
    assert recipe.current_version_id == version.id
    assert version.plates_per_batch == 20
    assert version.selling_price_cents == 300

    lines = list(
        session.scalars(select(RecipeLine).where(RecipeLine.recipe_version_id == version.id).order_by(RecipeLine.id))
    )
    assert [(line.ingredient_id, line.quantity_per_batch) for line in lines] == [(flour.id, 1_000_000)]


def test_every_save_appends_a_new_version_and_repoints_current_version(session):
    flour = _ingredient(session, "Flour")
    butter = _ingredient(session, "Butter")
    session.add_all([
        IngredientPrice(ingredient_id=flour.id, unit_cost_cents=60),
        IngredientPrice(ingredient_id=butter.id, unit_cost_cents=500),
    ])
    session.commit()

    recipe = _recipe(session, "Crêpe Classique")

    first = save_version(
        session,
        recipe.id,
        plates_per_batch=20,
        selling_price_cents=300,
        lines=[_line(flour, 1_000_000)],
    )
    second = save_version(
        session,
        recipe.id,
        plates_per_batch=20,
        selling_price_cents=350,
        lines=[_line(flour, 1_100_000), _line(butter, 200_000)],
    )

    versions = _versions(session, recipe.id)
    assert [version.version for version in versions] == [1, 2], "version strictly increases per recipe"
    assert versions[0].id == first.id
    assert versions[1].id == second.id
    assert recipe.current_version_id == second.id


def test_versions_start_at_one_for_each_recipe(session):
    flour = _ingredient(session, "Flour")
    milk = _ingredient(session, "Milk", unit="L")
    session.add_all([
        IngredientPrice(ingredient_id=flour.id, unit_cost_cents=60),
        IngredientPrice(ingredient_id=milk.id, unit_cost_cents=90),
    ])
    session.commit()

    crepe = _recipe(session, "Crêpe Classique")
    waffle = _recipe(session, "Waffle")

    crepe_version = save_version(
        session,
        crepe.id,
        plates_per_batch=20,
        selling_price_cents=300,
        lines=[_line(flour, 1_000_000)],
    )
    waffle_version = save_version(
        session,
        waffle.id,
        plates_per_batch=1,
        selling_price_cents=700,
        lines=[_line(milk, 250)],
    )

    assert crepe_version.version == 1
    assert waffle_version.version == 1
    assert _versions(session, crepe.id) == [crepe_version]
    assert _versions(session, waffle.id) == [waffle_version]


# --- input validation: empty, duplicate, bad batch/quantity -------------------


def test_a_version_without_lines_is_invalid(session):
    recipe = _recipe(session, "Empty dish")

    with pytest.raises(DomainError) as exc:
        save_version(
            session,
            recipe.id,
            plates_per_batch=10,
            selling_price_cents=400,
            lines=[],
        )

    assert exc.value.code == VALIDATION_ERROR
    _has_no_version_state(session, recipe)


def test_duplicate_ingredient_lines_are_rejected_at_input(session):
    flour = _ingredient(session, "Flour")
    session.add(IngredientPrice(ingredient_id=flour.id, unit_cost_cents=60))
    session.commit()

    recipe = _recipe(session, "Duplicate dish")

    with pytest.raises(DomainError) as exc:
        save_version(
            session,
            recipe.id,
            plates_per_batch=12,
            selling_price_cents=500,
            lines=[_line(flour, 1_000_000), _line(flour, 500_000)],
        )

    assert exc.value.code == VALIDATION_ERROR
    _has_no_version_state(session, recipe)


@pytest.mark.parametrize("plates_per_batch", [0, -1])
def test_plates_per_batch_must_be_at_least_one(session, plates_per_batch):
    flour = _ingredient(session, "Flour")
    session.add(IngredientPrice(ingredient_id=flour.id, unit_cost_cents=60))
    session.commit()

    recipe = _recipe(session, "Bad batch size")

    with pytest.raises(DomainError) as exc:
        save_version(
            session,
            recipe.id,
            plates_per_batch=plates_per_batch,
            selling_price_cents=300,
            lines=[_line(flour, 1_000_000)],
        )

    assert exc.value.code == VALIDATION_ERROR
    _has_no_version_state(session, recipe)


@pytest.mark.parametrize("quantity_per_batch", [0, -1])
def test_quantity_per_batch_must_be_positive(session, quantity_per_batch):
    flour = _ingredient(session, "Flour")
    session.add(IngredientPrice(ingredient_id=flour.id, unit_cost_cents=60))
    session.commit()

    recipe = _recipe(session, "Bad line quantity")

    with pytest.raises(DomainError) as exc:
        save_version(
            session,
            recipe.id,
            plates_per_batch=10,
            selling_price_cents=300,
            lines=[_line(flour, quantity_per_batch)],
        )

    assert exc.value.code == VALIDATION_ERROR
    _has_no_version_state(session, recipe)


# --- FR-014 / INV-7: no line may use an unpriced ingredient -------------------


def test_a_line_with_no_price_row_raises_missing_price_naming_that_ingredient(session):
    vanilla = _ingredient(session, "Vanilla pod", unit="pieces")
    recipe = _recipe(session, "Unpriced dish")

    with pytest.raises(DomainError) as exc:
        save_version(
            session,
            recipe.id,
            plates_per_batch=4,
            selling_price_cents=200,
            lines=[_line(vanilla, 1)],
        )

    error = exc.value
    assert error.code == MISSING_PRICE
    assert "Vanilla pod" in error.message or "Vanilla pod" in str(error.details)
    _has_no_version_state(session, recipe)


def test_missing_price_is_rejected_even_when_other_lines_are_priced(session):
    flour = _ingredient(session, "Flour")
    vanilla = _ingredient(session, "Vanilla pod", unit="pieces")
    session.add(IngredientPrice(ingredient_id=flour.id, unit_cost_cents=60))
    session.commit()

    recipe = _recipe(session, "Partly priced dish")

    with pytest.raises(DomainError) as exc:
        save_version(
            session,
            recipe.id,
            plates_per_batch=20,
            selling_price_cents=300,
            lines=[_line(flour, 1_000_000), _line(vanilla, 2)],
        )

    error = exc.value
    assert error.code == MISSING_PRICE
    assert "Vanilla pod" in error.message or "Vanilla pod" in str(error.details)
    _has_no_version_state(session, recipe)
