"""The one stock mutation path (research R5; INV-1, INV-4, INV-5), plus the balance
and ledger reads the API and the stock page share (`ingredient_row`, `movement_row`
are the only places a stock figure is turned into text).

`apply_movement` is the only code allowed to change an `IngredientStock`
quantity, and every call runs in one transaction that writes the `StockMovement`
row and the balance together: either both land or neither does (INV-1). The test
`balance + delta >= 0` is part of the balance UPDATE itself, so it is evaluated
under the write lock rather than against a value read earlier (INV-4, spec.md
"stock can never display negative quantities"). `app.db.begin_immediate` takes
that lock at `BEGIN`, so a second mutation waits (up to `busy_timeout`) instead
of racing with this one; called inside a transaction the caller already opened
(T035's production entry + its movements), `apply_movement` joins it and the
caller commits.

Two rules the caller cannot get around:

* the sign is decided by the movement type — a receipt adds, a production
  deduction or a waste subtracts, a correction goes either way but never to zero;
* the movement snapshots the `unit_cost_cents` in force at entry time (INV-5),
  and a receipt with a new cost appends the price row that makes it the price in
  force (FR-014: "the first receipt … records its first `IngredientPrice` row",
  "later receipts only append price rows when the cost differs"). No other
  movement type may set a price.

`price_unknown` is `true` whenever the snapshot is 0 — either because no
`IngredientPrice` row existed yet (waste/correction of an item nobody has bought
yet; recipe lines are blocked by FR-014) or because the recorded cost is 0, since
data-model.md/T011's CHECK forbids a movement booked at 0 without that flag.
"""

from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db import begin_immediate
from app.errors import (
    INSUFFICIENT_STOCK,
    MISSING_PRICE,
    NOT_FOUND,
    VALIDATION_ERROR,
    DomainError,
)
from app.models import utc_now
from app.models.ingredient import Ingredient, IngredientPrice, IngredientStock
from app.models.movement import MovementType, StockMovement
from app.models.user import User
from app.times import format_timestamp
from app.units import format_cents, format_quantity

# The sign each type is allowed to carry (§StockMovement, data-model.md).
ALLOWED_SIGNS = {
    MovementType.RECEIPT: "positive",
    MovementType.PRODUCTION_USAGE: "negative",
    MovementType.WASTE: "negative",
    MovementType.CORRECTION: "non-zero",
}
# A shortfall on a correction is a bad request (conformance #5); on a deduction
# it is a stock conflict (contracts/http-api.md: waste "blocks on shortage per INV-4").
SHORTAGE_CODE = {MovementType.CORRECTION: VALIDATION_ERROR}
# "Quantity falls below its minimum level" (FR-004), in SQL: the API filter and the
# stock page both read this one expression, so the two cannot disagree.
BELOW_MINIMUM = IngredientStock.quantity < Ingredient.min_stock_quantity


def ingredient_row(ingredient: Ingredient, quantity: int) -> dict[str, object]:
    """One ingredient in the contract's shape, in the contract's key order.

    Shared by `api/ingredients.py` and `ui/stock.py` (T023): the JSON response and
    the rendered page print the same figures from the same code, so a balance can
    never read differently on the two (SC-001, SC-002).
    """
    return {
        "id": ingredient.id,
        "name": ingredient.name,
        "unit_of_measure": ingredient.unit_of_measure,
        "quantity": format_quantity(quantity, ingredient.unit_of_measure),
        "min_stock_quantity": format_quantity(ingredient.min_stock_quantity, ingredient.unit_of_measure),
        "is_low_stock": quantity < ingredient.min_stock_quantity,  # FR-004: "falls below"
    }


def list_stock(session: Session, *, low_stock: str = "all") -> list[dict[str, object]]:
    """Every ingredient with its materialized balance, ordered by name.

    The `low_stock` filter (`"true"`, `"false"`, `"all"`) is applied by the query,
    never by the caller: neither an API client nor a template has to compare a
    quantity with a minimum (FR-004, SC-001).
    """
    query = select(Ingredient, IngredientStock.quantity).join(
        IngredientStock, IngredientStock.ingredient_id == Ingredient.id
    )
    if low_stock == "true":
        query = query.where(BELOW_MINIMUM)
    elif low_stock == "false":
        query = query.where(~BELOW_MINIMUM)
    return [
        ingredient_row(ingredient, quantity)
        for ingredient, quantity in session.execute(query.order_by(Ingredient.name)).all()
    ]


def movement_row(movement: StockMovement) -> dict[str, object]:
    """One movement in the contract's shape, in the contract's key order (FR-005).

    Shared by the three movement POST routes, the history endpoint and the stock
    page (T024): the row that was written, the row the API returns and the row the
    screen prints are built by this one function, so the ledger can never read two
    different ways (FR-003: history is never silently rewritten).
    """
    return {
        "id": movement.id,
        "type": movement.type.name,
        "quantity_signed": format_quantity(movement.quantity_signed, movement.ingredient.unit_of_measure),
        "unit_cost": format_cents(movement.unit_cost_cents),
        "user": {
            "id": movement.user.id,
            "login_name": movement.user.login_name,
            "display_name": movement.user.display_name,
        },
        "created_at": format_timestamp(movement.created_at),  # stored naive UTC, rendered with an offset
        "source_ref": movement.source_ref,
        "price_unknown": movement.price_unknown,
    }


def _movement_type(value: object) -> MovementType:
    if isinstance(value, MovementType):
        return value
    try:
        return MovementType(value)
    except ValueError:
        names = ", ".join(member.name for member in MovementType)
        raise DomainError(VALIDATION_ERROR, f"unknown movement type {value!r}; expected one of {names}") from None


