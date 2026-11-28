"""Unit tests for the single stock mutation path (T016; tests first — Principle II).

These drive `src/app/services/stock.py::apply_movement` (T019), the only code
allowed to touch a balance, on the rules data-model.md states for it:

* INV-4 / research R5 — "`apply_movement` ... validates `balance + delta >= 0`
  before committing"; spec.md edge case: "stock can never display negative
  quantities";
* INV-1 — "the `StockMovement` row and the `IngredientStock` update" happen "in
  one transaction", so the balance always equals the sum of signed movements;
* first price capture (§IngredientPrice) — "the first receipt of an ingredient
  that has no price row yet records its first `IngredientPrice` row from the
  receipt's `unit_cost`" (FR-014); "Later receipts only append price rows when
  the cost differs";
* INV-5 — every movement row carries "the price in force at entry time";
* §StockMovement — `WASTE` is "(−, reason required: e.g. expired/spilled)", the
  reason riding in `source_ref`.

Interface these tests pin (RED until T019 exists):

    apply_movement(session, ingredient_id, movement_type, delta, *,
                   user_id, unit_cost_cents=None, source_ref=None) -> StockMovement

`delta` is the signed change in minor units — the value stored in
`quantity_signed`: positive for a receipt or an up-correction, negative for a
waste or a production deduction. A refusal raises with the contract's code
(contracts/http-api.md names `VALIDATION_ERROR` where it pins one) and rolls the
whole mutation back: no movement row, no balance change, no price row.
"""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import build_engine, session_factory
from app.models import create_schema
from app.models.ingredient import Ingredient, IngredientPrice, IngredientStock
from app.models.movement import MovementType, StockMovement
from app.models.user import User, hash_password
from app.services.stock import apply_movement

MINOR = 1_000_000  # one kg in minor units (research R3)


@pytest.fixture()
def session(tmp_path) -> Session:
    """A session over a throwaway kitchen database with the full schema."""
    engine = build_engine(tmp_path / "kitchen.db")
    create_schema(engine)
    with session_factory(engine)() as session:
        yield session


@pytest.fixture()
def chef(session) -> User:
    """The staff account every movement is attributed to (FR-003)."""
    user = User(login_name="chef", display_name="Chef", password_hash=hash_password("kitchen-demo-password"))
    session.add(user)
    session.commit()
    return user


def _item(session: Session, name: str, unit: str = "kg", balance: int = 0) -> Ingredient:
    """An ingredient with its 1:1 balance row seeded at `balance` minor units."""
    item = Ingredient(name=name, unit_of_measure=unit, min_stock_quantity=0)
    item.stock = IngredientStock(quantity=balance)
    session.add(item)
    session.commit()
    return item


def _balance(session: Session, item: Ingredient) -> int:
    return session.get(IngredientStock, item.id).quantity


def _movements(session: Session, item: Ingredient) -> list[StockMovement]:
    return list(
        session.scalars(
            select(StockMovement).where(StockMovement.ingredient_id == item.id).order_by(StockMovement.id)
        )
    )


def _prices(session: Session, item: Ingredient) -> list[IngredientPrice]:
    return list(
        session.scalars(
            select(IngredientPrice).where(IngredientPrice.ingredient_id == item.id).order_by(IngredientPrice.id)
        )
    )


def _code(exc: BaseException) -> str | None:
    """The contract code a refused mutation must carry.

    The service may raise a domain error (`.code`) or an `HTTPException` whose
    `detail` is the contract's inner `{"code", "message", "details"}` object; the
    assertion is on the code either way.
    """
    code = getattr(exc, "code", None)
    detail = getattr(exc, "detail", None)
    if code is None and isinstance(detail, dict):
        code = detail.get("code")
    return code


# --- INV-4: the balance check runs before anything is written -----------------


def test_a_receipt_writes_one_movement_and_raises_the_balance(session, chef):
    flour = _item(session, "Flour", balance=5 * MINOR)

    movement = apply_movement(
        session, flour.id, MovementType.RECEIPT, 10 * MINOR, user_id=chef.id, unit_cost_cents=60, source_ref="Mills Co."
    )

    assert movement.type == MovementType.RECEIPT
    assert movement.quantity_signed == 10 * MINOR
    assert movement.price_unknown is False
    assert _balance(session, flour) == 15 * MINOR
    movements = _movements(session, flour)
    assert len(movements) == 1 and movements[0].id == movement.id


