"""Unit tests for logging production (T031; tests first — Principle II).

These drive `src/app/services/production.py::log_production` (T035) and the
`ProductionEntry`/`ProductionLine` rows it writes (T034) against the rules
data-model.md states for them:

* INV-6 / research R3 — `quantity_used = ceil(quantity_per_batch × plates ÷
  plates_per_batch)` in the ingredient's minor units. One plate of a 3-plate
  batch that takes 100 g of flour deducts 33 334 mg, "not 33333 — the third of
  a gram is never silently dropped" (spec edge case "Precision", Scenario H);
* research R3 — `line_cost_cents = round_half_up(unit_cost_cents × quantity_used ÷
  UNIT_SCALE)`, and `total_cost_cents` sums the already-rounded line values, never
  the unrounded products;
* **V-1** — "a ProductionEntry may be created only if, for every line,
  `IngredientStock.quantity >= quantity_used`. Any shortfall blocks the whole
  entry with per-ingredient shortfalls reported (user story 3, edge case
  "insufficient stock"). Enforced inside the transaction before commit";
* INV-1 / INV-5 — the entry's lines are the movements that leave stock, each with
  the price in force at log time.

Interface these tests pin (RED until T034/T035 exist):

    log_production(session, recipe_id, plates, *, user_id, order_line_id=None) -> ProductionEntry

The entry carries `id`, `recipe_version_id` (the recipe's current version, pinned),
`plates`, `total_cost_cents`; its lines carry `ingredient_id`, `quantity_used`,
`unit_cost_cents`, `line_cost_cents`. A refusal raises `DomainError` whose `details`
are the contract's objects — `{ingredient_id, name, available, required}`
(contracts/http-api.md §Error format) — and writes nothing at all (conformance #3).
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
from app.models.modifier import ModifierGroup, ModifierOption, ModifierOptionIngredient
from app.models.movement import MovementType, StockMovement
from app.models.order import OrderLine
from app.models.production import ProductionEntry, ProductionLine
from app.models.recipe import Recipe, RecipeModifierGroup, RecipeVersion
from app.models.user import User, hash_password
from app.services.orders import intake_order
from app.services.production import log_production
from app.services.recipes import requirements, save_version
from app.units import UNIT_SCALE, ceil_quantity, format_quantity, round_half_up

KG = 1_000_000  # one kg in minor units (milligrams), research R3
L = 1_000  # one litre in minor units (millilitres)


@pytest.fixture()
def session(tmp_path) -> Session:
    """A session over a throwaway kitchen database with the full schema."""
    engine = build_engine(tmp_path / "kitchen.db")
    create_schema(engine)
    with session_factory(engine)() as session:
        yield session


@pytest.fixture()
def chef(session) -> User:
    """The staff account the entry and its movements are attributed to (FR-003)."""
    user = User(login_name="chef", display_name="Chef", password_hash=hash_password("kitchen-demo-password"))
    session.add(user)
    session.commit()
    return user


def _item(session: Session, name: str, unit: str = "kg", balance: int = 0, unit_cost_cents: int = 100) -> Ingredient:
    """An ingredient with its balance row and the price row FR-014 requires."""
    item = Ingredient(name=name, unit_of_measure=unit, min_stock_quantity=0)
    item.stock = IngredientStock(quantity=balance)
    session.add(item)
    session.flush()
    session.add(IngredientPrice(ingredient_id=item.id, unit_cost_cents=unit_cost_cents))
    session.commit()
    return item


def _line(ingredient: Ingredient, quantity_per_batch: int) -> dict[str, int]:
    return {"ingredient_id": ingredient.id, "quantity_per_batch": quantity_per_batch}


def _dish(session: Session, name: str, plates_per_batch: int, lines: list[dict[str, int]]) -> Recipe:
    """A recipe whose current version is `lines`, saved through the only save path (T028)."""
    recipe = Recipe(name=name)
    session.add(recipe)
    session.commit()
    save_version(session, recipe.id, plates_per_batch=plates_per_batch, selling_price_cents=300, lines=lines)
    session.refresh(recipe)
    return recipe


def crepe(session: Session, *, flour: int, milk: int, butter: int, sugar: int) -> tuple[Recipe, dict[str, Ingredient]]:
    """The Scenario B dish: a 20-plate batch of 1.000 kg flour, 0.400 L milk,
    0.200 kg butter and 0.100 kg sugar at 60 / 90 / 500 / 80 cents per unit.

    Returns the recipe and its ingredients by name, so assertions can key on the
    ingredient id instead of the order rows happen to come back in.
    """
    items = {
        "Flour": _item(session, "Flour", "kg", flour, 60),
        "Milk": _item(session, "Milk", "L", milk, 90),
        "Butter": _item(session, "Butter", "kg", butter, 500),
        "Sugar": _item(session, "Sugar", "kg", sugar, 80),
    }
    recipe = _dish(
        session,
        "Crêpe Classique",
        plates_per_batch=20,
        lines=[
            _line(items["Flour"], 1_000_000),
            _line(items["Milk"], 400),
            _line(items["Butter"], 200_000),
            _line(items["Sugar"], 100_000),
        ],
    )
    return recipe, items


def _entry_lines(session: Session, entry_id: int) -> list[ProductionLine]:
    """The entry's lines. `ProductionLine`'s primary key is the (entry, ingredient)
    pair (data-model.md), so there is no `id` to order by — the ingredient id is the
    stable ordering, and every assertion keys on it rather than on row order."""
    return list(
        session.scalars(
            select(ProductionLine).where(ProductionLine.production_entry_id == entry_id).order_by(
                ProductionLine.ingredient_id
            )
        )
    )


def _all_entries(session: Session) -> list[ProductionEntry]:
    return list(session.scalars(select(ProductionEntry)).all())


def _balance(session: Session, ingredient_id: int) -> int:
    return session.scalar(select(IngredientStock.quantity).where(IngredientStock.ingredient_id == ingredient_id))


def _balances(session: Session) -> dict[int, int]:
    return dict(session.execute(select(IngredientStock.ingredient_id, IngredientStock.quantity)).all())


def _units(session: Session) -> dict[int, str]:
    return dict(session.execute(select(Ingredient.id, Ingredient.unit_of_measure)).all())


def _movement_rows(session: Session, ingredient_id: int) -> list[StockMovement]:
    return list(
        session.scalars(
            select(StockMovement).where(StockMovement.ingredient_id == ingredient_id).order_by(StockMovement.id)
        )
    )


def _shortfall(session: Session, recipe_id: int, plates: int, user_id: int) -> DomainError:
    """Run a production entry expected to be refused by V-1 and return the error."""
    with pytest.raises(DomainError) as refused:
        log_production(session, recipe_id, plates, user_id=user_id)
    return refused.value


# --- INV-6: the deduction rounds UP to the minor unit --------------------------


def test_one_plate_of_a_three_plate_batch_rounds_the_third_of_a_gram_up(session, chef):
    flour = _item(session, "Flour", "kg", balance=10 * KG, unit_cost_cents=60)
    recipe = _dish(session, "Crêpe", plates_per_batch=3, lines=[_line(flour, 100_000)])

    entry = log_production(session, recipe.id, 1, user_id=chef.id)
    line = _entry_lines(session, entry.id)[0]

    # 100_000 mg / 3 = 33 333.33…: the residue is taken, never dropped (INV-6).
    assert line.quantity_used == 33_334
    assert line.quantity_used != 33_333, "truncating would silently lose a third of a gram"
    assert entry.plates == 1


@pytest.mark.parametrize(
    ("plates", "expected"),
    [(1, 33_334), (2, 66_667), (3, 100_000), (4, 133_334), (5, 166_667), (7, 233_334)],
)
def test_partial_batches_round_up_for_every_plate_count(session, chef, plates, expected):
    flour = _item(session, "Flour", "kg", balance=10 * KG, unit_cost_cents=60)
    recipe = _dish(session, "Crêpe", plates_per_batch=3, lines=[_line(flour, 100_000)])

    entry = log_production(session, recipe.id, plates, user_id=chef.id)

    assert _entry_lines(session, entry.id)[0].quantity_used == expected


def test_whole_batches_deduct_exactly_with_no_residue(session, chef):
    flour = _item(session, "Flour", "kg", balance=10 * KG, unit_cost_cents=60)
    recipe = _dish(session, "Crêpe", plates_per_batch=3, lines=[_line(flour, 100_000)])

    entry = log_production(session, recipe.id, 6, user_id=chef.id)

    assert _entry_lines(session, entry.id)[0].quantity_used == 200_000
    assert _balance(session, flour.id) == 10 * KG - 200_000


def test_pieces_round_up_to_whole_pieces(session, chef):
    # 7 eggs for a 3-plate batch: one plate cannot use 2.33 eggs — quantities are
    # whole minor units, and for `pieces` that unit is one piece (data-model.md).
    eggs = _item(session, "Egg", "pieces", balance=100, unit_cost_cents=50)
    recipe = _dish(session, "Waffle", plates_per_batch=3, lines=[_line(eggs, 7)])

    entry = log_production(session, recipe.id, 1, user_id=chef.id)

    assert _entry_lines(session, entry.id)[0].quantity_used == 3


def test_the_rounded_up_share_always_covers_the_exact_share(session, chef):
    # For every plate count the stored quantity is the smallest whole minor unit
    # >= quantity × plates ÷ batch: the deduction can never be short (INV-6).
    flour = _item(session, "Flour", "kg", balance=100 * KG, unit_cost_cents=60)
    recipe = _dish(session, "Crêpe", plates_per_batch=7, lines=[_line(flour, 500_000)])

    for plates in range(1, 12):
        entry = log_production(session, recipe.id, plates, user_id=chef.id)
        used = _entry_lines(session, entry.id)[0].quantity_used
        exact_numerator = 500_000 * plates
        assert used * 7 >= exact_numerator, f"{plates} plates deducted less than the exact share"
        assert used * 7 - exact_numerator < 7, f"{plates} plates deducted more than one minor unit extra"
        assert used == ceil_quantity(500_000, plates, 7)


# --- research R3: line cost half-up, total sums the rounded lines --------------


def test_line_cost_is_the_snapshot_price_times_the_rounded_up_quantity(session, chef):
    flour = _item(session, "Flour", "kg", balance=10 * KG, unit_cost_cents=60)
    recipe = _dish(session, "Crêpe", plates_per_batch=3, lines=[_line(flour, 100_000)])

    entry = log_production(session, recipe.id, 1, user_id=chef.id)
    line = _entry_lines(session, entry.id)[0]

    # 60 cents/kg x 33 334 mg / 1 000 000 = 2.00004 cents -> 2 cents (Scenario H).
    assert line.unit_cost_cents == 60
    assert line.line_cost_cents == round_half_up(60 * 33_334, UNIT_SCALE["kg"]) == 2
    assert entry.total_cost_cents == 2


def test_a_half_cent_line_rounds_half_up_not_down(session, chef):
    # 5 cents/L x 100 mL / 1000 is exactly 0.5 cent: halves round up (INV-6).
    milk = _item(session, "Milk", "L", balance=10 * L, unit_cost_cents=5)
    recipe = _dish(session, "Sauce", plates_per_batch=1, lines=[_line(milk, 100)])

    entry = log_production(session, recipe.id, 1, user_id=chef.id)

    assert _entry_lines(session, entry.id)[0].line_cost_cents == 1


def test_a_line_cost_is_rounded_not_truncated(session, chef):
    # 60 cents/kg x 99 999 mg = 5.99994 cents: truncating reports 5 (research R3).
    flour = _item(session, "Flour", "kg", balance=10 * KG, unit_cost_cents=60)
    recipe = _dish(session, "Sauce", plates_per_batch=1, lines=[_line(flour, 99_999)])

    entry = log_production(session, recipe.id, 1, user_id=chef.id)
    line = _entry_lines(session, entry.id)[0]

    assert line.quantity_used == 99_999
    assert line.line_cost_cents == 6


def test_total_cost_sums_the_already_rounded_line_costs(session, chef):
    # Two lines that each cost half a cent: adding the raw products first gives 1
    # cent; booking each line at 1 cent and summing gives 2 (INV-6, research R3).
    cream = _item(session, "Cream", "L", balance=10 * L, unit_cost_cents=5)
    water = _item(session, "Water", "L", balance=10 * L, unit_cost_cents=5)
    recipe = _dish(session, "Sauce", plates_per_batch=1, lines=[_line(cream, 100), _line(water, 100)])

    entry = log_production(session, recipe.id, 1, user_id=chef.id)
    lines = _entry_lines(session, entry.id)

    assert [line.line_cost_cents for line in lines] == [1, 1]
    assert entry.total_cost_cents == sum(line.line_cost_cents for line in lines) == 2
    assert round_half_up(5 * 100 + 5 * 100, UNIT_SCALE["L"]) == 1, "the unrounded sum is the wrong answer"


def test_thirty_plates_cost_306_cents_and_deduct_exactly(session, chef):
    # Scenario B: 30 plates = 1.5 batches of the 20-plate crepe.
    recipe, items = crepe(session, flour=10 * KG, milk=10 * L, butter=10 * KG, sugar=10 * KG)
    before = _balances(session)

    entry = log_production(session, recipe.id, 30, user_id=chef.id)
    lines = _entry_lines(session, entry.id)

    assert {line.ingredient_id: (line.quantity_used, line.line_cost_cents) for line in lines} == {
        items["Flour"].id: (1_500_000, 90),
        items["Milk"].id: (600, 54),
        items["Butter"].id: (300_000, 150),
        items["Sugar"].id: (150_000, 12),
    }
    assert entry.total_cost_cents == 306

    # The balance drops by exactly the quantity the entry books (INV-1, INV-4).
    expected = dict(before)
    for line in lines:
        expected[line.ingredient_id] = before[line.ingredient_id] - line.quantity_used
    assert _balances(session) == expected
    assert all(quantity >= 0 for quantity in expected.values())


# --- INV-1 / INV-5: the lines are the movements that left stock ----------------


def test_each_line_writes_one_production_usage_movement_of_the_same_quantity(session, chef):
    flour = _item(session, "Flour", "kg", balance=10 * KG, unit_cost_cents=60)
    recipe = _dish(session, "Crêpe", plates_per_batch=3, lines=[_line(flour, 100_000)])

    entry = log_production(session, recipe.id, 1, user_id=chef.id)
    movements = _movement_rows(session, flour.id)

    assert len(movements) == 1
    movement = movements[0]
    assert movement.type is MovementType.PRODUCTION_USAGE
    assert movement.quantity_signed == -33_334, "stock drops by the rounded-up share, nothing else"
    assert movement.unit_cost_cents == 60  # INV-5 snapshot at entry time
    assert movement.user_id == chef.id  # FR-003 attribution
    assert str(movement.source_ref) == str(entry.id)  # data-model.md: source_ref is the entry id


# --- V-1: insufficient stock blocks the whole entry ----------------------------


def test_a_short_line_blocks_the_entry_with_a_contract_shaped_shortfall(session, chef):
    # Scenario C: 200 plates of the crepe needs 10.000 kg flour; only 8.500 kg is in.
    recipe, items = crepe(session, flour=8_500_000, milk=3_400, butter=1_700_000, sugar=850_000)

    error = _shortfall(session, recipe.id, 200, chef.id)

    assert error.code == INSUFFICIENT_STOCK
    assert error.status_code == 409
    assert "insufficient" in error.message.lower()
    flour_detail = next(detail for detail in error.details if detail["name"] == "Flour")
    assert flour_detail["ingredient_id"] == items["Flour"].id
    assert flour_detail["available"] == "8.500"
    assert flour_detail["required"] == "10.000"


def test_every_short_ingredient_is_named_not_just_the_first(session, chef):
    recipe, _ = crepe(session, flour=8_500_000, milk=3_400, butter=1_700_000, sugar=850_000)

    error = _shortfall(session, recipe.id, 200, chef.id)

    assert {detail["name"] for detail in error.details} == {"Flour", "Milk", "Butter", "Sugar"}, (
        "the cook must see every missing item, not one"
    )
    assert all(detail["available"] and detail["required"] for detail in error.details)
    assert len(error.details) == 4


def test_a_line_with_enough_stock_is_not_reported_as_a_shortfall(session, chef):
    # Only butter is short: 20 plates of a 20-plate batch takes 0.200 kg, 0.100 is in.
    flour = _item(session, "Flour", "kg", balance=KG, unit_cost_cents=60)
    butter = _item(session, "Butter", "kg", balance=100_000, unit_cost_cents=500)
    recipe = _dish(session, "Crêpe", plates_per_batch=20, lines=[_line(flour, KG), _line(butter, 200_000)])

    error = _shortfall(session, recipe.id, 20, chef.id)

    assert [detail["name"] for detail in error.details] == ["Butter"]
    assert error.details[0]["available"] == "0.100"
    assert error.details[0]["required"] == "0.200"


def test_a_blocked_entry_leaves_no_entry_no_movement_and_no_balance_change(session, chef):
    recipe, _ = crepe(session, flour=8_500_000, milk=3_400, butter=1_700_000, sugar=850_000)
    before = _balances(session)

    _shortfall(session, recipe.id, 200, chef.id)

    assert _all_entries(session) == [], "no ProductionEntry may be written"
    assert session.scalar(select(StockMovement).limit(1)) is None, "V-1 is checked before any write"
    assert _balances(session) == before, "a refused entry changes nothing observable (conformance #3)"


def test_stock_exactly_equal_to_the_requirement_is_allowed(session, chef):
    # V-1 is `>=`: draining a balance to zero is legal, and never goes negative.
    eggs = _item(session, "Egg", "pieces", balance=3, unit_cost_cents=50)
    recipe = _dish(session, "Waffle", plates_per_batch=3, lines=[_line(eggs, 7)])

    entry = log_production(session, recipe.id, 1, user_id=chef.id)

    assert _entry_lines(session, entry.id)[0].quantity_used == 3
    assert _balance(session, eggs.id) == 0


def test_one_plate_more_than_the_stock_blocks_the_entry(session, chef):
    # 3 eggs covers one plate of a 3-plate batch (ceil(7/3) = 3); two plates need 5.
    eggs = _item(session, "Egg", "pieces", balance=4, unit_cost_cents=50)
    recipe = _dish(session, "Waffle", plates_per_batch=3, lines=[_line(eggs, 7)])
    before = _balances(session)

    error = _shortfall(session, recipe.id, 2, chef.id)

    assert error.details[0]["name"] == "Egg"
    assert error.details[0]["available"] == "4.000"
    assert error.details[0]["required"] == "5.000"
    assert _balances(session) == before
    assert _all_entries(session) == []


@pytest.mark.parametrize("plates", [0, -1])
def test_a_production_entry_needs_at_least_one_plate(session, chef, plates):
    flour = _item(session, "Flour", "kg", balance=KG, unit_cost_cents=60)
    recipe = _dish(session, "Crêpe", plates_per_batch=3, lines=[_line(flour, 100_000)])

    with pytest.raises(DomainError) as refused:
        log_production(session, recipe.id, plates, user_id=chef.id)

    assert refused.value.code == VALIDATION_ERROR
    assert _all_entries(session) == []
    assert _balances(session) == {flour.id: KG}


# --- conformance #4: the projection and the deduction are the same numbers ------


def test_the_logged_deduction_equals_the_requirements_projection(session, chef):
    recipe, _ = crepe(session, flour=10 * KG, milk=10 * L, butter=10 * KG, sugar=10 * KG)
    version = session.scalar(select(RecipeVersion).where(RecipeVersion.id == recipe.current_version_id))
    assert version is not None, "the recipe saved a version"

    projection = requirements(session, version, 7)
    entry = log_production(session, recipe.id, 7, user_id=chef.id)
    lines = _entry_lines(session, entry.id)
    units = _units(session)

    assert entry.recipe_version_id == version.id, "the entry pins the version in force at log time"
    assert {line.ingredient_id: line.quantity_used for line in lines} == {
        line.ingredient_id: ceil_quantity(line.quantity_per_batch, 7, version.plates_per_batch)
        for line in version.lines
    }
    for required, line in zip(projection["required"], lines, strict=True):
        assert required["ingredient_id"] == line.ingredient_id
        # The quantity the cook is told to need renders the same stored integer the
        # entry deducted: "the projection equals what logging will actually take".
        assert required["quantity"] == format_quantity(line.quantity_used, units[line.ingredient_id])

# --- Linked production: modifier-option consumption (5.2) -----------------------
#
# Spec (order-modifiers, "Ingredient-consuming modifiers deduct stock"): "A modifier
# option that consumes ingredients SHALL cause those ingredients to be deducted when
# the dish is produced, through the production entry for that dish. An option that
# consumes no ingredients SHALL have no stock effect." Design D6: the entry's
# consumption = the version's lines **plus** the selected options' ingredient rows;
# unlinked (batch) production is unchanged.


def _cheese(session: Session, *, balance: int = 2_000_000, unit_cost_cents: int = 400) -> Ingredient:
    """The ingredient the "Extra cheese" option consumes: 2.000 kg on the shelf."""
    return _item(session, "Cheese", "kg", balance=balance, unit_cost_cents=unit_cost_cents)


def _extras(
    cheese: Ingredient, *, quantity_per_batch: int = 100_000, extra_options: list[dict] | None = None
) -> list[dict]:
    """The "Extras" modifier payload: an "Extra cheese" option consuming cheese per
    batch — the consumption row that links production to the order line — plus any
    further options the test needs."""
    return [
        {
            "name": "Extras",
            "options": [
                {
                    "name": "Extra cheese",
                    "price_delta_cents": 50,
                    "ingredients": [{"ingredient_id": cheese.id, "quantity_per_batch": quantity_per_batch}],
                },
                *(extra_options or []),
            ],
        }
    ]


def _anchor_groups(session: Session, version: RecipeVersion, groups: list[dict]) -> None:
    """Write the modifier group payloads as catalog rows the dish references —
    the fixture the production tests build on now that the recipe save carries
    group references, not inline definitions (shared-topping-catalog 3.1): a
    global group with its options and consumption rows, referenced by the dish
    through the recipe-level join (D2) — the shape the catalog endpoints create
    and the intake validation reads from."""
    for group_payload in groups:
        group = ModifierGroup(name=group_payload["name"])
        session.add(group)
        session.flush()
        for option_payload in group_payload["options"]:
            option = ModifierOption(
                modifier_group_id=group.id,
                name=option_payload["name"],
                price_delta_cents=option_payload["price_delta_cents"],
                is_substitution=option_payload.get("is_substitution", False),
            )
            session.add(option)
            session.flush()
            for row in option_payload.get("ingredients", []):
                session.add(
                    ModifierOptionIngredient(
                        modifier_option_id=option.id,
                        ingredient_id=row["ingredient_id"],
                        quantity_per_batch=row["quantity_per_batch"],
                    )
                )
        session.add(RecipeModifierGroup(recipe_id=version.recipe_id, modifier_group_id=group.id))
    session.flush()


def _dish_with_extras(
    session: Session,
    *,
    cheese: Ingredient,
    quantity_per_batch: int = 100_000,
    extra_options: list[dict] | None = None,
    plates_per_batch: int = 10,
    base_lines: list[dict[str, int]],
    name: str = "Cheese crêpe",
) -> Recipe:
    """A dish whose current version offers the "Extra cheese" option (design D6)."""
    recipe = Recipe(name=name)
    session.add(recipe)
    session.commit()
    version = save_version(
        session,
        recipe.id,
        plates_per_batch=plates_per_batch,
        selling_price_cents=300,
        lines=base_lines,
    )
    _anchor_groups(
        session,
        version,
        _extras(cheese, quantity_per_batch=quantity_per_batch, extra_options=extra_options),
    )
    session.refresh(recipe)
    return recipe


def _option(session: Session, dish: Recipe, name: str) -> ModifierOption:
    """The dish's offered option with this name — read through the join its group
    is referenced in (shared-topping-catalog D2/D3)."""
    return session.scalar(
        select(ModifierOption)
        .join(ModifierGroup, ModifierOption.modifier_group_id == ModifierGroup.id)
        .join(RecipeModifierGroup, RecipeModifierGroup.modifier_group_id == ModifierGroup.id)
        .where(RecipeModifierGroup.recipe_id == dish.id)
        .where(ModifierOption.name == name)
        .where(ModifierGroup.hidden.is_(False), ModifierOption.hidden.is_(False))
    )


def _order_line(session: Session, chef: User, dish: Recipe, *, plates: int = 10, options=()) -> OrderLine:
    """One intake order line for the dish selecting the given options; the line pins
    the version in force at intake, as every order line does (5.1)."""
    order = intake_order(
        session,
        "whatsapp",
        [{"recipe_id": dish.id, "plates": plates, "modifiers": [option.id for option in options]}],
        user_id=chef.id,
    )
    return order.lines[0]


def test_extra_cheese_deducts_cheese_through_a_linked_entry(session, chef):
    """The spec's first scenario: the production entry for a dish with "Extra cheese"
    selected deducts the additional cheese, on top of the recipe's own lines. The
    option's row scales by the INV-6 batch rule and flows through the same pricing,
    line, movement and shortfall machinery as a recipe line — no special case."""
    cheese = _cheese(session)
    flour = _item(session, "Flour", "kg", balance=5_000_000, unit_cost_cents=60)
    dish = _dish_with_extras(session, cheese=cheese, base_lines=[_line(flour, 400_000)])
    line = _order_line(session, chef, dish, plates=10, options=[_option(session, dish, "Extra cheese")])

    entry = log_production(session, dish.id, 10, user_id=chef.id, order_line_id=line.id)

    assert entry.order_line_id == line.id
    assert entry.recipe_version_id == dish.current_version_id
    lines = {row.ingredient_id: row for row in _entry_lines(session, entry.id)}
    assert lines[cheese.id].quantity_used == 100_000  # ceil(100_000 × 10 ÷ 10), INV-6
    assert lines[cheese.id].unit_cost_cents == 400
    assert lines[cheese.id].line_cost_cents == 40  # round_half_up(400 × 100_000 ÷ 1e6)
    assert lines[flour.id].quantity_used == 400_000  # the base line, unchanged
    assert lines[flour.id].line_cost_cents == 24
    assert entry.total_cost_cents == 64  # the total sums the already-rounded line values
    assert _balance(session, cheese.id) == 1_900_000
    assert _balance(session, flour.id) == 4_600_000
    movements = [
        row for row in _movement_rows(session, cheese.id) if row.type == MovementType.PRODUCTION_USAGE
    ]
    assert len(movements) == 1
    assert movements[0].quantity_signed == -100_000
    assert str(movements[0].source_ref) == str(entry.id)


def test_no_onions_deducts_nothing_extra(session, chef):
    """The spec's second scenario: an option that consumes no ingredients has no
    stock effect — the linked entry's lines, quantities and total are what the same
    plates log unlinked."""
    cheese = _cheese(session)
    flour = _item(session, "Flour", "kg", balance=5_000_000, unit_cost_cents=60)
    dish = _dish_with_extras(
        session,
        cheese=cheese,
        base_lines=[_line(flour, 400_000)],
        extra_options=[{"name": "No onions", "price_delta_cents": 0}],
    )
    line = _order_line(session, chef, dish, plates=10, options=[_option(session, dish, "No onions")])

    linked = log_production(session, dish.id, 10, user_id=chef.id, order_line_id=line.id)
    unlinked = log_production(session, dish.id, 10, user_id=chef.id)

    assert linked.order_line_id == line.id
    assert [
        (row.ingredient_id, row.quantity_used, row.line_cost_cents) for row in _entry_lines(session, linked.id)
    ] == [(row.ingredient_id, row.quantity_used, row.line_cost_cents) for row in _entry_lines(session, unlinked.id)]
    assert linked.total_cost_cents == unlinked.total_cost_cents
    assert _balance(session, cheese.id) == 2_000_000  # nothing touched


def test_option_consumption_rounds_up_per_plate(session, chef):
    """INV-6 over the option's own row: 1 g of cheese per 3-plate batch, 2 plates →
    ceil(2 000 ÷ 3) = 667 mg, never the truncated 666 (the rounding trap: pin the
    stored integer, not the rendered string)."""
    cheese = _cheese(session, balance=1_000_000)
    flour = _item(session, "Flour", "kg", balance=10 * KG, unit_cost_cents=60)
    dish = _dish_with_extras(
        session, cheese=cheese, quantity_per_batch=1_000, plates_per_batch=3, base_lines=[_line(flour, 3)]
    )
    line = _order_line(session, chef, dish, plates=2, options=[_option(session, dish, "Extra cheese")])

    entry = log_production(session, dish.id, 2, user_id=chef.id, order_line_id=line.id)

    lines = {row.ingredient_id: row for row in _entry_lines(session, entry.id)}
    assert lines[cheese.id].quantity_used == 667
    assert _balance(session, cheese.id) == 999_333


def test_two_options_consuming_the_same_ingredient_book_one_line(session, chef):
    """"Extra cheese" + "Double cheese" both consume cheese: the entry books one
    cheese line with the summed shares. `ProductionLine`'s primary key is the
    (entry, ingredient) pair — two rows for one ingredient could not be written —
    so the merge happens before the lines are planned."""
    cheese = _cheese(session)
    flour = _item(session, "Flour", "kg", balance=5_000_000, unit_cost_cents=60)
    dish = _dish_with_extras(
        session,
        cheese=cheese,
        base_lines=[_line(flour, 400_000)],
        quantity_per_batch=50_000,
        extra_options=[
            {
                "name": "Double cheese",
                "price_delta_cents": 25,
                "ingredients": [{"ingredient_id": cheese.id, "quantity_per_batch": 30_000}],
            }
        ],
    )
    line = _order_line(
        session,
        chef,
        dish,
        plates=10,
        options=[_option(session, dish, "Extra cheese"), _option(session, dish, "Double cheese")],
    )

    entry = log_production(session, dish.id, 10, user_id=chef.id, order_line_id=line.id)

    cheese_rows = [row for row in _entry_lines(session, entry.id) if row.ingredient_id == cheese.id]
    assert len(cheese_rows) == 1
    assert cheese_rows[0].quantity_used == 80_000  # 50_000 + 30_000, per batch of 10
    assert _balance(session, cheese.id) == 1_920_000


def test_a_linked_entry_short_on_the_option_ingredient_is_refused_naming_it(session, chef):
    """V-1 covers the option's ingredient like any other line: a run short on cheese
    is refused 409 naming cheese, and nothing is written (conformance #3)."""
    cheese = _cheese(session, balance=50_000)
    flour = _item(session, "Flour", "kg", balance=5_000_000, unit_cost_cents=60)
    dish = _dish_with_extras(session, cheese=cheese, base_lines=[_line(flour, 400_000)])
    line = _order_line(session, chef, dish, plates=10, options=[_option(session, dish, "Extra cheese")])
    before = _balances(session)

    with pytest.raises(DomainError) as refused:
        log_production(session, dish.id, 10, user_id=chef.id, order_line_id=line.id)

    error = refused.value
    assert error.code == INSUFFICIENT_STOCK
    assert len(error.details) == 1
    assert error.details[0]["name"] == "Cheese"
    assert error.details[0]["available"] == "0.050"
    assert error.details[0]["required"] == "0.100"
    assert _all_entries(session) == []
    assert _movement_rows(session, cheese.id) == []
    assert _balances(session) == before


def test_an_unpriced_option_ingredient_is_refused(session, chef):
    """FR-014 over the option's row: modifier consumption is exempt from the price
    rule at definition time — design D6 keeps it out of costing — but logging cannot
    invent a number: a run whose option names an unpriced ingredient is refused 400
    naming it, and nothing is written."""
    cheese = Ingredient(name="Cheese", unit_of_measure="kg", min_stock_quantity=0)
    cheese.stock = IngredientStock(quantity=2_000_000)
    session.add(cheese)
    session.commit()
    flour = _item(session, "Flour", "kg", balance=5_000_000, unit_cost_cents=60)
    dish = _dish_with_extras(session, cheese=cheese, base_lines=[_line(flour, 400_000)])
    line = _order_line(session, chef, dish, plates=10, options=[_option(session, dish, "Extra cheese")])

    with pytest.raises(DomainError) as refused:
        log_production(session, dish.id, 10, user_id=chef.id, order_line_id=line.id)

    assert refused.value.code == MISSING_PRICE
    assert "Cheese" in refused.value.message
    assert _all_entries(session) == []
    assert _movement_rows(session, cheese.id) == []


def test_an_unknown_order_line_is_refused_and_stores_nothing(session, chef):
    cheese = _cheese(session)
    flour = _item(session, "Flour", "kg", balance=5_000_000, unit_cost_cents=60)
    dish = _dish_with_extras(session, cheese=cheese, base_lines=[_line(flour, 400_000)])

    with pytest.raises(DomainError) as refused:
        log_production(session, dish.id, 10, user_id=chef.id, order_line_id=999)

    assert refused.value.code == NOT_FOUND
    assert "999" in refused.value.message
    assert _all_entries(session) == []
    assert _movement_rows(session, cheese.id) == []
    assert _balance(session, cheese.id) == 2_000_000


def test_a_line_of_another_recipe_is_refused_and_stores_nothing(session, chef):
    """The line is the dish the kitchen fired: logging it against another recipe is
    a caller mistake, refused before any write (the same vocabulary 5.1 gives an
    option that is not this dish's to select)."""
    cheese = _cheese(session)
    flour = _item(session, "Flour", "kg", balance=5_000_000, unit_cost_cents=60)
    dish = _dish_with_extras(session, cheese=cheese, base_lines=[_line(flour, 400_000)])
    other = _dish(session, "Plain crêpe", 10, [_line(flour, 400_000)])
    line = _order_line(session, chef, other, plates=10)

    with pytest.raises(DomainError) as refused:
        log_production(session, dish.id, 10, user_id=chef.id, order_line_id=line.id)

    assert refused.value.code == NOT_FOUND
    assert f"recipe {other.id}" in refused.value.message
    assert _all_entries(session) == []
    assert _balance(session, cheese.id) == 2_000_000


def test_a_linked_entry_with_an_unselected_line_matches_unlinked(session, chef):
    """The link alone changes nothing: a line with no selections produces exactly
    what the same plates log unlinked, and the entry records the link."""
    cheese = _cheese(session)
    flour = _item(session, "Flour", "kg", balance=5_000_000, unit_cost_cents=60)
    dish = _dish_with_extras(session, cheese=cheese, base_lines=[_line(flour, 400_000)])
    line = _order_line(session, chef, dish, plates=10)

    linked = log_production(session, dish.id, 10, user_id=chef.id, order_line_id=line.id)
    unlinked = log_production(session, dish.id, 10, user_id=chef.id)

    assert linked.order_line_id == line.id
    assert [(row.ingredient_id, row.quantity_used) for row in _entry_lines(session, linked.id)] == [
        (row.ingredient_id, row.quantity_used) for row in _entry_lines(session, unlinked.id)
    ]
    assert linked.total_cost_cents == unlinked.total_cost_cents
    assert _balance(session, cheese.id) == 2_000_000


def test_a_substitution_option_deducts_its_new_ingredient(session, chef):
    """"Almond milk for dairy" (is_substitution) consumes almond milk: the linked
    entry deducts the almond, and the dairy line it replaces is untouched — a
    substitution is a selection like any other (5.1)."""
    almond = _item(session, "Almond milk", "L", balance=2_000, unit_cost_cents=120)
    milk = _item(session, "Milk", "L", balance=4_000, unit_cost_cents=90)
    recipe = Recipe(name="Almond crêpe")
    session.add(recipe)
    session.commit()
    version = save_version(
        session,
        recipe.id,
        plates_per_batch=10,
        selling_price_cents=300,
        lines=[_line(milk, 400)],
    )
    _anchor_groups(
        session,
        version,
        [
            {
                "name": "Milk",
                "options": [
                    {
                        "name": "Almond milk for dairy",
                        "price_delta_cents": 0,
                        "is_substitution": True,
                        "ingredients": [{"ingredient_id": almond.id, "quantity_per_batch": 800}],
                    }
                ],
            }
        ],
    )
    session.refresh(recipe)
    option = _option(session, recipe, "Almond milk for dairy")
    line = _order_line(session, chef, recipe, plates=10, options=[option])

    entry = log_production(session, recipe.id, 10, user_id=chef.id, order_line_id=line.id)

    lines = {row.ingredient_id: row for row in _entry_lines(session, entry.id)}
    assert lines[almond.id].quantity_used == 800
    assert lines[milk.id].quantity_used == 400
    assert _balance(session, almond.id) == 1_200
    assert _balance(session, milk.id) == 3_600


def test_a_linked_entry_pins_the_version_the_line_ordered(session, chef):
    """The line is the customer's dish snapshot: the entry pins the version the line
    ordered — and the selected options' consumption scales by that version's batch
    size — never a version saved after intake."""
    cheese = _cheese(session)
    flour = _item(session, "Flour", "kg", balance=5_000_000, unit_cost_cents=60)
    dish = Recipe(name="Late edit crêpe")
    session.add(dish)
    session.commit()
    version = save_version(
        session,
        dish.id,
        plates_per_batch=10,
        selling_price_cents=300,
        lines=[_line(flour, 100_000)],
    )
    _anchor_groups(session, version, _extras(cheese))
    session.refresh(dish)
    first_version = dish.current_version_id
    line = _order_line(session, chef, dish, plates=10, options=[_option(session, dish, "Extra cheese")])

    # The recipe moves on after intake: a second version, different batch size and
    # quantities — the fired line must not follow it.
    second = save_version(
        session,
        dish.id,
        plates_per_batch=5,
        selling_price_cents=350,
        lines=[_line(flour, 200_000)],
    )
    _anchor_groups(session, second, _extras(cheese, quantity_per_batch=300_000))
    session.refresh(dish)
    assert dish.current_version_id != first_version

    entry = log_production(session, dish.id, 10, user_id=chef.id, order_line_id=line.id)

    assert entry.recipe_version_id == first_version
    assert entry.order_line_id == line.id
    lines = {row.ingredient_id: row for row in _entry_lines(session, entry.id)}
    assert lines[flour.id].quantity_used == 100_000  # v1's ceil(100_000 × 10 ÷ 10), not v2's 400_000
    assert lines[cheese.id].quantity_used == 100_000  # v1's option row at v1's batch size
