"""Unit tests for the kitchen ticket's modifier display (change 5.3;
order-modifiers spec: "Kitchen tickets show modifiers" — "a kitchen ticket
shall display, for each line, the dish and the modifier options selected on
that line", and "when an order with a modified line is fired to the
kitchen, the ticket shows the dish name and its selected modifiers").

The ticket the kitchen works from is the order's: `get_order` loads the row
and `order_ticket_lines` renders what the ticket page prints. These drive
them against the spec's scenario — a fired modified order — and the ticket's
own rule: a ticket is a work order, not a bill, so no money figure appears
on it.

Interface these tests pin:

    get_order(session, order_id) -> Order        # 404 DomainError when unknown
    order_ticket_lines(order) -> list[dict]
        # each line: {"recipe_name": str, "plates": str, "modifiers": [str, ...]}
"""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import build_engine, session_factory
from app.errors import NOT_FOUND, DomainError
from app.models import create_schema
from app.models.ingredient import Ingredient, IngredientPrice, IngredientStock
from app.models.modifier import ModifierGroup, ModifierOption
from app.models.order import Order, OrderStatus
from app.models.recipe import Recipe, RecipeModifierGroup, RecipeVersion
from app.models.user import User, hash_password
from app.services.orders import (
    get_order,
    intake_order,
    order_ticket_lines,
    remove_order_line,
    transition_order,
)
from app.services.recipes import save_version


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


def _dish(session: Session, name: str, selling_price_cents: int, modifiers=None) -> Recipe:
    """A recipe with one version, priced at `selling_price_cents` per plate,
    offering the given modifier groups (5.1)."""
    item = Ingredient(name=f"{name} flour", unit_of_measure="kg", min_stock_quantity=0)
    item.stock = IngredientStock(quantity=10_000_000)
    session.add(item)
    session.flush()
    session.add(IngredientPrice(ingredient_id=item.id, unit_cost_cents=60))
    recipe = Recipe(name=name)
    session.add(recipe)
    session.flush()
    version = save_version(
        session,
        recipe.id,
        plates_per_batch=10,
        selling_price_cents=selling_price_cents,
        lines=[{"ingredient_id": item.id, "quantity_per_batch": 100_000}],
    )
    if modifiers:
        _anchor_groups(session, version, modifiers)
    session.commit()
    return recipe


def _anchor_groups(session: Session, version: RecipeVersion, groups) -> None:
    """Write the modifier group payloads as catalog rows the dish references —
    the fixture these tests build on now that the recipe save carries group
    references, not inline definitions (shared-topping-catalog 3.1): a global
    group with its options, referenced by the dish through the recipe-level join
    (D2), the shape the catalog endpoints create and the picker and the intake
    validation read from."""
    for group_payload in groups:
        group = ModifierGroup(name=group_payload["name"])
        session.add(group)
        session.flush()
        for option_payload in group_payload["options"]:
            session.add(
                ModifierOption(
                    modifier_group_id=group.id,
                    name=option_payload["name"],
                    price_delta_cents=option_payload["price_delta_cents"],
                    is_substitution=option_payload.get("is_substitution", False),
                )
            )
        session.add(RecipeModifierGroup(recipe_id=version.recipe_id, modifier_group_id=group.id))
    session.flush()


def _extras(*options: dict) -> list[dict]:
    """One modifier group named "Extras" carrying the given option payloads."""
    return [{"name": "Extras", "options": list(options)}]


def _option(name: str, price_delta_cents: int, *, is_substitution: bool = False) -> dict:
    """An option payload; `is_substitution` is sent only when set, so the
    default path (absent key) stays exercised."""
    payload = {"name": name, "price_delta_cents": price_delta_cents}
    if is_substitution:
        payload["is_substitution"] = True
    return payload


def _options_of(session: Session, recipe: Recipe) -> dict[str, ModifierOption]:
    """The recipe's offered options, by name — the visible options of its
    referenced groups, read through the join the dish's offerings live in
    (shared-topping-catalog D2/D3)."""
    rows = session.execute(
        select(ModifierOption)
        .join(ModifierGroup, ModifierOption.modifier_group_id == ModifierGroup.id)
        .join(RecipeModifierGroup, RecipeModifierGroup.modifier_group_id == ModifierGroup.id)
        .where(RecipeModifierGroup.recipe_id == recipe.id)
        .where(ModifierGroup.hidden.is_(False), ModifierOption.hidden.is_(False))
    ).scalars()
    return {option.name: option for option in rows}


