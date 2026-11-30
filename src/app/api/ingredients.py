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

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, StrictStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.api.parsing import parse_money, parse_quantity
from app.auth import current_user, get_session
from app.db import begin_immediate
from app.errors import NOT_FOUND, VALIDATION_ERROR, DomainError
from app.models import Ingredient, IngredientStock, MovementType, StockMovement, User
from app.services.stock import apply_movement, ingredient_row, list_stock, movement_row
from app.units import DISPLAY_UNITS, UNIT_SCALE, round_half_up

# The three filter values the contract admits (contracts/http-api.md).
LOW_STOCK_FILTERS = ("true", "false", "all")
# A page of history. `limit` is a page size, never a truncation: with no `limit`
# the history comes back whole, so FR-005's "complete history … whose sum
# reconciles exactly with the current quantity" holds for the plain request too.
MAX_MOVEMENT_LIMIT = 200
EDITABLE_FIELDS = ("name", "min_stock_quantity", "display_unit")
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
    """A subset of `{name, min_stock_quantity, display_unit}`; `unit_of_measure` and `quantity` are rejected."""

    model_config = ConfigDict(extra="allow")

    name: StrictStr | None = None
    min_stock_quantity: StrictStr | None = None
    display_unit: StrictStr | None = None


class ReceiptPayload(BaseModel):
    """`{quantity, total_cost | unit_cost, supplier?}` (FR-002): the delivery in, at its cost.

    A cook records what they paid for the whole delivery (`total_cost`); the unit
    cost the kitchen stores is derived from it (`total_cost ÷ quantity`, rounded
    half-up to a whole cent). `unit_cost` is still accepted for API clients that
    already price per unit. Exactly one of the two must be given.
    """

    model_config = ConfigDict(extra="allow")

    quantity: StrictStr
    unit_cost: StrictStr | None = None
    total_cost: StrictStr | None = None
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


def _clean_display_unit(base_unit: str, raw: str) -> str:
    """A display unit that is a sub-unit of the ingredient's fixed registered unit.

    The registered unit is immutable, so the display choice is constrained to the
    sub-units of that measure (`app.units.DISPLAY_UNITS`): a kg item may be shown
    in grams, never in litres. Setting it to the registered unit is the way to
    clear a preference back to the default.
    """
    display = raw.strip()
    if display not in DISPLAY_UNITS.get(base_unit, {}):
        supported = ", ".join(sorted(DISPLAY_UNITS.get(base_unit, {}))) or "(none)"
        raise DomainError(
            VALIDATION_ERROR,
            f"display_unit {raw!r} is not a display unit for an ingredient registered in {base_unit}: "
            f"use one of {supported}",
        )
    return display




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
    minor = parse_quantity(raw, unit, field)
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

        # `is_low_stock` is decided here, in the query and in the shared row builder
        # (`services/stock.py`), so no client has to compare quantity with the
        # minimum, and the stock page prints the identical figures (FR-004, SC-001).
        return list_stock(session, low_stock=filter_value)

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
        minimum = 0 if payload.min_stock_quantity is None else parse_quantity(payload.min_stock_quantity, unit, "min_stock_quantity")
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
                return ingredient_row(ingredient, 0)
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
        if payload.name is None and payload.min_stock_quantity is None and payload.display_unit is None:
            raise DomainError(
                VALIDATION_ERROR,
                "nothing to change: PATCH needs at least one of name, min_stock_quantity or display_unit",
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
                    minimum = parse_quantity(
                        payload.min_stock_quantity, ingredient.unit_of_measure, "min_stock_quantity"
                    )
                    if minimum < 0:
                        raise DomainError(VALIDATION_ERROR, "min_stock_quantity must be >= 0")

                display_unit = ingredient.display_unit
                if payload.display_unit is not None:
                    display_unit = _clean_display_unit(ingredient.unit_of_measure, payload.display_unit)

                # The balance is read, never written: a PATCH is not a movement (INV-1).
                quantity = session.scalar(
                    select(IngredientStock.quantity).where(IngredientStock.ingredient_id == ingredient_id)
                ) or 0

                ingredient.name = name
                ingredient.min_stock_quantity = minimum
                ingredient.display_unit = display_unit
                return ingredient_row(ingredient, quantity)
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
        """Book a delivery in: `quantity > 0`, and a cost of `>= 0` (FR-002).

        The cook normally sends `total_cost` — what they paid for the whole delivery —
        and the unit cost the kitchen stores is derived from it
        (`total_cost ÷ quantity`, half-up to a whole cent); `unit_cost` is still
        accepted for clients that price per unit. Exactly one of the two is required.

        A receipt is the only movement that can carry a cost: if the ingredient
        has no price row yet this becomes its first `IngredientPrice`, and a
        different cost appends a new one (FR-014, INV-2). `supplier` is stored as
        the movement's `source_ref`, so the history says where the stock came from.
        """
        _reject_movement_fields(
            payload.model_extra or {}, ("quantity", "unit_cost", "total_cost", "supplier"), "a receipt"
        )
        with begin_immediate(session):
            ingredient = session.get(Ingredient, ingredient_id)
            if ingredient is None:
                raise DomainError(NOT_FOUND, f"ingredient {ingredient_id} does not exist")

            quantity = _positive_quantity(payload.quantity, ingredient.unit_of_measure, "quantity")
            if payload.unit_cost is not None and payload.total_cost is not None:
                raise DomainError(
                    VALIDATION_ERROR,
                    "a receipt takes either total_cost (what you paid for the whole delivery) "
                    "or unit_cost (price per unit), not both",
                )
            if payload.unit_cost is None and payload.total_cost is None:
                raise DomainError(
                    VALIDATION_ERROR,
                    "a receipt needs a cost: send total_cost (the whole delivery's cost) "
                    "or unit_cost (price per unit)",
                )
            if payload.total_cost is not None:
                # unit cost (cents per registered unit) = total cents ÷ (quantity ÷ UNIT_SCALE),
                # i.e. total_cents × UNIT_SCALE ÷ quantity_minor, rounded half-up to a whole cent.
                total_cents = parse_money(payload.total_cost, "total_cost")
                unit_cost = round_half_up(total_cents * UNIT_SCALE[ingredient.unit_of_measure], quantity)
            else:
                unit_cost = parse_money(payload.unit_cost, "unit_cost")

            movement = apply_movement(
                session,
                ingredient_id,
                MovementType.RECEIPT,
                quantity,
                user_id=user.id,
                unit_cost_cents=unit_cost,
                source_ref=_note(payload.supplier),
            )
            return movement_row(movement)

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
            return movement_row(movement)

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

            delta = parse_quantity(payload.delta, ingredient.unit_of_measure, "delta")
            movement = apply_movement(
                session,
                ingredient_id,
                MovementType.CORRECTION,
                delta,
                user_id=user.id,
                source_ref=_note(payload.reason),
            )
            return movement_row(movement)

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

        The rows are rendered by the same `movement_row` the POST routes use, so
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

        return [movement_row(movement) for movement in session.execute(query).scalars()]

    return router
