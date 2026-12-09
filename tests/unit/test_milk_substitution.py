"""Unit tests for the milk substitution group (shared-topping-catalog 4.1 ->
the order-modifiers delta requirement "Optional substitutions present an
explicit default", design D6).

A substitution group is an optional catalog group whose default is an explicit
zero-delta option — "Milk" with Dairy at +0 — and whose paid alternatives are
marked `is_substitution` (Almond milk at +25). The tests drive the services
behind the picker and the intake against the requirement's two scenarios:

* the picker's read (`recipe_toppings`, what the intake screen renders from)
  presents the default as an explicit option — Dairy rides the read as "+0.00"
  alongside the paid alternatives, so a dish offers every milk from one group
  and never needs a dish per milk;
* selecting a paid alternative at intake adds its delta to the line's charge
  and records the substitution on the line: the selection row carries the
  option and its delta snapshotted at intake (INV-5), the option is the one
  marked `is_substitution`, and the rendered line says so.

The explicit default is selectable like any other option: choosing Dairy
records the selection and leaves the charge unchanged — the default costs
nothing and is not marked a substitution.

Interface these tests pin:

    recipe_toppings(session) -> dict[int, list[dict[str, object]]]
    intake_order(session, channel, lines, *, user_id) -> Order
    charged_total_cents(session, order) -> int
    order_row(session, order) -> dict
"""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import build_engine, session_factory
from app.models import create_schema
from app.models.ingredient import Ingredient, IngredientPrice, IngredientStock
from app.models.modifier import ModifierGroup, ModifierOption
from app.models.order import Order, OrderLine, OrderLineModifier
from app.models.recipe import Recipe, RecipeModifierGroup
from app.models.user import User, hash_password
from app.services.orders import charged_total_cents, intake_order, order_row
from app.services.recipes import recipe_toppings, save_version

# The dish's plate price the tests price against (whole cents, a whole number).
PLATE_PRICE = 350


@pytest.fixture()
def session(tmp_path) -> Session:
    """A session over a throwaway kitchen database with the full schema."""
    engine = build_engine(tmp_path / "kitchen.db")
    create_schema(engine)
    with session_factory(engine)() as session:
        yield session


@pytest.fixture()
def clerk(session) -> User:
    """The staff account every intake is attributed to (FR-003)."""
    user = User(login_name="clerk", display_name="Clerk", password_hash=hash_password("kitchen-demo-password"))
    session.add(user)
    session.commit()
    return user


@pytest.fixture()
def milk_dish(session) -> tuple[Recipe, ModifierOption, ModifierOption]:
    """A priced dish referencing the "Milk" substitution group (D6): Dairy as
    the explicit zero-delta default and Almond milk as a paid alternative
    marked `is_substitution` — the group shape the manager catalog creates and
    the dish references through the recipe-level join (D2). Returns the dish
    and its two options, dairy first."""
    item = Ingredient(name="Latte base", unit_of_measure="kg", min_stock_quantity=0)
    item.stock = IngredientStock(quantity=10_000_000)
    session.add(item)
    session.flush()
    session.add(IngredientPrice(ingredient_id=item.id, unit_cost_cents=60))
    recipe = Recipe(name="Latte")
    session.add(recipe)
    session.flush()
    save_version(
        session,
        recipe.id,
        plates_per_batch=10,
        selling_price_cents=PLATE_PRICE,
        lines=[{"ingredient_id": item.id, "quantity_per_batch": 100_000}],
    )
    group = ModifierGroup(name="Milk")
    session.add(group)
    session.flush()
    dairy = ModifierOption(modifier_group_id=group.id, name="Dairy", price_delta_cents=0)
    almond = ModifierOption(
        modifier_group_id=group.id, name="Almond milk", price_delta_cents=25, is_substitution=True
    )
    session.add_all([dairy, almond])
    session.add(RecipeModifierGroup(recipe_id=recipe.id, modifier_group_id=group.id))
    session.commit()
    return recipe, dairy, almond


