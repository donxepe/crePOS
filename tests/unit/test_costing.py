"""Unit tests for costing math (T038; tests first — Principle II).

Rules pinned here, quoted from research R3 / R4 and data-model.md:

* `cost_per_batch = Σ round_half_up(unit_cost_cents × quantity_per_batch ÷ UNIT_SCALE)`
  — every line is rounded to whole cents *before* it is summed, so the batch total
  is the sum of the costs a cook can see, never the unrounded product (research R3);
* `cost_per_plate = round_half_up(cost_per_batch ÷ plates_per_batch)` — money rounds
  half-up, unlike consumed quantities, which round UP (INV-6);
* `margin = selling_price_cents − cost_per_plate`, and "negative is reported as such"
  (FR-011): a loss-making dish is shown as a loss, never clamped to zero;
* the price used is the one in force at the instant the caller names: "current price =
  max(effective_from) per ingredient", and the historical price is the greatest
  `effective_from` at or before that instant (INV-5). Price rows are append-only —
  "never updated or deleted" (INV-2) — so costing a version twice at the same instant
  gives the same number and writes nothing.
* FR-014 / INV-7: a line whose ingredient has no price row in force cannot be costed —
  the lookup refuses and names the ingredient instead of inventing a number.

Interface these tests pin (RED until `src/app/services/costing.py` (T041) exists):

    price_at(session, ingredient_id, at) -> int | None
    version_cost(session, recipe_version, at) -> VersionCost

`VersionCost` carries `batch_cents`, `plate_cents` and `margin_cents` (the last may be
negative). `at` is a naive UTC datetime, exactly how `effective_from` is stored.
"""

from datetime import datetime
from itertools import count

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import build_engine, session_factory
from app.errors import MISSING_PRICE, DomainError
from app.models import create_schema
from app.models.ingredient import Ingredient, IngredientPrice, IngredientStock
from app.models.movement import StockMovement
from app.models.recipe import Recipe, RecipeLine, RecipeVersion
from app.services.costing import price_at, version_cost

# Naive UTC instants, matching the stored `effective_from` (app/times.py).
JAN_1 = datetime(2026, 1, 1, 0, 0, 0)
FEB_1 = datetime(2026, 2, 1, 0, 0, 0)
MAR_1 = datetime(2026, 3, 1, 0, 0, 0)
AFTER = datetime(2026, 4, 1, 0, 0, 0)

_recipe_names = count(1)


@pytest.fixture()
def session(tmp_path) -> Session:
    """A session over a throwaway kitchen database with the full schema."""
    engine = build_engine(tmp_path / "kitchen.db")
    create_schema(engine)
    with session_factory(engine)() as session:
        yield session


def _ingredient(session: Session, name: str, unit: str = "kg") -> Ingredient:
    """A stock item with its 1:1 balance row, so a costing read has something to look up."""
    item = Ingredient(name=name, unit_of_measure=unit, min_stock_quantity=0)
    item.stock = IngredientStock(quantity=0)
    session.add(item)
    session.commit()
    return item


def _price(session: Session, ingredient: Ingredient, cents: int, effective_from: datetime) -> IngredientPrice:
    """Append one effective-dated price row (INV-2: rows are only ever appended)."""
    price = IngredientPrice(ingredient_id=ingredient.id, unit_cost_cents=cents, effective_from=effective_from)
    session.add(price)
    session.commit()
    return price


def _version(
    session: Session,
    lines: list[tuple[Ingredient, int]],
    *,
    created_at: datetime,
    selling_price_cents: int = 300,
    plates_per_batch: int = 20,
) -> RecipeVersion:
    """A version with its lines, written straight to the tables — costing must not need
    the recipe service's save path to do its arithmetic."""
    # `Recipe.name` is unique, so each version built here belongs to its own dish.
    recipe = Recipe(name=f"Costing fixture {next(_recipe_names)}")
    session.add(recipe)
    session.commit()

    version = RecipeVersion(
        recipe_id=recipe.id,
        version=1,
        plates_per_batch=plates_per_batch,
        selling_price_cents=selling_price_cents,
        created_at=created_at,
    )
    # Attached through the relationship so the version's id is assigned before
    # the lines are flushed.
    version.lines = [
        RecipeLine(ingredient_id=ingredient.id, quantity_per_batch=quantity) for ingredient, quantity in lines
    ]
    recipe.current_version_id = version.id
    session.add(version)
    session.commit()
    session.refresh(version)
    return version