def _fire(session: Session, order: Order, user_id: int) -> Order:
    """Move an order received → accepted → fired — the state the spec's
    scenario fires the ticket from — and reload it as the ticket page does."""
    transition_order(session, order.id, OrderStatus.ACCEPTED, user_id=user_id)
    transition_order(session, order.id, OrderStatus.FIRED, user_id=user_id)
    return get_order(session, order.id)


def test_the_ticket_shows_the_dish_and_its_selected_modifiers(session, clerk):
    """The spec's scenario: a fired modified order's ticket shows the dish
    name and the options selected on its line, in the order they were
    recorded — and nothing else: a ticket is a work order, not a bill, so no
    money figure appears on it."""
    dish = _dish(session, "Crêpe", 300, _extras(_option("Extra cheese", 50), _option("No onions", 0)))
    options = _options_of(session, dish)
    order = intake_order(
        session,
        "whatsapp",
        [{"recipe_id": dish.id, "plates": 2, "modifiers": [options["Extra cheese"].id, options["No onions"].id]}],
        user_id=clerk.id,
    )
    fired = _fire(session, order, clerk.id)

    lines = order_ticket_lines(fired)
    assert lines == [
        {"recipe_name": "Crêpe", "plates": "2", "modifiers": ["Extra cheese", "No onions"]}
    ], "the ticket carries the dish, its plates, and its selections — and no money figure"


def test_an_unmodified_line_tickets_its_dish_alone(session, clerk):
    dish = _dish(session, "Crêpe", 300, _extras(_option("Extra cheese", 50)))
    options = _options_of(session, dish)
    order = intake_order(
        session,
        "whatsapp",
        [
            {"recipe_id": dish.id, "plates": 1, "modifiers": [options["Extra cheese"].id]},
            {"recipe_id": dish.id, "plates": 2},
        ],
        user_id=clerk.id,
    )
    lines = order_ticket_lines(_fire(session, order, clerk.id))
    assert lines[0]["modifiers"] == ["Extra cheese"]
    assert lines[1]["modifiers"] == [], "a line with no selection prints its dish alone"


def test_the_same_dish_twice_tickets_each_line_with_its_own_selections(session, clerk):
    dish = _dish(session, "Crêpe", 300, _extras(_option("Extra cheese", 50), _option("No onions", 0)))
    options = _options_of(session, dish)
    order = intake_order(
        session,
        "whatsapp",
        [
            {"recipe_id": dish.id, "plates": 1, "modifiers": [options["Extra cheese"].id]},
            {"recipe_id": dish.id, "plates": 1, "modifiers": [options["No onions"].id]},
        ],
        user_id=clerk.id,
    )
    lines = order_ticket_lines(_fire(session, order, clerk.id))
    assert [line["modifiers"] for line in lines] == [["Extra cheese"], ["No onions"]], (
        "each line keeps its own selections: the kitchen makes two different crêpes"
    )


def test_a_substitution_tickets_as_its_option_name(session, clerk):
    """A substitution is recorded like any other selection and prints like
    one too (the spec's wording: "the modifier options selected on that
    line"); the ticket carries no substitution flag to interpret."""
    dish = _dish(
        session,
        "Latte",
        350,
        _extras(_option("Almond milk", 0, is_substitution=True), _option("Oat milk", 0, is_substitution=True)),
    )
    options = _options_of(session, dish)
    order = intake_order(
        session,
        "whatsapp",
        [{"recipe_id": dish.id, "plates": 1, "modifiers": [options["Almond milk"].id]}],
        user_id=clerk.id,
    )
    lines = order_ticket_lines(_fire(session, order, clerk.id))
    assert lines[0]["modifiers"] == ["Almond milk"]


def test_an_order_whose_lines_were_all_removed_tickets_no_dishes(session, clerk):
    """Deleting the last line leaves an empty open order (3.2), and the
    ticket of an order with no lines carries no dishes."""
    dish = _dish(session, "Crêpe", 300)
    order = intake_order(session, "counter", [{"recipe_id": dish.id, "plates": 1}], user_id=clerk.id)
    remove_order_line(session, order.id, order.lines[0].id)
    assert order_ticket_lines(get_order(session, order.id)) == []


def test_an_unknown_order_is_a_not_found_refusal(session):
    with pytest.raises(DomainError) as exc:
        get_order(session, 4242)
    assert exc.value.code == NOT_FOUND
    assert "4242" in str(exc.value)