"""Recipe endpoints (T029; contracts/http-api.md §Recipes; FR-006–FR-011).

`GET /api/recipes` answers one header per dish: identity plus the current version's
`cost_per_batch`, `cost_per_plate` and `margin` at the prices in force **now**
(FR-010, FR-011). `GET /api/recipes/{id}/versions` cost each version at *its own*
`created_at`, so version 1 still reads the flour price that was in force when it was
saved even after the price changed (contracts §Recipes, research R4) — both come from
the same `services/recipes.py::version_cost`, so the header and the history cannot
disagree about one dish.

Both saves (`POST` and `PUT`) go through `services/recipes.py::save_version`, the
only write path (FR-007, INV-3): a `PUT` never edits a version, it appends `N+1`.
`POST` creates the recipe row and version 1 inside one `BEGIN IMMEDIATE`
transaction, which is what makes conformance #3 true — a save refused with
`MISSING_PRICE` (FR-014) leaves no recipe row, no version and no repointed current
version behind.

`POST /api/recipes/{id}/requirements` is a read: it projects `plates` plates onto
the current version's lines using `units.ceil_quantity` (INV-6) and costs the result
at today's prices, so the quantities a cook sees are exactly what logging the batch
will deduct.

Line quantities arrive as the contract's 3 dp strings in the ingredient's unit and
are converted to integer minor units here, the last place a string still exists
(research R3); everything below is integers.
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, StrictStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.api.parsing import parse_count, parse_money, parse_quantity
from app.auth import current_user, get_session
from app.db import begin_immediate
from app.errors import NOT_FOUND, VALIDATION_ERROR, DomainError
from app.models import Ingredient, Recipe, RecipeLine, RecipeVersion, utc_now
from app.services.recipes import requirements, save_version, version_cost
from app.times import format_timestamp
from app.units import format_cents, format_quantity

RECIPE_FIELDS = ("name", "plates_per_batch", "selling_price", "lines")
LINE_FIELDS = ("ingredient_id", "quantity_per_batch")


class RecipeSave(BaseModel):
    """`{name, plates_per_batch, selling_price, lines}` (contracts §Recipes).

    `name` is required by `POST` and optional by `PUT` — the contract's "same body as
    POST minus name changes optional". Unknown keys are refused by name below rather
    than by Pydantic, so the message names what the cook sent.
    """

    model_config = ConfigDict(extra="allow")

    name: StrictStr | None = None
    plates_per_batch: int | str
    selling_price: StrictStr
    lines: list[object]


class RequirementPayload(BaseModel):
    """`{plates}`: the plate count to project (FR-008)."""

    model_config = ConfigDict(extra="allow")

    plates: object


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


def _clean_name(raw: str | None) -> str:
    name = raw.strip() if raw is not None else ""
    if not name:
        raise DomainError(VALIDATION_ERROR, "name must not be empty")
    return name


def _lines_in_minor_units(session: Session, lines: list[object]) -> list[dict[str, int]]:
    """The contract's lines, with `quantity_per_batch` as integer minor units.

    The ingredient has to be read to know the unit a quantity is in, and that read is
    also what turns an unknown `ingredient_id` into a 404 naming the line. Empty
    versions and duplicate ingredients are refused by `save_version`, the only write
    path, so this function only converts and locates.
    """
    if not isinstance(lines, list):
        raise DomainError(VALIDATION_ERROR, "lines must be a list of {ingredient_id, quantity_per_batch} objects")

    parsed: list[dict[str, int]] = []
    for position, line in enumerate(lines, start=1):
        if not isinstance(line, Mapping):
            raise DomainError(
                VALIDATION_ERROR,
                f"line {position} must be an object with ingredient_id and quantity_per_batch, got {type(line).__name__}",
            )
        if set(line) - set(LINE_FIELDS):
            sent = ", ".join(sorted(set(line) - set(LINE_FIELDS)))
            raise DomainError(
                VALIDATION_ERROR,
                f"line {position} accepts only ingredient_id and quantity_per_batch; {sent} is not a field of a recipe line",
            )
        if "ingredient_id" not in line or "quantity_per_batch" not in line:
            raise DomainError(VALIDATION_ERROR, f"line {position} is missing ingredient_id or quantity_per_batch")

        ingredient_id = parse_count(line["ingredient_id"], f"line {position} ingredient_id", minimum=1)
        ingredient = session.get(Ingredient, ingredient_id)
        if ingredient is None:
            raise DomainError(NOT_FOUND, f"line {position} names ingredient {ingredient_id}, which does not exist")

        quantity = parse_quantity(
            line["quantity_per_batch"], ingredient.unit_of_measure, f"line {position} quantity_per_batch"
        )
        if quantity <= 0:
            raise DomainError(
                VALIDATION_ERROR,
                f"line {position} quantity_per_batch {line['quantity_per_batch']!r} must be greater than 0",
            )
        parsed.append({"ingredient_id": ingredient_id, "quantity_per_batch": quantity})
    return parsed


def _version_summary(session: Session, version: RecipeVersion, at: datetime) -> dict[str, object]:
    """One version as the contract's summary, costed at the prices in force at `at` (FR-010).

    `margin` is that version's selling price per plate minus its cost per plate: the
    figure FR-011 asks for, derived here rather than stored, since cost depends on
    prices that keep changing.
    """
    cost = version_cost(session, version, at)
    return {
        "version": version.version,
        "created_at": format_timestamp(version.created_at),
        "plates_per_batch": version.plates_per_batch,
        "selling_price": format_cents(version.selling_price_cents),
        "cost_per_batch": format_cents(cost.batch_cents),
        "cost_per_plate": format_cents(cost.plate_cents),
        "margin": format_cents(version.selling_price_cents - cost.plate_cents),
        "lines": [
            {
                "ingredient_id": line.ingredient_id,
                "name": line.ingredient.name,
                "unit_of_measure": line.ingredient.unit_of_measure,
                "quantity_per_batch": format_quantity(line.quantity_per_batch, line.ingredient.unit_of_measure),
            }
            for line in version.lines
        ],
    }


def _recipe_header(session: Session, recipe: Recipe) -> dict[str, object]:
    """A recipe header: identity plus its current version, costed at today's prices."""
    version = recipe.current_version
    if version is None:
        # Not reachable through this API — a recipe is created with version 1 in the
        # same transaction. Rendered as zero so the header always carries the
        # contract's cost keys instead of omitting them.
        return {
            "id": recipe.id,
            "name": recipe.name,
            "version": None,
            "plates_per_batch": None,
            "selling_price": "0.00",
            "cost_per_batch": "0.00",
            "cost_per_plate": "0.00",
            "margin": "0.00",
            "lines": [],
        }
    return {"id": recipe.id, "name": recipe.name, **_version_summary(session, version, utc_now())}