def _all_prices(session: Session) -> list[tuple[int, int, datetime]]:
    """Every price row as `(id, cents, effective_from)`, oldest first."""
    rows = session.scalars(select(IngredientPrice).order_by(IngredientPrice.id)).all()
    return [(row.id, row.unit_cost_cents, row.effective_from) for row in rows]


# --- price_at: which row is in force at an instant ----------------------------


def test_price_at_is_the_row_with_the_greatest_effective_from(session: Session):
    """data-model.md / research R4: "current price = max(effective_from) per ingredient"."""
    flour = _ingredient(session, "Flour")
    _price(session, flour, 60, JAN_1)
    _price(session, flour, 75, FEB_1)
    _price(session, flour, 70, MAR_1)

    assert price_at(session, flour.id, AFTER) == 70, "the newest effective_from is the current price"


def test_price_at_at_an_earlier_instant_is_the_row_effective_then(session: Session):
    """Historical costing reads the greatest `effective_from` at or before the instant."""
    butter = _ingredient(session, "Butter")
    _price(session, butter, 500, JAN_1)
    _price(session, butter, 550, MAR_1)

    assert price_at(session, butter.id, FEB_1) == 500, "the price in force in February is the January row"


def test_price_at_includes_a_row_whose_effective_from_is_exactly_the_instant(session: Session):
    """`effective_from` is inclusive: a price becomes effective at its own timestamp."""
    sugar = _ingredient(session, "Sugar")
    _price(session, sugar, 80, JAN_1)
    _price(session, sugar, 90, FEB_1)

    assert price_at(session, sugar.id, FEB_1) == 90
    assert price_at(session, sugar.id, datetime(2026, 1, 31, 23, 59, 59)) == 80


def test_price_at_is_none_when_no_price_row_exists_yet(session: Session):
    """FR-014: crePOS never invents a cost for an ingredient nobody has bought."""
    salt = _ingredient(session, "Salt")

    assert price_at(session, salt.id, AFTER) is None


def test_price_at_picks_the_last_appended_row_when_two_share_an_effective_from(session: Session):
    """Rows are append-only (INV-2), so a same-instant correction is a new row:
    the one written later is in force."""
    milk = _ingredient(session, "Milk", "L")
    _price(session, milk, 90, JAN_1)
    _price(session, milk, 100, JAN_1)

    assert price_at(session, milk.id, AFTER) == 100


def test_price_at_never_adds_updates_or_deletes_a_price_row(session: Session):
    """INV-2: costing reads history, it never rewrites it."""
    flour = _ingredient(session, "Flour")
    _price(session, flour, 60, JAN_1)
    _price(session, flour, 75, FEB_1)
    before = _all_prices(session)

    price_at(session, flour.id, JAN_1)
    price_at(session, flour.id, AFTER)

    assert _all_prices(session) == before, "price rows are never updated or deleted (INV-2)"


def test_appending_a_price_leaves_the_earlier_instant_unchanged(session: Session):
    """INV-5: the price behind an already-costed figure does not move when a new
    receipt is recorded (quickstart Scenario E)."""
    butter = _ingredient(session, "Butter")
    _price(session, butter, 500, JAN_1)
    assert price_at(session, butter.id, JAN_1) == 500

    _price(session, butter, 550, MAR_1)

    assert price_at(session, butter.id, JAN_1) == 500, "the January instant still sees 5.00"
    assert price_at(session, butter.id, AFTER) == 550, "the current price is the appended row"


# --- version_cost: batch arithmetic -------------------------------------------


def test_cost_per_batch_sums_half_up_rounded_line_costs(session: Session):
    """The quickstart batch: 1.000 kg flour @ 0.60 + 0.400 L milk @ 0.90 +
    0.200 kg butter @ 5.00 + 0.100 kg sugar @ 0.80 = 204 cents."""
    flour = _ingredient(session, "Flour")
    milk = _ingredient(session, "Milk", "L")
    butter = _ingredient(session, "Butter")
    sugar = _ingredient(session, "Sugar")
    for item, cents in ((flour, 60), (milk, 90), (butter, 500), (sugar, 80)):
        _price(session, item, cents, JAN_1)

    version = _version(
        session,
        [(flour, 1_000_000), (milk, 400), (butter, 200_000), (sugar, 100_000)],
        created_at=JAN_1,
    )

    cost = version_cost(session, version, AFTER)
    assert cost.batch_cents == 60 + 36 + 100 + 8 == 204