def _lines_of(session: Session, order: Order) -> list[OrderLine]:
    """The order's lines, read fresh — never a stale relationship cache."""
    return list(session.scalars(select(OrderLine).where(OrderLine.order_id == order.id).order_by(OrderLine.id)))


def _selections_of(session: Session, line: OrderLine) -> list[OrderLineModifier]:
    """A line's modifier selections, read fresh — never a stale cache."""
    return list(
        session.scalars(
            select(OrderLineModifier).where(OrderLineModifier.order_line_id == line.id).order_by(OrderLineModifier.id)
        )
    )


# Scenario 1 — "Default milk is an explicit option": the picker's read shows
# dairy as an explicit +0 option alongside the paid alternative.
def test_dairy_appears_as_an_explicit_zero_option_beside_the_paid_alternative(session, milk_dish):
    recipe, dairy, almond = milk_dish

    toppings = recipe_toppings(session)

    assert toppings == {
        recipe.id: [
            {
                "name": "Milk",
                "options": [
                    {"id": dairy.id, "name": "Dairy", "price_delta": "+0.00"},
                    {"id": almond.id, "name": "Almond milk", "price_delta": "+0.25"},
                ],
            }
        ]
    }


# Scenario 2 — "Substituted milk adds a charge at intake": selecting the paid
# alternative adds its delta and the line records the substitution.
def test_selecting_almond_milk_adds_its_delta_and_records_the_substitution(session, clerk, milk_dish):
    recipe, _dairy, almond = milk_dish

    order = intake_order(
        session,
        "counter",
        [{"recipe_id": recipe.id, "plates": 1, "modifiers": [almond.id]}],
        user_id=clerk.id,
    )
    session.commit()

    line = _lines_of(session, order)[0]
    assert line.unit_price_cents == PLATE_PRICE, "the unit price stays the pure version-price snapshot"
    assert line.line_total_cents == PLATE_PRICE + 25, "the +25 selection joins the charge"
    assert charged_total_cents(session, order) == PLATE_PRICE + 25

    selections = _selections_of(session, line)
    assert len(selections) == 1
    selection = selections[0]
    assert selection.modifier_option_id == almond.id
    assert selection.price_delta_cents == 25, "the delta is snapshotted at intake (INV-5)"
    assert selection.modifier_option.is_substitution is True, "the recorded option is the substitution"

    # The rendered line carries the selection, its snapshotted delta, and the flag.
    row = order_row(session, order)
    assert row["lines"][0]["modifiers"] == [
        {
            "modifier_option_id": almond.id,
            "name": "Almond milk",
            "group": "Milk",
            "price_delta": "0.25",
            "is_substitution": True,
        }
    ]


# The explicit default is a real option: choosing dairy records the selection
# and changes no charge — the default costs nothing and is not a substitution.
def test_selecting_the_dairy_default_keeps_the_charge_unchanged(session, clerk, milk_dish):
    recipe, dairy, _almond = milk_dish

    order = intake_order(
        session,
        "counter",
        [{"recipe_id": recipe.id, "plates": 2, "modifiers": [dairy.id]}],
        user_id=clerk.id,
    )
    session.commit()

    line = _lines_of(session, order)[0]
    assert line.line_total_cents == PLATE_PRICE * 2, "the zero-delta default changes no charge, per plate"
    assert charged_total_cents(session, order) == PLATE_PRICE * 2

    selections = _selections_of(session, line)
    assert len(selections) == 1
    selection = selections[0]
    assert selection.modifier_option_id == dairy.id
    assert selection.price_delta_cents == 0
    assert selection.modifier_option.is_substitution is False, "the default is not marked a substitution"

    row = order_row(session, order)
    assert row["lines"][0]["modifiers"] == [
        {
            "modifier_option_id": dairy.id,
            "name": "Dairy",
            "group": "Milk",
            "price_delta": "0.00",
            "is_substitution": False,
        }
    ]