def test_a_movement_that_would_make_the_balance_negative_is_refused(session, chef):
    """research R5: `balance + delta >= 0` is checked before the commit; "stock can
    never display negative quantities" (spec.md, INV-4)."""
    butter = _item(session, "Butter", balance=1 * MINOR)

    with pytest.raises(Exception) as raised:
        apply_movement(session, butter.id, MovementType.WASTE, -2 * MINOR, user_id=chef.id, source_ref="expired")

    # contracts/http-api.md pins the code for production shortfalls
    # (INSUFFICIENT_STOCK) but not for waste, so either refusal code is acceptable
    # as long as nothing was written.
    assert _code(raised.value) in {"VALIDATION_ERROR", "INSUFFICIENT_STOCK"}, f"got {_code(raised.value)!r}"
    assert _balance(session, butter) == 1 * MINOR, "a refused movement must not touch the balance"
    assert _movements(session, butter) == [], "a refused movement must not leave a row"


# --- INV-1: the movement and the balance commit together -----------------------


def test_the_balance_equals_the_sum_of_movements_after_every_mutation(session, chef):
    """INV-1: `IngredientStock.quantity` "equals the sum of signed quantities across
    that ingredient's StockMovement rows"."""
    milk = _item(session, "Milk", unit="L")
    apply_movement(session, milk.id, MovementType.RECEIPT, 4_000, user_id=chef.id, unit_cost_cents=90)
    apply_movement(session, milk.id, MovementType.WASTE, -1_000, user_id=chef.id, source_ref="spilled")
    apply_movement(session, milk.id, MovementType.CORRECTION, 500, user_id=chef.id, source_ref="count error")

    movements = _movements(session, milk)
    assert len(movements) == 3
    assert _balance(session, milk) == sum(m.quantity_signed for m in movements) == 3_500


def test_a_refused_mutation_writes_neither_the_movement_nor_the_balance(session, chef):
    """INV-1 atomicity: the two writes are one transaction, so a rejected one is a
    zero state change (contracts/http-api.md conformance #3)."""
    sugar = _item(session, "Sugar", balance=1_000)
    apply_movement(session, sugar.id, MovementType.RECEIPT, 500, user_id=chef.id, unit_cost_cents=80)
    before = _balance(session, sugar)

    with pytest.raises(Exception) as raised:
        apply_movement(session, sugar.id, MovementType.CORRECTION, -2_000, user_id=chef.id, source_ref="miscount")

    assert _code(raised.value) == "VALIDATION_ERROR", f"got {_code(raised.value)!r}"
    assert _balance(session, sugar) == before
    assert len(_movements(session, sugar)) == 1, "only the accepted receipt survives the rollback"


# --- first price capture (INV-2, INV-5, FR-014) ---------------------------------


def test_the_first_receipt_records_the_ingredient_price(session, chef):
    """data-model.md: "the first receipt of an ingredient that has no price row yet
    records its first `IngredientPrice` row from the receipt's `unit_cost`", so the
    ingredient is immediately usable in a recipe (FR-014, SC-004)."""
    flour = _item(session, "Flour")

    movement = apply_movement(session, flour.id, MovementType.RECEIPT, 10 * MINOR, user_id=chef.id, unit_cost_cents=60)

    prices = _prices(session, flour)
    assert len(prices) == 1, "the receipt creates exactly one price row"
    assert prices[0].unit_cost_cents == 60
    assert movement.unit_cost_cents == 60, "the movement snapshots the price it created (INV-5)"
    assert movement.price_unknown is False


def test_a_receipt_at_the_same_cost_appends_no_price_row(session, chef):
    """data-model.md: "Later receipts only append price rows when the cost differs"."""
    flour = _item(session, "Flour")
    first = apply_movement(session, flour.id, MovementType.RECEIPT, 10 * MINOR, user_id=chef.id, unit_cost_cents=60)
    second = apply_movement(session, flour.id, MovementType.RECEIPT, 5 * MINOR, user_id=chef.id, unit_cost_cents=60)

    assert [price.unit_cost_cents for price in _prices(session, flour)] == [60]
    assert first.unit_cost_cents == second.unit_cost_cents == 60
    assert _balance(session, flour) == 15 * MINOR


