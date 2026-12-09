"""The customization catalog: manager-gated create, edit, and soft-hide (task 2.1).

The catalog is the source of truth every dish references (design D1): these
endpoints manage the shared `modifier_group` / `modifier_option` rows themselves.
Everything here is manager territory (D5) — every endpoint carries `manager_only`,
comp's own gate, so a clerk never reaches a write.

Nothing is ever deleted (D4): hide sets `hidden`, the row stays, and the picker
(`services.recipes.recipe_toppings`) drops hidden groups and options — new orders
stop offering them while order lines that already selected them keep their
snapshots.

Edits are live: a dish references the group, not a copy, so a rename, a new delta,
or a new option reaches every referencing dish for new orders without any dish
edit (the spec: "every referencing dish offers the new option without further
edits"). Which dish references which group is task 2.2's join endpoint; this
module manages the catalog entries themselves.

Shapes follow the contract conventions: money renders as a 2 dp string,
quantities as 3 dp strings, every refusal is the error envelope, and consumption
rows go through the recipe save's own converter so one ingredient is never
accepted in two forms.
"""

from collections.abc import Mapping
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.recipes import _convert_modifier_rows
from app.auth import current_user, get_session
from app.db import begin_immediate
from app.errors import NOT_FOUND, VALIDATION_ERROR, DomainError
from app.models.modifier import ModifierGroup, ModifierOption, ModifierOptionIngredient
from app.models.user import User, UserRole
from app.units import format_cents, format_quantity

GROUP_FIELDS = ("name",)
OPTION_FIELDS = ("name", "price_delta_cents", "is_substitution", "ingredients")


class GroupSave(BaseModel):
    """A shared catalog group; `name` is its only field — create and rename share it."""

    model_config = ConfigDict(extra="allow")

    name: object | None = None


class OptionSave(BaseModel):
    """A catalog option. `price_delta_cents` is whole cents (a negative delta stays
    the payload's own); `is_substitution` marks a milk-style substitution (D6);
    `ingredients` are the consumption rows an order deducts when the option is
    picked, each `{ingredient_id, quantity_per_batch}`."""

    model_config = ConfigDict(extra="allow")

    name: object | None = None
    price_delta_cents: object | None = None
    is_substitution: object | None = None
    ingredients: object | None = None


def manager_refusal(user: User) -> DomainError:
    """The catalog is manager territory (D5): the refusal comp gives (D3), built in
    one place so the screen's own gate (shared-topping-catalog 5.1, `ui/catalog.py`)
    states exactly what the endpoints answer."""
    return DomainError(
        VALIDATION_ERROR,
        f"managing the customization catalog requires a manager — user {user.id} is a {user.role.value}",
    )


def manager_only(user: Annotated[User, Depends(current_user)]) -> User:
    """The catalog is manager territory (D5): comp's own gate, on every endpoint here.

    A clerk is refused before any write happens, with the refusal comp gives (D3)."""
    if user.role is not UserRole.MANAGER:
        raise manager_refusal(user)
    return user


def _reject_extra_fields(extra: Mapping[str, object] | None, *, endpoint: str, allowed: tuple[str, ...]) -> None:
    """Name every field this payload does not accept, instead of ignoring it."""
    if not extra:
        return
    sent = ", ".join(sorted(extra))
    raise DomainError(
        VALIDATION_ERROR,
        f"{endpoint} accepts only {', '.join(allowed)}; {sent} is not a field of this request",
        [f"sent: {sent}"],
    )


def _clean_name(raw: object, what: str) -> str:
    """A catalog name: a non-empty string, stripped — the recipe save's own rule."""
    if not isinstance(raw, str) or not raw.strip():
        raise DomainError(
            VALIDATION_ERROR, f"{what} must be a non-empty string, got {type(raw).__name__} ({raw!r})"
        )
    return raw.strip()


def _delta_cents(raw: object) -> int:
    """A price delta in whole cents; a float or a bool is the request's mistake, not
    something to round away (the recipe save's own rule)."""
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise DomainError(
            VALIDATION_ERROR,
            f"price_delta_cents must be a whole number of cents, got {type(raw).__name__} ({raw!r})",
        )
    return raw


def _is_substitution(raw: object) -> bool:
    """The milk marker (D6): absent means no; anything that is not a boolean is
    the request's mistake."""
    if raw is None:
        return False
    if not isinstance(raw, bool):
        raise DomainError(
            VALIDATION_ERROR, f"is_substitution must be a boolean, got {type(raw).__name__} ({raw!r})"
        )
    return raw