def test_each_line_is_rounded_to_cents_before_it_is_summed(session: Session):
    """Two half-cent lines are two cents, not one: totals sum already-rounded values
    (research R3), never the unrounded product."""
    flour = _ingredient(session, "Flour")
    butter = _ingredient(session, "Butter")
    _price(session, flour, 1, JAN_1)
    _price(session, butter, 1, JAN_1)

    version = _version(session, [(flour, 500_000), (butter, 500_000)], created_at=JAN_1)

    cost = version_cost(session, version, AFTER)
    assert cost.batch_cents == 2, "round_half_up(0.5) + round_half_up(0.5) = 2, not round_half_up(1.0) = 1"


def test_line_money_rounds_half_up_at_the_cent_boundary(session: Session):
    """Half a cent rounds up; anything below it rounds down (INV-6)."""
    flour = _ingredient(session, "Flour")
    _price(session, flour, 1, JAN_1)

    version = _version(session, [(flour, 500_000)], created_at=JAN_1)
    assert version_cost(session, version, AFTER).batch_cents == 1, "0.5 cent rounds up to 1"

    trimmed = _version(session, [(flour, 499_999)], created_at=JAN_1)
    assert version_cost(session, trimmed, AFTER).batch_cents == 0, "0.499999 cent rounds to 0"


def test_each_line_is_divided_by_its_own_unit_scale(session: Session):
    """UNIT_SCALE is per unit of measure: kg = 1_000_000, L = 1_000, pieces = 1."""
    milk = _ingredient(session, "Milk", "L")
    eggs = _ingredient(session, "Eggs", "pieces")
    _price(session, milk, 90, JAN_1)
    _price(session, eggs, 25, JAN_1)

    version = _version(session, [(milk, 400), (eggs, 3)], created_at=JAN_1)

    cost = version_cost(session, version, AFTER)
    assert cost.batch_cents == 36 + 75 == 111, "0.400 L @ 0.90 and 3 pieces @ 0.25"


@pytest.mark.parametrize(
    ("batch_cents", "plates_per_batch", "expected"),
    [
        (204, 20, 10),  # 10.2 -> 10
        (210, 20, 11),  # 10.5 -> 11, the half goes up
        (199, 20, 10),  # 9.95 -> 10
        (1, 20, 0),  # 0.05 -> 0
        (7, 7, 1),  # exact division, no residue
    ],
)
def test_cost_per_plate_rounds_the_batch_cost_half_up(session: Session, batch_cents, plates_per_batch, expected):
    """`cost_per_plate = round_half_up(cost_per_batch ÷ plates_per_batch)` (research R3).

    A 1-cent-per-kg flour line costs exactly `batch_cents` cents, so each case is
    the division alone.
    """
    flour = _ingredient(session, "Flour")
    _price(session, flour, batch_cents, JAN_1)
    version = _version(session, [(flour, 1_000_000)], created_at=JAN_1, plates_per_batch=plates_per_batch)

    cost = version_cost(session, version, AFTER)
    assert cost.batch_cents == batch_cents
    assert cost.plate_cents == expected, f"{batch_cents} cents over {plates_per_batch} plates"


def test_batch_cost_prices_the_stored_quantity_and_does_not_round_it_up(session: Session):
    """INV-6's two rules stay separate: a consumed quantity rounds UP, a batch's
    cost is its stored `quantity_per_batch` priced and then rounded half-up.
    A 3-plate batch taking 100 000 mg of flour at 1 cent/kg is 0.1 cent, i.e. 0."""
    flour = _ingredient(session, "Flour")
    _price(session, flour, 1, JAN_1)
    version = _version(session, [(flour, 100_000)], created_at=JAN_1, plates_per_batch=3)

    cost = version_cost(session, version, AFTER)
    assert cost.batch_cents == 0, "costing uses 100 000 mg, not ceil(100 000 / 3) = 33 334 mg"
    assert cost.plate_cents == 0


