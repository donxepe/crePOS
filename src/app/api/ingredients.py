"""Ingredient and stock-list endpoints (T020; contracts/http-api.md §Ingredients & stock).

`POST /api/ingredients` creates the ingredient **and its balance row at 0** — a
stock balance always exists, so every later balance is explained by movements
(INV-1) and nothing has to be special-cased as "no row yet".
`PATCH /api/ingredients/{id}` edits only `name` and `min_stock_quantity`:
`unit_of_measure` is fixed for the ingredient's lifetime (data-model.md: changing
it would invalidate the movement history), and the balance is movable only
through a receipt, waste or correction, never through a PATCH.
`GET /api/ingredients?low_stock=true|false|all` answers the contract shape
`{id, name, unit_of_measure, quantity, min_stock_quantity, is_low_stock}` and
computes `is_low_stock` from "quantity falls below its minimum level" in the
query itself (FR-004, SC-001): the caller never does the arithmetic, and the
filter never asks the client to compute or compare anything.

Rejected requests raise `DomainError` before any write, so a bad PATCH or a
duplicate name leaves no state behind (conformance #3); every quantity is
rendered as the contract's 3 dp decimal string, never a JSON number (research R3).

Movement endpoints (`receipts`, `waste`, `corrections`, `movements`) are mounted on
this same router by T021–T022.
"""

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, StrictStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import current_user, get_session
from app.db import begin_immediate
from app.errors import NOT_FOUND, VALIDATION_ERROR, DomainError
from app.models import Ingredient, IngredientStock
from app.units import UNIT_SCALE, format_quantity, quantity_step, to_minor

# The three filter values the contract admits (contracts/http-api.md).
LOW_STOCK_FILTERS = ("true", "false", "all")
EDITABLE_FIELDS = ("name", "min_stock_quantity")
SUPPORTED_UNITS = ", ".join(f"'{unit}'" for unit in sorted(UNIT_SCALE))


class IngredientCreate(BaseModel):
    """`{name, unit_of_measure, min_stock_quantity?}`; anything else is refused by name.

    `extra="allow"` on purpose: unknown keys are collected in `model_extra` so the
    rejection message can name the field the cook actually sent ("quantity is not
    editable here") instead of a generic Pydantic 422.
    """

    model_config = ConfigDict(extra="allow")

    name: StrictStr
    unit_of_measure: StrictStr
    min_stock_quantity: StrictStr | None = None


class IngredientPatch(BaseModel):
    """A subset of `{name, min_stock_quantity}`; `unit_of_measure` and `quantity` are rejected."""

    model_config = ConfigDict(extra="allow")

    name: StrictStr | None = None
    min_stock_quantity: StrictStr | None = None


def _reject_extra_fields(extra: dict[str, object], *, patch: bool) -> None:
    """Name every field the payload sent that this endpoint does not accept."""
    if not extra:
        return
    names = ", ".join(sorted(extra))
    if patch:
        message = (
            f"cannot change {names} on an ingredient: only {', '.join(EDITABLE_FIELDS)} are editable. "
            "unit_of_measure is fixed for the ingredient's lifetime, and the balance moves only "
            "through a receipt, waste or correction"
        )
    else:
        message = f"cannot set {names} when creating an ingredient: the balance starts at 0.000 and moves only through a movement"
    raise DomainError(VALIDATION_ERROR, message, [f"sent: {', '.join(sorted(extra))}"])


def _clean_name(raw: str) -> str:
    name = raw.strip()
    if not name:
        raise DomainError(VALIDATION_ERROR, "name must not be empty")
    return name


def _minor_quantity(raw: str, unit: str, field: str) -> int:
    """A contract decimal string -> integer minor units, or a `VALIDATION_ERROR` naming the field."""
    try:
        minor = to_minor(raw, unit)
    except (ValueError, TypeError) as exc:
        raise DomainError(VALIDATION_ERROR, f"{field} {raw!r} is not a valid quantity for {unit}: {exc}") from None
    step = quantity_step(unit)
    if minor % step:
        raise DomainError(
            VALIDATION_ERROR,
            f"{field} {raw!r} {unit} is finer than the kitchen can record: quantities are stored to 3 decimal places",
            [f"smallest step for {unit}: {Decimal(step) / Decimal(UNIT_SCALE[unit])} {unit}"],
        )
    return minor


def _shape(ingredient: Ingredient, quantity: int) -> dict[str, object]:
    """The contract's ingredient shape, in the contract's key order."""
    return {
        "id": ingredient.id,
        "name": ingredient.name,
        "unit_of_measure": ingredient.unit_of_measure,
        "quantity": format_quantity(quantity, ingredient.unit_of_measure),
        "min_stock_quantity": format_quantity(ingredient.min_stock_quantity, ingredient.unit_of_measure),
        "is_low_stock": quantity < ingredient.min_stock_quantity,  # FR-004: "falls below"
    }


