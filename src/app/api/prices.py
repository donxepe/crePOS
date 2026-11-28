"""Effective-dated price history for one ingredient (T042; contracts/http-api.md §Prices; FR-009, INV-2).

`POST /api/ingredients/{id}/prices` appends one `IngredientPrice` row: prices are
effective-dated, never edited, never deleted (INV-2), so the history answers
"what did this cost at instant T" for every moment since the ingredient existed
(FR-009). `effective_from` defaults to now; an explicit one may backdate or
schedule a price, and the row is still just an append — nothing is rewritten.
`GET /api/ingredients/{id}/prices` returns the same rows newest-first, rendered
by the one `price_row` below, so a client reading the history sees exactly the
pair `{unit_cost, effective_from}` the contract defines and exactly what
`services/costing.py::price_at` will apply at any instant inside that history.

There is no PUT or DELETE here, and `services/stock.py::apply_movement` is the
only other writer of price rows (a first receipt becomes the first price,
FR-014): append-only is structural, not a convention. Money is validated before
any row is touched — a refused POST (bad id, bad amount, unknown field) leaves
the price history exactly as it was (conformance #3).
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, StrictStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.parsing import parse_money
from app.auth import current_user, get_session
from app.db import begin_immediate
from app.errors import NOT_FOUND, VALIDATION_ERROR, DomainError
from app.models import utc_now
from app.models.ingredient import Ingredient, IngredientPrice
from app.times import format_timestamp
from app.units import format_cents


class PriceCreate(BaseModel):
    """`{unit_cost, effective_from?}` (FR-009); anything else is refused by name."""

    model_config = ConfigDict(extra="allow")

    unit_cost: StrictStr
    effective_from: StrictStr | None = None


def _reject_extra_fields(extra: dict[str, object] | None) -> None:
    """Name every field the payload sent that a price row does not carry."""
    if extra:
        raise DomainError(
            VALIDATION_ERROR,
            "a price row carries unit_cost and effective_from only",
            [f"sent: {', '.join(sorted(extra))}"],
        )


def _effective_from(raw: str) -> datetime:
    """`effective_from` as a naive-UTC datetime, the shape the column stores.

    A value with an offset is converted to UTC first, so "14:00 in +02:00" and
    "12:00Z" land on the same instant; a naive value — a bare date included — is
    already a UTC wall-clock time, exactly as `app.models.utc_now` writes rows,
    so it is stored unchanged rather than re-zoned through the machine's own
    timezone. Anything `fromisoformat` cannot read is refused with the shape a
    cook can copy.
    """
    try:
        value = datetime.fromisoformat(raw.strip())
    except ValueError:
        raise DomainError(
            VALIDATION_ERROR,
            f"effective_from={raw!r} is not a date or a datetime: use "
            f"effective_from=2026-11-22 or effective_from=2026-11-22T14:00:00+02:00",
        ) from None
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


def price_row(row: IngredientPrice) -> dict[str, object]:
    """One price row in the contract's shape: 2 dp money, ISO-8601 with offset."""
    return {"unit_cost": format_cents(row.unit_cost_cents), "effective_from": format_timestamp(row.effective_from)}


def create_prices_router() -> APIRouter:
    """`POST`/`GET /api/ingredients/{id}/prices` (contracts §Prices)."""
    router = APIRouter(prefix="/api/ingredients")

    @router.post("/{ingredient_id}/prices", status_code=201)
    def append_price(
        ingredient_id: int,
        payload: PriceCreate,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[object, Depends(current_user)],
    ) -> dict[str, object]:
        """Append one effective-dated price (FR-009, INV-2).

        `unit_cost >= 0` and cent-exact, or the request is refused before any row
        is written; `effective_from` defaults to the moment of the append. Two
        rows sharing an instant are legal — costing resolves the tie by write
        order (`price_at`'s `id desc`), so the later append wins.
        """
        _reject_extra_fields(payload.model_extra)
        if session.get(Ingredient, ingredient_id) is None:
            raise DomainError(NOT_FOUND, f"ingredient {ingredient_id} does not exist")

        unit_cost = parse_money(payload.unit_cost, "unit_cost")
        effective_from = _effective_from(payload.effective_from) if payload.effective_from is not None else utc_now()

        with begin_immediate(session):
            row = IngredientPrice(ingredient_id=ingredient_id, unit_cost_cents=unit_cost, effective_from=effective_from)
            session.add(row)
            session.flush()
            return price_row(row)

    @router.get("/{ingredient_id}/prices")
    def price_history(
        ingredient_id: int,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[object, Depends(current_user)],
    ) -> list[dict[str, object]]:
        """Every price row for one ingredient, newest-first (FR-009).

        `effective_from DESC, id DESC` mirrors `price_at`'s tie-break, so the
        first row of this list is always the price in force right now. An
        unknown ingredient is a 404, not an empty array.
        """
        if session.get(Ingredient, ingredient_id) is None:
            raise DomainError(NOT_FOUND, f"ingredient {ingredient_id} does not exist")

        rows = session.execute(
            select(IngredientPrice)
            .where(IngredientPrice.ingredient_id == ingredient_id)
            .order_by(IngredientPrice.effective_from.desc(), IngredientPrice.id.desc())
        ).scalars()
        return [price_row(row) for row in rows]

    return router