def _option_row(option: ModifierOption) -> dict[str, object]:
    """One catalog option as a client sees it: money and quantities in contract form."""
    return {
        "id": option.id,
        "name": option.name,
        "price_delta": format_cents(option.price_delta_cents),
        "is_substitution": option.is_substitution,
        "hidden": option.hidden,
        "ingredients": [
            {
                "ingredient_id": row.ingredient_id,
                "quantity": format_quantity(row.quantity_per_batch, row.ingredient.unit_of_measure),
            }
            for row in option.ingredients
        ],
    }


def _group_row(group: ModifierGroup) -> dict[str, object]:
    """One catalog group as a client sees it, its options included."""
    return {
        "id": group.id,
        "name": group.name,
        "hidden": group.hidden,
        "options": [_option_row(option) for option in group.options],
    }


def create_modifiers_router() -> APIRouter:
    router = APIRouter(prefix="/api/modifier-groups")

    @router.post("", status_code=201)
    def create_group(
        payload: GroupSave,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[User, Depends(manager_only)],
    ) -> dict[str, object]:
        """Create a shared catalog group (D1: global — no version anchor, so every
        dish that references it offers it). Group names are unique among catalog
        groups; a version snapshot's group of the same name is a different
        namespace and does not collide."""
        _reject_extra_fields(payload.model_extra, endpoint="creating a modifier group", allowed=GROUP_FIELDS)
        name = _clean_name(payload.name, "a modifier group name")
        with begin_immediate(session):
            if (
                session.scalar(
                    select(ModifierGroup.id).where(
                        ModifierGroup.name == name, ModifierGroup.recipe_version_id.is_(None)
                    )
                )
                is not None
            ):
                raise DomainError(VALIDATION_ERROR, f"a modifier group named {name!r} already exists")
            group = ModifierGroup(name=name)
            session.add(group)
            session.flush()
            return _group_row(group)

    @router.patch("/{group_id}")
    def rename_group(
        group_id: int,
        payload: GroupSave,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[User, Depends(manager_only)],
    ) -> dict[str, object]:
        """Rename a shared catalog group. Every referencing dish sees the new name
        for new orders — the catalog is the source of truth, not a copy per dish."""
        _reject_extra_fields(payload.model_extra, endpoint="renaming a modifier group", allowed=GROUP_FIELDS)
        if payload.name is None:
            raise DomainError(VALIDATION_ERROR, "renaming a modifier group needs a name")
        name = _clean_name(payload.name, "a modifier group name")
        with begin_immediate(session):
            group = session.get(ModifierGroup, group_id)
            if group is None:
                raise DomainError(NOT_FOUND, f"modifier group {group_id} does not exist")
            if name != group.name and (
                session.scalar(
                    select(ModifierGroup.id).where(
                        ModifierGroup.name == name,
                        ModifierGroup.recipe_version_id.is_(None),
                        ModifierGroup.id != group_id,
                    )
                )
                is not None
            ):
                raise DomainError(VALIDATION_ERROR, f"another modifier group is already named {name!r}")
            group.name = name
            return _group_row(group)

    @router.post("/{group_id}/hide")
    def hide_group(
        group_id: int,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[User, Depends(manager_only)],
    ) -> dict[str, object]:
        """Soft-hide a shared catalog group (D4): the row stays, the picker drops it.

        New orders stop offering the group on every referencing dish; order lines
        that already selected it keep their snapshots. Idempotent — hiding twice is
        still hidden."""
        with begin_immediate(session):
            group = session.get(ModifierGroup, group_id)
            if group is None:
                raise DomainError(NOT_FOUND, f"modifier group {group_id} does not exist")
            group.hidden = True
            return _group_row(group)

    @router.post("/{group_id}/options", status_code=201)
    def create_option(
        group_id: int,
        payload: OptionSave,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[User, Depends(manager_only)],
    ) -> dict[str, object]:
        """Add an option to a catalog group. Every referencing dish offers it for
        new orders without any dish edit. Option names are unique within the group;
        the UNIQUE index is the second line of defence against two concurrent
        creates of the same name."""
        _reject_extra_fields(payload.model_extra, endpoint="adding a modifier option", allowed=OPTION_FIELDS)
        name = _clean_name(payload.name, "a modifier option name")
        delta = _delta_cents(payload.price_delta_cents)
        is_substitution = _is_substitution(payload.is_substitution)
        consumption = _convert_modifier_rows(session, payload.ingredients, f"modifier option of group {group_id}")
        with begin_immediate(session):
            group = session.get(ModifierGroup, group_id)
            if group is None:
                raise DomainError(NOT_FOUND, f"modifier group {group_id} does not exist")
            if (
                session.scalar(
                    select(ModifierOption.id).where(
                        ModifierOption.modifier_group_id == group_id, ModifierOption.name == name
                    )
                )
                is not None
            ):
                raise DomainError(VALIDATION_ERROR, f"modifier group {group_id} already has an option named {name!r}")
            option = ModifierOption(
                modifier_group_id=group_id, name=name, price_delta_cents=delta, is_substitution=is_substitution
            )
            session.add(option)
            try:
                session.flush()  # the option's id is needed by its consumption rows
            except IntegrityError:
                raise DomainError(
                    VALIDATION_ERROR, f"modifier group {group_id} already has an option named {name!r}"
                ) from None
            for row in consumption:
                session.add(
                    ModifierOptionIngredient(
                        modifier_option_id=option.id,
                        ingredient_id=row["ingredient_id"],
                        quantity_per_batch=row["quantity_per_batch"],
                    )
                )
            session.flush()
            return _option_row(option)

    @router.patch("/{group_id}/options/{option_id}")
    def edit_option(
        group_id: int,
        option_id: int,
        payload: OptionSave,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[User, Depends(manager_only)],
    ) -> dict[str, object]:
        """Edit an option in place — name, delta, substitution flag, consumption
        rows. Every referencing dish sees the change for new orders. `ingredients`
        absent leaves them untouched; present (even empty) replaces the whole set."""
        _reject_extra_fields(payload.model_extra, endpoint="editing a modifier option", allowed=OPTION_FIELDS)
        if (
            payload.name is None
            and payload.price_delta_cents is None
            and payload.is_substitution is None
            and payload.ingredients is None
        ):
            raise DomainError(
                VALIDATION_ERROR,
                "editing a modifier option needs at least one of name, price_delta_cents, "
                "is_substitution or ingredients",
            )
        name = _clean_name(payload.name, "a modifier option name") if payload.name is not None else None
        delta = _delta_cents(payload.price_delta_cents) if payload.price_delta_cents is not None else None
        is_substitution = (
            _is_substitution(payload.is_substitution) if payload.is_substitution is not None else None
        )
        consumption = (
            _convert_modifier_rows(session, payload.ingredients, f"modifier option of group {group_id}")
            if payload.ingredients is not None
            else None
        )
        with begin_immediate(session):
            group = session.get(ModifierGroup, group_id)
            if group is None:
                raise DomainError(NOT_FOUND, f"modifier group {group_id} does not exist")
            option = session.get(ModifierOption, option_id)
            if option is None or option.modifier_group_id != group_id:
                raise DomainError(
                    NOT_FOUND, f"modifier option {option_id} does not exist in modifier group {group_id}"
                )
            if name is not None and name != option.name:
                if (
                    session.scalar(
                        select(ModifierOption.id).where(
                            ModifierOption.modifier_group_id == group_id,
                            ModifierOption.name == name,
                            ModifierOption.id != option_id,
                        )
                    )
                    is not None
                ):
                    raise DomainError(
                        VALIDATION_ERROR, f"modifier group {group_id} already has an option named {name!r}"
                    )
                option.name = name
            if delta is not None:
                option.price_delta_cents = delta
            if is_substitution is not None:
                option.is_substitution = is_substitution
            if consumption is not None:
                session.execute(
                    delete(ModifierOptionIngredient).where(
                        ModifierOptionIngredient.modifier_option_id == option_id
                    )
                )
                for row in consumption:
                    session.add(
                        ModifierOptionIngredient(
                            modifier_option_id=option_id,
                            ingredient_id=row["ingredient_id"],
                            quantity_per_batch=row["quantity_per_batch"],
                        )
                    )
            try:
                session.flush()
            except IntegrityError:
                raise DomainError(
                    VALIDATION_ERROR, f"modifier group {group_id} already has an option named {option.name!r}"
                ) from None
            return _option_row(option)

    @router.post("/{group_id}/options/{option_id}/hide")
    def hide_option(
        group_id: int,
        option_id: int,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[User, Depends(manager_only)],
    ) -> dict[str, object]:
        """Soft-hide an option (D4): the row stays, the picker drops it. New orders
        stop offering it on every referencing dish; order lines that already
        selected it keep their snapshots. Idempotent — hiding twice is still hidden."""
        with begin_immediate(session):
            group = session.get(ModifierGroup, group_id)
            if group is None:
                raise DomainError(NOT_FOUND, f"modifier group {group_id} does not exist")
            option = session.get(ModifierOption, option_id)
            if option is None or option.modifier_group_id != group_id:
                raise DomainError(
                    NOT_FOUND, f"modifier option {option_id} does not exist in modifier group {group_id}"
                )
            option.hidden = True
            return _option_row(option)

    return router