def test_a_receipt_at_a_different_cost_appends_a_row_and_keeps_the_old_snapshot(session, chef):
    flour = _item(session, "Flour")
    first = apply_movement(session, flour.id, MovementType.RECEIPT, 10 * MINOR, user_id=chef.id, unit_cost_cents=60)
    second = apply_movement(session, flour.id, MovementType.RECEIPT, 2 * MINOR, user_id=chef.id, unit_cost_cents=75)

    assert [price.unit_cost_cents for price in _prices(session, flour)] == [60, 75], "prices are append-only (INV-2)"
    assert second.unit_cost_cents == 75, "the new receipt snapshots the cost it brought"
    assert first.unit_cost_cents == 60, "the earlier row keeps its entry-time snapshot (INV-5)"


def test_a_waste_snapshots_the_price_in_force(session, chef):
    """INV-5: `unit_cost_cents` is "the price in force at entry time", so a later
    price change cannot rewrite this row (research R4)."""
    # Butter starts empty so its whole balance is movements (INV-1): 2.000 received, 0.500 wasted.
    butter = _item(session, "Butter")
    apply_movement(session, butter.id, MovementType.RECEIPT, 2 * MINOR, user_id=chef.id, unit_cost_cents=500)

    waste = apply_movement(session, butter.id, MovementType.WASTE, -MINOR // 2, user_id=chef.id, source_ref="expired")

    assert waste.unit_cost_cents == 500
    assert waste.price_unknown is False
    assert _balance(session, butter) == 3 * MINOR // 2


def test_waste_on_an_unpriced_ingredient_is_recorded_as_price_unknown(session, chef):
    """data-model.md: `price_unknown` is "true when no `IngredientPrice` row existed
    for the ingredient at entry time (possible only for waste/correction — recipe
    lines are blocked by FR-014)", and summaries "report these rows as unpriced
    rather than as a 0 value"."""
    vanilla = _item(session, "Vanilla pod", unit="pieces", balance=12)

    movement = apply_movement(session, vanilla.id, MovementType.WASTE, -3, user_id=chef.id, source_ref="dried out")

    assert movement.price_unknown is True
    assert movement.unit_cost_cents == 0, "0 is allowed only with price_unknown (T011 CHECK)"
    assert _prices(session, vanilla) == [], "only a receipt captures a price (INV-2, FR-014)"
    assert _balance(session, vanilla) == 9


# --- corrections (INV-4, contracts conformance #5) -----------------------------


def test_a_negative_correction_succeeds_down_to_zero(session, chef):
    """contracts/http-api.md: `delta` "MAY be negative, but the resulting balance
    MUST stay >= 0"."""
    flour = _item(session, "Flour", balance=250_000)

    movement = apply_movement(
        session, flour.id, MovementType.CORRECTION, -250_000, user_id=chef.id, source_ref="count error"
    )

    assert movement.type == MovementType.CORRECTION
    assert movement.quantity_signed == -250_000
    assert _balance(session, flour) == 0
    movements = _movements(session, flour)
    assert len(movements) == 1, "the correction is the only movement"
    # INV-1 with a seeded opening balance: quantity == initial + Σ quantity_signed.
    assert 250_000 + sum(m.quantity_signed for m in movements) == _balance(session, flour)


def test_a_negative_correction_that_would_go_below_zero_is_a_validation_error(session, chef):
    flour = _item(session, "Flour", balance=250_000)

    with pytest.raises(Exception) as raised:
        apply_movement(session, flour.id, MovementType.CORRECTION, -250_001, user_id=chef.id, source_ref="miscount")

    assert _code(raised.value) == "VALIDATION_ERROR", f"got {_code(raised.value)!r}"
    assert _balance(session, flour) == 250_000
    assert _movements(session, flour) == []


# --- waste needs a reason (§StockMovement) -------------------------------------


@pytest.mark.parametrize("reason", [None, "", "   "])
def test_waste_without_a_reason_is_refused(session, chef, reason):
    """data-model.md: `WASTE` is "(-, reason required: e.g. expired/spilled)"; the
    reason is the movement's `source_ref`."""
    butter = _item(session, "Butter", balance=2 * MINOR)

    with pytest.raises(Exception) as raised:
        apply_movement(session, butter.id, MovementType.WASTE, -MINOR // 2, user_id=chef.id, source_ref=reason)

    assert _code(raised.value) == "VALIDATION_ERROR", f"got {_code(raised.value)!r}"
    assert _balance(session, butter) == 2 * MINOR
    assert _movements(session, butter) == [], "a refused waste leaves no movement row"
