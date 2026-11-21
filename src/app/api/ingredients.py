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

Movement endpoints (`receipts`, `waste`, `corrections`) are mounted on this same
router and all go through the one mutation path, `app.services.stock.apply_movement`
(T019): no route writes a balance or a movement row by hand (INV-1), so a rejected
movement leaves both the stock and the ledger untouched. `GET /{id}/movements`
(T022) shares the row renderer below, so the same movement reads the same way in
the POST response and in the history.
"""

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, StrictStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.auth import current_user, get_session
from app.db import begin_immediate
from app.errors import NOT_FOUND, VALIDATION_ERROR, DomainError
from app.models import Ingredient, IngredientStock, MovementType, StockMovement, User
from app.services.stock import apply_movement
from app.times import format_timestamp
from app.units import (
    UNIT_SCALE,
    format_cents,
    format_quantity,
    quantity_step,
    to_cents,
    to_minor,
)

# The three filter values the contract admits (contracts/http-api.md).
LOW_STOCK_FILTERS = ("true", "false", "all")
# A page of history. `limit` is a page size, never a truncation: with no `limit`
# the history comes back whole, so FR-005's "complete history … whose sum
# reconciles exactly with the current quantity" holds for the plain request too.
MAX_MOVEMENT_LIMIT = 200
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


class ReceiptPayload(BaseModel):
    """`{quantity, unit_cost, supplier?}` (FR-002): the delivery in, at its cost."""

    model_config = ConfigDict(extra="allow")

    quantity: StrictStr
    unit_cost: StrictStr
    supplier: StrictStr | None = None


class WastePayload(BaseModel):
    """`{quantity, reason}` (FR-003): a loss, with the reason the cook has to give."""

    model_config = ConfigDict(extra="allow")

    quantity: StrictStr
    reason: StrictStr | None = None


class CorrectionPayload(BaseModel):
    """`{delta, reason?}`: a signed adjustment; `delta` may be negative (conformance #5)."""

    model_config = ConfigDict(extra="allow")

    delta: StrictStr
    reason: StrictStr | None = None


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


def _movement_row(movement: StockMovement) -> dict[str, object]:
    """One movement in the contract's shape, in the contract's key order (FR-005).

    Used by every movement route: the POST that recorded it and the history that
    lists it render the identical row, so the ledger cannot read two different
    ways depending on which endpoint the client hit.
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


def _reject_movement_fields(extra: dict[str, object], allowed: tuple[str, ...], endpoint: str) -> None:
    """Name every field a movement payload sent that the contract does not define."""
    if not extra:
        return
    sent = ", ".join(sorted(extra))
    raise DomainError(
        VALIDATION_ERROR,
        f"{endpoint} accepts only {', '.join(allowed)}; {sent} is not a field of this request",
        [f"sent: {sent}"],
    )


def _note(raw: str | None) -> str | None:
    """A supplier or reason as stored text: a blank note is no note, not an empty string."""
    stripped = raw.strip() if raw else ""
    return stripped or None


def _history_cursor(raw: str) -> int:
    """The `before` cursor as a movement id: a plain integer, not a timestamp."""
    try:
        cursor = int(raw)
    except ValueError:
        raise DomainError(
            VALIDATION_ERROR,
            f"before={raw!r} is not a movement id: the cursor is the id of the last movement you have seen",
        ) from None
    if cursor <= 0:
        raise DomainError(VALIDATION_ERROR, f"before={raw!r} must be a movement id greater than 0")
    return cursor


def _history_limit(raw: str) -> int:
    """`limit` as a page size, bounded so one request cannot pull the whole ledger."""
    try:
        limit = int(raw)
    except ValueError:
        raise DomainError(VALIDATION_ERROR, f"limit={raw!r} is not a number") from None
    if not 1 <= limit <= MAX_MOVEMENT_LIMIT:
        raise DomainError(
            VALIDATION_ERROR,
            f"limit={raw!r} is out of range: use 1 to {MAX_MOVEMENT_LIMIT}, or omit limit for the full history",
        )
    return limit


def _positive_quantity(raw: str, unit: str, field: str) -> int:
    """A movement quantity: a valid amount, and not zero — a zero movement is not a movement."""
    minor = _minor_quantity(raw, unit, field)
    if minor <= 0:
        raise DomainError(VALIDATION_ERROR, f"{field} {raw!r} must be greater than 0")
    return minor


def create_ingredients_router() -> APIRouter:
    """`/api/ingredients` list, create, edit, the three movement routes (T021), and the history read (T022)."""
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

    # --- movements: the only way the balance changes (FR-002, FR-003) ---------

    @router.post("/{ingredient_id}/receipts", status_code=201)
    def record_receipt(
        ingredient_id: int,
        payload: ReceiptPayload,
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[User, Depends(current_user)],
    ) -> dict[str, object]:
        """Book a delivery in: `quantity > 0`, `unit_cost >= 0` (FR-002).

        A receipt is the only movement that can carry a cost: if the ingredient
        has no price row yet this becomes its first `IngredientPrice`, and a
        different cost appends a new one (FR-014, INV-2). `supplier` is stored as
        the movement's `source_ref`, so the history says where the stock came from.
        """
        _reject_movement_fields(payload.model_extra or {}, ("quantity", "unit_cost", "supplier"), "a receipt")
        with begin_immediate(session):
            ingredient = session.get(Ingredient, ingredient_id)
            if ingredient is None:
                raise DomainError(NOT_FOUND, f"ingredient {ingredient_id} does not exist")

            quantity = _positive_quantity(payload.quantity, ingredient.unit_of_measure, "quantity")
            try:
                unit_cost = to_cents(payload.unit_cost)
            except (ValueError, TypeError) as exc:
                raise DomainError(
                    VALIDATION_ERROR, f"unit_cost {payload.unit_cost!r} is not a valid money amount: {exc}"
                ) from None

            movement = apply_movement(
                session,
                ingredient_id,
                MovementType.RECEIPT,
                quantity,
                user_id=user.id,
                unit_cost_cents=unit_cost,
                source_ref=_note(payload.supplier),
            )
            return _movement_row(movement)

    @router.post("/{ingredient_id}/waste", status_code=201)
    def record_waste(
        ingredient_id: int,
        payload: WastePayload,
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[User, Depends(current_user)],
    ) -> dict[str, object]:
        """Book a loss with a reason (FR-003): the sign is the type's, never the caller's.

        A shortage is refused, not clamped (INV-4), and `apply_movement` requires a
        non-empty reason, which is also the `WASTE` CHECK's rule (T011).
        """
        _reject_movement_fields(payload.model_extra or {}, ("quantity", "reason"), "a waste movement")
        with begin_immediate(session):
            ingredient = session.get(Ingredient, ingredient_id)
            if ingredient is None:
                raise DomainError(NOT_FOUND, f"ingredient {ingredient_id} does not exist")

            quantity = _positive_quantity(payload.quantity, ingredient.unit_of_measure, "quantity")
            movement = apply_movement(
                session,
                ingredient_id,
                MovementType.WASTE,
                -quantity,
                user_id=user.id,
                source_ref=_note(payload.reason),
            )
            return _movement_row(movement)

    @router.post("/{ingredient_id}/corrections", status_code=201)
    def record_correction(
        ingredient_id: int,
        payload: CorrectionPayload,
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[User, Depends(current_user)],
    ) -> dict[str, object]:
        """Adjust the ledger by a signed `delta`, either direction (FR-003, conformance #5).

        A correction may not take the balance below zero: `apply_movement` answers
        that with `VALIDATION_ERROR`, not with a 409, because the request itself is
        the mistake rather than the stock being genuinely short.
        """
        _reject_movement_fields(payload.model_extra or {}, ("delta", "reason"), "a correction")
        with begin_immediate(session):
            ingredient = session.get(Ingredient, ingredient_id)
            if ingredient is None:
                raise DomainError(NOT_FOUND, f"ingredient {ingredient_id} does not exist")

            delta = _minor_quantity(payload.delta, ingredient.unit_of_measure, "delta")
            movement = apply_movement(
                session,
                ingredient_id,
                MovementType.CORRECTION,
                delta,
                user_id=user.id,
                source_ref=payload.reason.strip() if payload.reason else None,
            )
            return _movement_row(movement)

    # --- the history behind a balance (FR-005) --------------------------------

    @router.get("/{ingredient_id}/movements")
    def movement_history(
        ingredient_id: int,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[object, Depends(current_user)],
        before: Annotated[str | None, Query(description="movement id: return only movements older than this one")] = None,
        limit: Annotated[str | None, Query(description=f"page size, 1-{MAX_MOVEMENT_LIMIT}; omitted means the whole history")] = None,
    ) -> list[dict[str, object]]:
        """Newest-first ledger rows for one ingredient (FR-005, conformance #2).

        `id` is the rowid, so `ORDER BY id DESC` is the history order data-model.md
        asks for and `before=<id>` is the cursor: pass the id of the last row you
        saw to get the next page. Walking every page back to the beginning returns
        the complete history, which is exactly what makes
        `quantity == initial + Σ quantity_signed` hold for the client.

        The rows are rendered by the same `_movement_row` the POST routes use, so
        the history cannot disagree with the entry that created it.
        """
        cursor = _history_cursor(before) if before is not None else None
        page = _history_limit(limit) if limit is not None else None

        # Read in the ingredient first: an unknown id is a 404, not an empty list.
        if session.get(Ingredient, ingredient_id) is None:
            raise DomainError(NOT_FOUND, f"ingredient {ingredient_id} does not exist")

        query = (
            select(StockMovement)
            .options(joinedload(StockMovement.ingredient), joinedload(StockMovement.user))
            .where(StockMovement.ingredient_id == ingredient_id)
            .order_by(StockMovement.id.desc())
        )
        if cursor is not None:
            query = query.where(StockMovement.id < cursor)
        if page is not None:
            query = query.limit(page)

        return [_movement_row(movement) for movement in session.execute(query).scalars()]

    return router
