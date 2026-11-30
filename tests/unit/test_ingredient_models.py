"""Schema-level guarantees for the ingredient entities (T009 ->
src/app/models/ingredient.py; data-model.md INV-2, INV-4).

The mutation path (T019) validates before it writes, but the data model states
these as "at all times" claims, so the database itself has to refuse the bad
row:
* `IngredientStock.quantity` "MUST be >= 0 at all times" (INV-4);
* `min_stock_quantity` ">= 0";
* `unit_cost_cents` ">= 0; cost per one full unit of measure";
* `name` unique, `unit_of_measure` one of the fixed units — "changing it would
  break movement history — no edit path exists in v1";
* `IngredientStock` is 1:1 with `Ingredient`; `IngredientPrice` is append-only
  (INV-2), the current price being the greatest `effective_from`.

RED until `src/app/models/ingredient.py` exists.
"""

from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import Base, build_engine, session_factory
from app.models import utc_now
from app.models.ingredient import Ingredient, IngredientPrice, IngredientStock

MINOR = 1_000_000  # one kg, in minor units (research R3)


@pytest.fixture()
def session(tmp_path) -> Session:
    """A session over a throwaway database with the ingredient tables created."""
    engine = build_engine(tmp_path / "kitchen.db")
    Base.metadata.create_all(engine)
    with session_factory(engine)() as session:
        yield session


def _flour(session: Session, **overrides) -> Ingredient:
    values = {"name": "Flour", "unit_of_measure": "kg", "min_stock_quantity": 2 * MINOR}
    values.update(overrides)
    ingredient = Ingredient(**values)
    session.add(ingredient)
    session.commit()
    return ingredient


# --- Ingredient ---------------------------------------------------------------


def test_an_ingredient_is_created_and_read_back(session: Session):
    flour = _flour(session)

    stored = session.get(Ingredient, flour.id)
    assert stored.name == "Flour"
    assert stored.unit_of_measure == "kg"
    assert stored.min_stock_quantity == 2 * MINOR
    assert isinstance(stored.min_stock_quantity, int), "quantities are integers in minor units"


def test_two_ingredients_cannot_share_a_name(session: Session):
    _flour(session)

    with pytest.raises(IntegrityError):
        _flour(session, name="Flour")


def test_an_ingredient_without_a_name_is_refused(session: Session):
    with pytest.raises(IntegrityError):
        _flour(session, name=None)


def test_unit_of_measure_is_one_of_the_fixed_units(session: Session):
    with pytest.raises(IntegrityError, match="kg"):
        _flour(session, unit_of_measure="gram")


def test_a_negative_low_stock_threshold_is_refused(session: Session):
    with pytest.raises(IntegrityError):
        _flour(session, min_stock_quantity=-1)


def test_a_display_unit_may_be_a_sub_unit_of_the_registered_unit(session: Session):
    """A kg item can be shown in grams; the preference is stored alongside the fixed unit."""
    flour = _flour(session, display_unit="g")
    assert session.get(Ingredient, flour.id).display_unit == "g"


def test_no_display_unit_is_allowed_and_reads_as_none(session: Session):
    flour = _flour(session)
    assert session.get(Ingredient, flour.id).display_unit is None


def test_a_display_unit_that_is_not_a_sub_unit_is_refused(session: Session):
    """A kg item cannot be shown in litres: the display choice is bounded by the registered unit."""
    with pytest.raises(IntegrityError):
        _flour(session, display_unit="L")


def test_a_display_unit_that_is_not_a_known_unit_is_refused(session: Session):
    with pytest.raises(IntegrityError):
        _flour(session, display_unit="litre")


# --- IngredientStock --------------------------------------------------------


def test_a_balance_row_is_one_row_per_ingredient(session: Session):
    flour = _flour(session)
    session.add(IngredientStock(ingredient_id=flour.id, quantity=0))
    session.commit()

    assert len(session.scalars(select(IngredientStock)).all()) == 1
    assert session.get(IngredientStock, flour.id).quantity == 0


def test_two_balance_rows_for_one_ingredient_are_refused(session: Session):
    flour = _flour(session)
    session.add(IngredientStock(ingredient_id=flour.id, quantity=5))
    session.commit()

    with pytest.raises(IntegrityError):
        session.add(IngredientStock(ingredient_id=flour.id, quantity=3))
        session.commit()


def test_a_balance_row_for_an_unknown_ingredient_is_refused(session: Session):
    # foreign_keys=ON is set by app.db (T008); SQLite leaves it off by default.
    with pytest.raises(IntegrityError):
        session.add(IngredientStock(ingredient_id=999, quantity=1))
        session.commit()


def test_the_balance_can_never_be_negative(session: Session):
    """data-model.md: `quantity` "MUST be >= 0 at all times" (INV-4)."""
    flour = _flour(session)

    with pytest.raises(IntegrityError):
        session.add(IngredientStock(ingredient_id=flour.id, quantity=-1))
        session.commit()


# --- IngredientPrice --------------------------------------------------------


def test_price_history_appends_rows_and_the_latest_is_the_current_price(session: Session):
    """data-model.md: append-only (INV-2), "current price = max(effective_from)".
    """
    flour = _flour(session)
    session.add_all(
        [
            IngredientPrice(ingredient_id=flour.id, unit_cost_cents=60, effective_from=datetime(2026, 11, 1, tzinfo=UTC)),
            IngredientPrice(ingredient_id=flour.id, unit_cost_cents=75, effective_from=datetime(2026, 11, 2, tzinfo=UTC)),
            IngredientPrice(ingredient_id=flour.id, unit_cost_cents=70, effective_from=datetime(2026, 10, 30, tzinfo=UTC)),
        ]
    )
    session.commit()

    assert len(flour.prices) == 3, "a second receipt at a different cost appends, never replaces"
    assert flour.prices[0].unit_cost_cents == 70, "prices come back oldest-first"
    assert flour.prices[-1].unit_cost_cents == 75


def test_a_free_price_is_allowed_but_a_negative_one_is_not(session: Session):
    flour = _flour(session)
    session.add(IngredientPrice(ingredient_id=flour.id, unit_cost_cents=0))
    session.commit()

    with pytest.raises(IntegrityError):
        session.add(IngredientPrice(ingredient_id=flour.id, unit_cost_cents=-1))
        session.commit()


def test_a_price_without_an_effective_from_is_stamped_utc(session: Session):
    """SQLite has no `timestamptz`; timestamps are stored as UTC and the API
    layer renders them with an offset (contracts/http-api.md)."""
    flour = _flour(session)
    price = IngredientPrice(ingredient_id=flour.id, unit_cost_cents=50)
    session.add(price)
    session.commit()

    stored = session.get(IngredientPrice, price.id)
    assert isinstance(stored.effective_from, datetime)
    assert stored.effective_from.tzinfo is None, "naive UTC at rest"
    assert abs((utc_now().replace(tzinfo=None) - stored.effective_from).total_seconds()) < 60