def _minor_int(name: str, value: object) -> int:
    """Quantities are integer minor units (research R3); a float or a bool is not one."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise DomainError(
            VALIDATION_ERROR, f"{name} must be an integer in minor units, got {type(value).__name__} ({value!r})"
        )
    return value


def price_in_force(session: Session, ingredient_id: int, at: datetime) -> int | None:
    """The `unit_cost_cents` effective at `at`: the greatest `effective_from` at or before it (INV-5).

    `None` means no price row exists at all. The recipe service reads the same rule
    (requirements cost, FR-014), so a projection and the deduction it predicts cannot
    price the same line differently.
    """
    return session.scalar(
        select(IngredientPrice.unit_cost_cents)
        .where(IngredientPrice.ingredient_id == ingredient_id, IngredientPrice.effective_from <= at)
        .order_by(IngredientPrice.effective_from.desc(), IngredientPrice.id.desc())
        .limit(1)
    )


def apply_movement(
    session: Session,
    ingredient_id: int,
    movement_type: MovementType | str,
    delta: int,
    *,
    user_id: int,
    unit_cost_cents: int | None = None,
    source_ref: str | None = None,
) -> StockMovement:
    """Apply one stock change atomically, or refuse it with a contract error.

    `delta` is the signed change in the ingredient's minor units and is stored as
    `quantity_signed`. A refusal raises `DomainError` and rolls the transaction
    back: no movement row, no balance change, no price row.

    Returns the `StockMovement` (with its `id`), carrying the entry-time cost
    snapshot and the `price_unknown` flag. When this call opened the transaction
    it commits it; when the caller already had one open, the caller commits.
    """
    type_ = _movement_type(movement_type)
    delta = _minor_int("delta", delta)
    reason = source_ref.strip() if isinstance(source_ref, str) else None

    with begin_immediate(session):
        ingredient = session.get(Ingredient, ingredient_id)
        if ingredient is None:
            raise DomainError(NOT_FOUND, f"ingredient {ingredient_id} does not exist")
        if session.get(User, user_id) is None:
            raise DomainError(VALIDATION_ERROR, f"user {user_id} does not exist; every movement must be attributed (FR-003)")

        if session.get(IngredientStock, ingredient_id) is None:
            # 1:1 with `ingredient`, created with it; without it there is no balance row to update.
            raise DomainError(NOT_FOUND, f"ingredient {ingredient_id} has no stock balance row")

        sign = ALLOWED_SIGNS[type_]
        if sign == "positive" and delta <= 0:
            raise DomainError(VALIDATION_ERROR, f"a {type_.name} must add quantity, got {delta}")
        if sign == "negative" and delta >= 0:
            raise DomainError(VALIDATION_ERROR, f"a {type_.name} must subtract quantity, got {delta}")
        if sign == "non-zero" and delta == 0:
            raise DomainError(VALIDATION_ERROR, "a correction must change the balance, got 0")

        if type_ is MovementType.WASTE and not reason:
            raise DomainError(VALIDATION_ERROR, "a waste movement needs a reason (e.g. expired, spilled)")

        # INV-4: the `>= 0` test is part of the UPDATE itself, so the balance is read
        # and written in one statement under the write lock — no stale read from a
        # deferred transaction can let a negative balance through. SQLite's
        # `quantity >= 0` CHECK (T010) is the second line of defence.
        updated = session.execute(
            update(IngredientStock)
            .where(IngredientStock.ingredient_id == ingredient_id, IngredientStock.quantity + delta >= 0)
            .values(quantity=IngredientStock.quantity + delta)
        )
        if updated.rowcount == 0:
            available = session.scalar(
                select(IngredientStock.quantity).where(IngredientStock.ingredient_id == ingredient_id)
            )
            raise DomainError(
                SHORTAGE_CODE.get(type_, INSUFFICIENT_STOCK),
                f"cannot {type_.name.lower()} {ingredient.name}: it has {available} "
                f"{ingredient.unit_of_measure} minor units and this movement needs {-delta}",
                [f"available: {available}", f"requested: {-delta}", f"resulting balance: {available + delta}"],
            )

        # INV-5: snapshot the price in force at entry time; only a receipt may change it (INV-2, FR-014).
        entry_time = utc_now()
        current_cost = price_in_force(session, ingredient_id, entry_time)
        if type_ is MovementType.RECEIPT:
            if unit_cost_cents is None:
                raise DomainError(VALIDATION_ERROR, "a receipt must state unit_cost_cents")
            if isinstance(unit_cost_cents, bool) or not isinstance(unit_cost_cents, int) or unit_cost_cents < 0:
                raise DomainError(VALIDATION_ERROR, f"unit_cost_cents must be a non-negative integer, got {unit_cost_cents!r}")
            snapshot = unit_cost_cents
            if snapshot != current_cost:
                session.add(IngredientPrice(ingredient_id=ingredient_id, unit_cost_cents=snapshot, effective_from=entry_time))
        else:
            if unit_cost_cents is not None:
                raise DomainError(VALIDATION_ERROR, f"unit_cost_cents is only taken from a receipt; a {type_.name} snapshots the price in force")
            if current_cost is None:
                if type_ is MovementType.PRODUCTION_USAGE:
                    raise DomainError(
                        MISSING_PRICE,
                        f"{ingredient.name} has no recorded price, so production cannot cost this line (FR-014)",
                    )
                snapshot = 0
            else:
                snapshot = current_cost

        movement = StockMovement(
            ingredient_id=ingredient_id,
            type=type_,
            quantity_signed=delta,
            unit_cost_cents=snapshot,
            price_unknown=snapshot == 0,
            user_id=user_id,
            created_at=entry_time,
            source_ref=reason,
        )
        session.add(movement)
        session.flush()
        return movement