def _current_version(session: Session, recipe_id: int) -> RecipeVersion:
    """The recipe a caller named, and the version in force — 404 if either is missing."""
    recipe = session.get(Recipe, recipe_id)
    if recipe is None:
        raise DomainError(NOT_FOUND, f"recipe {recipe_id} does not exist")
    version = recipe.current_version
    if version is None:
        raise DomainError(NOT_FOUND, f"recipe {recipe_id} has no saved version yet")
    return version


def create_recipes_router() -> APIRouter:
    """`/api/recipes`: the list, the two saves, the version history, the plate projection."""
    router = APIRouter(prefix="/api/recipes")

    @router.get("")
    def list_recipes(
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[object, Depends(current_user)],
    ) -> list[dict[str, object]]:
        """Every dish with its current version's cost and margin at today's prices (FR-010, FR-011)."""
        recipes = session.execute(
            select(Recipe)
            .options(
                selectinload(Recipe.current_version).selectinload(RecipeVersion.lines).joinedload(RecipeLine.ingredient)
            )
            .order_by(Recipe.name)
        ).scalars()
        return [_recipe_header(session, recipe) for recipe in recipes]

    @router.post("", status_code=201)
    def create_recipe(
        payload: RecipeSave,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[object, Depends(current_user)],
    ) -> dict[str, object]:
        """Create a dish and its version 1 in one transaction (FR-006)."""
        _reject_extra_fields(payload.model_extra, endpoint="creating a recipe", allowed=RECIPE_FIELDS)
        name = _clean_name(payload.name)
        plates_per_batch = parse_count(payload.plates_per_batch, "plates_per_batch", minimum=1)
        selling_price = parse_money(payload.selling_price, "selling_price")
        lines = _lines_in_minor_units(session, payload.lines)

        try:
            with begin_immediate(session):
                if session.scalar(select(Recipe.id).where(Recipe.name == name)) is not None:
                    raise DomainError(VALIDATION_ERROR, f"a recipe named {name!r} already exists")
                recipe = Recipe(name=name)
                session.add(recipe)
                session.flush()
                # The version and the recipe row commit together: if `save_version`
                # refuses with MISSING_PRICE the transaction rolls back and no recipe
                # row exists (conformance #3).
                save_version(
                    session,
                    recipe.id,
                    plates_per_batch=plates_per_batch,
                    selling_price_cents=selling_price,
                    lines=lines,
                )
                return _recipe_header(session, recipe)
        except IntegrityError:
            # A name taken between the check and the commit is a bad request, not a
            # server failure.
            raise DomainError(VALIDATION_ERROR, f"a recipe named {name!r} already exists") from None

    @router.put("/{recipe_id}", status_code=201)
    def save_recipe_version(
        recipe_id: int,
        payload: RecipeSave,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[object, Depends(current_user)],
    ) -> dict[str, object]:
        """Save the dish again: any save appends version N+1, nothing is edited (FR-007, INV-3)."""
        _reject_extra_fields(payload.model_extra, endpoint="saving a recipe version", allowed=RECIPE_FIELDS)
        plates_per_batch = parse_count(payload.plates_per_batch, "plates_per_batch", minimum=1)
        selling_price = parse_money(payload.selling_price, "selling_price")
        lines = _lines_in_minor_units(session, payload.lines)
        name = _clean_name(payload.name) if payload.name is not None else None

        try:
            with begin_immediate(session):
                recipe = session.get(Recipe, recipe_id)
                if recipe is None:
                    raise DomainError(NOT_FOUND, f"recipe {recipe_id} does not exist")
                if name is not None and name != recipe.name and (
                    session.scalar(select(Recipe.id).where(Recipe.name == name, Recipe.id != recipe_id)) is not None
                ):
                    raise DomainError(VALIDATION_ERROR, f"another recipe is already named {name!r}")

                version = save_version(
                    session,
                    recipe_id,
                    plates_per_batch=plates_per_batch,
                    selling_price_cents=selling_price,
                    lines=lines,
                )
                if name is not None:
                    recipe.name = name
                return {"recipe_id": recipe_id, **_version_summary(session, version, version.created_at)}
        except IntegrityError:
            raise DomainError(VALIDATION_ERROR, f"another recipe is already named {name!r}") from None

    @router.get("/{recipe_id}/versions")
    def version_history(
        recipe_id: int,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[object, Depends(current_user)],
    ) -> list[dict[str, object]]:
        """Every version, oldest first, each costed at the price in force when it was saved."""
        if session.get(Recipe, recipe_id) is None:
            raise DomainError(NOT_FOUND, f"recipe {recipe_id} does not exist")

        versions = session.execute(
            select(RecipeVersion)
            .options(selectinload(RecipeVersion.lines).joinedload(RecipeLine.ingredient))
            .where(RecipeVersion.recipe_id == recipe_id)
            .order_by(RecipeVersion.version)
        ).scalars()
        return [_version_summary(session, version, version.created_at) for version in versions]

    @router.post("/{recipe_id}/requirements")
    def projected_requirements(
        recipe_id: int,
        payload: RequirementPayload,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[object, Depends(current_user)],
    ) -> dict[str, object]:
        """What `plates` plates of the current version need, and what it costs today (FR-008).

        Read-only: no balance is touched, and the quantities are the exact rounded-up
        amounts `POST /api/production` will later deduct (INV-6).
        """
        _reject_extra_fields(payload.model_extra, endpoint="a requirement projection", allowed=("plates",))
        version = _current_version(session, recipe_id)
        return requirements(session, version, parse_count(payload.plates, "plates", minimum=1))

    return router
