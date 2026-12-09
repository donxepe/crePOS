"""Unit tests for the toppings read (shared-topping-catalog 1.2 ->
`src/app/services/recipes.py::recipe_toppings`).

The rewire (design D3): the picker's topping data follows the catalog the dish
references, not the version it snapshots. `recipe_toppings` reads each dish's
referenced groups through `recipe_modifier_group` (D2) — not the version's
snapshot rows, which the save path no longer writes (3.1) and the read no longer
touches — and returns their non-hidden options with deltas (D4): a hidden group
drops out whole, a hidden option drops out of its group, and a dish that
references no group offers nothing.

The output shape is unchanged (intake-topping-picker D1): keyed by recipe id,
each dish's groups with one entry per option — id, name, signed money-string
delta — so the intake screen renders exactly what it rendered before, fed by
references instead of versions.

Interface these tests pin:

    recipe_toppings(session) -> dict[int, list[dict[str, object]]]
"""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import build_engine, session_factory
from app.models import create_schema
from app.models.ingredient import Ingredient, IngredientPrice, IngredientStock
from app.models.modifier import ModifierGroup, ModifierOption
from app.models.recipe import Recipe, RecipeModifierGroup
from app.services.recipes import recipe_toppings, save_version


@pytest.fixture()
def session(tmp_path) -> Session:
    """A session over a throwaway kitchen database with the full schema."""
    engine = build_engine(tmp_path / "kitchen.db")
    create_schema(engine)
    with session_factory(engine)() as session:
        yield session


def _dish(session: Session, name: str) -> Recipe:
    dish = Recipe(name=name)
    session.add(dish)
    session.commit()
    return dish


def _group(session: Session, name: str, options: list[tuple[str, int, bool]], *, hidden: bool = False) -> ModifierGroup:
    """A global catalog group (D1): `options` are (name, delta cents, hidden)
    triples, and `hidden` soft-hides the group itself (D4)."""
    group = ModifierGroup(name=name, hidden=hidden)
    group.options = [ModifierOption(name=n, price_delta_cents=d, hidden=h) for n, d, h in options]
    session.add(group)
    session.commit()
    return group


def _reference(session: Session, dish: Recipe, group: ModifierGroup) -> None:
    session.add(RecipeModifierGroup(recipe_id=dish.id, modifier_group_id=group.id))
    session.commit()


def test_a_dish_referencing_a_group_returns_its_options(session):
    """The referenced group's options ride the read: one entry per option —
    id, name, signed delta — under the group's name, and the signed rendering
    covers all three cases: a paid delta, "+0.00" for zero, and the minus a
    negative keeps."""
    crepe = _dish(session, "Crêpe Classique")
    group = _group(session, "Toppings", [("Banana", 1000, False), ("No onions", 0, False), ("Less syrup", -50, False)])
    _reference(session, crepe, group)

    toppings = recipe_toppings(session)

    assert toppings == {
        crepe.id: [
            {
                "name": "Toppings",
                "options": [
                    {"id": group.options[0].id, "name": "Banana", "price_delta": "+10.00"},
                    {"id": group.options[1].id, "name": "No onions", "price_delta": "+0.00"},
                    {"id": group.options[2].id, "name": "Less syrup", "price_delta": "-0.50"},
                ],
            }
        ]
    }


def test_a_hidden_group_is_excluded(session):
    """The soft-hide (D4) at the group level: a hidden group drops out whole —
    the dish still offers the group it also references, and only that one."""
    crepe = _dish(session, "Crêpe Classique")
    hidden = _group(session, "Secret menu", [("Truffle", 500, False)], hidden=True)
    shown = _group(session, "Toppings", [("Banana", 1000, False)])
    _reference(session, crepe, hidden)
    _reference(session, crepe, shown)

    toppings = recipe_toppings(session)

    assert list(toppings) == [crepe.id]
    assert [entry["name"] for entry in toppings[crepe.id]] == ["Toppings"]


def test_a_hidden_option_is_excluded_from_its_group(session):
    """The soft-hide (D4) at the option level: a hidden option drops out of new
    orders while the visible ones keep offering — and a referenced group whose
    options are all hidden offers none, so no block renders for it."""
    crepe = _dish(session, "Crêpe Classique")
    group = _group(
        session,
        "Toppings",
        [("Banana", 1000, False), ("Off-menu", 250, True), ("Whipped cream", 750, False)],
    )
    all_hidden = _group(session, "Everything hidden", [("Truffle", 500, True), ("Caviar", 5000, True)])
    _reference(session, crepe, group)
    _reference(session, crepe, all_hidden)

    toppings = recipe_toppings(session)

    assert [entry["name"] for entry in toppings[crepe.id]] == ["Toppings"]
    assert [option["name"] for option in toppings[crepe.id][0]["options"]] == ["Banana", "Whipped cream"]


def test_a_dish_with_no_references_offers_nothing(session):
    """The spec scenario: a dish referencing no modifier groups offers no
    customizations — it appears under no key at all."""
    with_group = _dish(session, "Crêpe Classique")
    without = _dish(session, "Crêpe Sur Mesure")
    group = _group(session, "Toppings", [("Banana", 1000, False)])
    _reference(session, with_group, group)

    toppings = recipe_toppings(session)

    assert list(toppings) == [with_group.id]
    assert without.id not in toppings


def test_a_version_snapshot_alone_no_longer_feeds_the_picker(session):
    """The rewire's departure from the version-anchored read: a version can still
    carry snapshot rows — written straight to the database now that the save no
    longer snapshots inline modifiers (3.1) — and with no join reference the dish
    offers nothing."""
    flour = Ingredient(name="Flour", unit_of_measure="kg", min_stock_quantity=0)
    flour.stock = IngredientStock(quantity=0)
    session.add(flour)
    session.commit()  # the price row below names the ingredient's id
    session.add(IngredientPrice(ingredient_id=flour.id, unit_cost_cents=60))
    session.commit()
    dish = _dish(session, "Crêpe Classique")
    version = save_version(
        session,
        dish.id,
        plates_per_batch=20,
        selling_price_cents=400,
        lines=[{"ingredient_id": flour.id, "quantity_per_batch": 1_000_000}],
    )
    session.refresh(dish)
    assert dish.current_version is not None
    # A version-anchored snapshot exists on the version — the old read would have
    # offered it; the save itself wrote no modifier rows (3.1).
    group = ModifierGroup(recipe_version_id=version.id, name="Toppings")
    session.add(group)
    session.flush()
    session.add(ModifierOption(modifier_group_id=group.id, name="Banana", price_delta_cents=1000))
    session.commit()
    snapshot = session.scalar(select(ModifierGroup).where(ModifierGroup.recipe_version_id == dish.current_version.id))
    assert snapshot is not None and snapshot.name == "Toppings"

    assert recipe_toppings(session) == {}


def test_two_dishes_referencing_the_same_group_each_offer_it(session):
    """The catalog is defined once and referenced many (D1): one global group
    serves every dish that references it, each under its own key."""
    crepe = _dish(session, "Crêpe Classique")
    waffle = _dish(session, "Gaufre")
    group = _group(session, "Toppings", [("Banana", 1000, False)])
    _reference(session, crepe, group)
    _reference(session, waffle, group)

    toppings = recipe_toppings(session)

    assert list(toppings) == [crepe.id, waffle.id]  # dish-name order
    for dish in (crepe, waffle):
        options = toppings[dish.id][0]["options"]
        assert [(option["name"], option["price_delta"]) for option in options] == [("Banana", "+10.00")]