def create_ingredients_router() -> APIRouter:
    """`/api/ingredients` list, create and edit; the movement routes join it in T021–T022."""
    router = APIRouter(prefix="/api/ingredients")

    @router.get("")
    def list_ingredients(
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[object, Depends(current_user)],
        low_stock: Annotated[str, Query(description="true, false or all (default: all)")] = "all",
    ) -> list[dict[str, object]]:
        filter_value = low_stock.strip().lower()
        if filter_value not in LOW_STOCK_FILTERS:
            raise DomainError(
                VALIDATION_ERROR,
                f"low_stock={low_stock!r} is not a filter: use low_stock=true, low_stock=false or low_stock=all",
            )

        # `is_low_stock` is decided here, in the query, so no client has to compare
        # quantity with the minimum (FR-004, SC-001).
        query = select(Ingredient, IngredientStock.quantity).join(
            IngredientStock, IngredientStock.ingredient_id == Ingredient.id
        )
        if filter_value == "true":
            query = query.where(IngredientStock.quantity < Ingredient.min_stock_quantity)
        elif filter_value == "false":
            query = query.where(IngredientStock.quantity >= Ingredient.min_stock_quantity)

        return [
            _shape(ingredient, quantity)
            for ingredient, quantity in session.execute(query.order_by(Ingredient.name)).all()
        ]

    @router.post("", status_code=201)
    def create_ingredient(
        payload: IngredientCreate,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[object, Depends(current_user)],
    ) -> dict[str, object]:
        _reject_extra_fields(payload.model_extra or {}, patch=False)
        name = _clean_name(payload.name)
        unit = payload.unit_of_measure
        if unit not in UNIT_SCALE:
            raise DomainError(
                VALIDATION_ERROR,
                f"unit_of_measure {unit!r} is not supported: use one of {SUPPORTED_UNITS}",
            )
        minimum = 0 if payload.min_stock_quantity is None else _minor_quantity(payload.min_stock_quantity, unit, "min_stock_quantity")
        if minimum < 0:
            raise DomainError(VALIDATION_ERROR, "min_stock_quantity must be >= 0")

        try:
            with begin_immediate(session):
                # Checked, not just relied on: the UNIQUE constraint on `name` would
                # otherwise surface as a 500.
                if session.scalar(select(Ingredient.id).where(Ingredient.name == name)) is not None:
                    raise DomainError(VALIDATION_ERROR, f"an ingredient named {name!r} already exists")
                ingredient = Ingredient(name=name, unit_of_measure=unit, min_stock_quantity=minimum)
                session.add(ingredient)
                session.flush()
                # The balance row is created with the ingredient: a new ingredient
                # starts at 0.000, so its history reconciles from the first movement.
                session.add(IngredientStock(ingredient_id=ingredient.id, quantity=0))
                return _shape(ingredient, 0)
        except IntegrityError:
            raise DomainError(VALIDATION_ERROR, f"an ingredient named {name!r} already exists") from None

    @router.patch("/{ingredient_id}")
    def patch_ingredient(
        ingredient_id: int,
        payload: IngredientPatch,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[object, Depends(current_user)],
    ) -> dict[str, object]:
        _reject_extra_fields(payload.model_extra or {}, patch=True)
        if payload.name is None and payload.min_stock_quantity is None:
            raise DomainError(
                VALIDATION_ERROR,
                "nothing to change: PATCH needs at least one of name or min_stock_quantity",
            )

        try:
            with begin_immediate(session):
                ingredient = session.get(Ingredient, ingredient_id)
                if ingredient is None:
                    raise DomainError(NOT_FOUND, f"ingredient {ingredient_id} does not exist")

                name = ingredient.name
                if payload.name is not None:
                    name = _clean_name(payload.name)
                    if name != ingredient.name and (
                        session.scalar(
                            select(Ingredient.id).where(Ingredient.name == name, Ingredient.id != ingredient_id)
                        )
                        is not None
                    ):
                        raise DomainError(VALIDATION_ERROR, f"another ingredient is already named {name!r}")

                minimum = ingredient.min_stock_quantity
                if payload.min_stock_quantity is not None:
                    minimum = _minor_quantity(
                        payload.min_stock_quantity, ingredient.unit_of_measure, "min_stock_quantity"
                    )
                    if minimum < 0:
                        raise DomainError(VALIDATION_ERROR, "min_stock_quantity must be >= 0")

                # The balance is read, never written: a PATCH is not a movement (INV-1).
                quantity = session.scalar(
                    select(IngredientStock.quantity).where(IngredientStock.ingredient_id == ingredient_id)
                ) or 0

                ingredient.name = name
                ingredient.min_stock_quantity = minimum
                return _shape(ingredient, quantity)
        except IntegrityError:
            # A name taken between the duplicate check and the commit is still a
            # bad request, not a server failure.
            raise DomainError(VALIDATION_ERROR, f"another ingredient is already named {name!r}") from None

    return router