# --- margin -------------------------------------------------------------------


def test_margin_is_selling_price_minus_cost_per_plate(session: Session):
    """FR-011: the quickstart dish sells 3.00/plate and costs 0.10/plate."""
    flour = _ingredient(session, "Flour")
    milk = _ingredient(session, "Milk", "L")
    butter = _ingredient(session, "Butter")
    sugar = _ingredient(session, "Sugar")
    for item, cents in ((flour, 60), (milk, 90), (butter, 500), (sugar, 80)):
        _price(session, item, cents, JAN_1)

    version = _version(
        session,
        [(flour, 1_000_000), (milk, 400), (butter, 200_000), (sugar, 100_000)],
        created_at=JAN_1,
        selling_price_cents=300,
    )

    cost = version_cost(session, version, AFTER)
    assert cost.plate_cents == 10
    assert cost.margin_cents == 300 - 10 == 290


def test_a_negative_margin_is_reported_as_negative(session: Session):
    """Spec: "negative is reported as such" — a loss-making dish is not clamped."""
    butter = _ingredient(session, "Butter")
    _price(session, butter, 500, JAN_1)

    version = _version(session, [(butter, 1_000_000)], created_at=JAN_1, selling_price_cents=5, plates_per_batch=20)
    cost = version_cost(session, version, AFTER)
    assert cost.batch_cents == 500
    assert cost.plate_cents == 25
    assert cost.margin_cents == 5 - 25 == -20, "the loss is shown, not hidden"


# --- the instant the prices are read at ---------------------------------------


def test_version_cost_uses_the_prices_in_force_at_the_given_instant(session: Session):
    """FR-010 / research R4: the same version costs 2.04 at its creation date and
    2.14 after butter is repriced from 5.00 to 5.50 (quickstart Scenario E)."""
    flour = _ingredient(session, "Flour")
    milk = _ingredient(session, "Milk", "L")
    butter = _ingredient(session, "Butter")
    sugar = _ingredient(session, "Sugar")
    for item, cents in ((flour, 60), (milk, 90), (butter, 500), (sugar, 80)):
        _price(session, item, cents, JAN_1)

    version = _version(
        session,
        [(flour, 1_000_000), (milk, 400), (butter, 200_000), (sugar, 100_000)],
        created_at=JAN_1,
    )

    assert version_cost(session, version, JAN_1).batch_cents == 204
    _price(session, butter, 550, MAR_1)
    assert version_cost(session, version, JAN_1).batch_cents == 204, "an old version keeps its price"
    assert version_cost(session, version, AFTER).batch_cents == 214, "the current cost moves with the price"


def test_costing_a_line_with_no_price_in_force_raises_missing_price(session: Session):
    """FR-014 / INV-7: refuse and name the ingredient rather than booking a 0 cost."""
    flour = _ingredient(session, "Flour")
    _price(session, flour, 60, JAN_1)
    salt = _ingredient(session, "Salt")

    version = _version(session, [(flour, 1_000_000), (salt, 5_000)], created_at=JAN_1)
    before_prices = _all_prices(session)

    with pytest.raises(DomainError) as exc:
        version_cost(session, version, AFTER)

    assert exc.value.code == MISSING_PRICE
    assert "Salt" in exc.value.message, f"the error names the ingredient: {exc.value.message!r}"
    assert _all_prices(session) == before_prices, "a refused costing writes no price row"


def test_version_cost_writes_no_rows(session: Session):
    """Costing is a read: no movement, no price row, no version appears."""
    flour = _ingredient(session, "Flour")
    _price(session, flour, 60, JAN_1)
    version = _version(session, [(flour, 1_000_000)], created_at=JAN_1)
    before_prices = _all_prices(session)
    before_movements = session.scalar(select(func.count()).select_from(StockMovement))
    before_versions = session.scalar(select(func.count()).select_from(RecipeVersion))

    for _ in range(2):
        version_cost(session, version, AFTER)

    assert _all_prices(session) == before_prices
    assert session.scalar(select(func.count()).select_from(StockMovement)) == before_movements
    assert session.scalar(select(func.count()).select_from(RecipeVersion)) == before_versions
