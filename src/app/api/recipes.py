"""Recipe endpoints (T029; contracts/http-api.md §Recipes; FR-006–FR-011).

`GET /api/recipes` answers one header per dish: identity plus the current version's
`cost_per_batch`, `cost_per_plate` and `margin` at the prices in force **now**
(FR-010, FR-011). `GET /api/recipes/{id}/versions` cost each version at *its own*
`created_at`, so version 1 still reads the flour price that was in force when it was
saved even after the price changed (contracts §Recipes, research R4) — both come from
the same `services/recipes.py::version_summary` (which calls `version_cost`), so the
header and the history cannot disagree about one dish — and `ui/recipes.py` (T030)
renders the page from that same function.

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
(research R3); everything below is integers. A line may instead name another recipe,
whose quantity is a whole number of plates of it (`app.units.PLATES`) — the API
resolves that to the sub-recipe's version in force, which the saved line snapshots
so editing the nested dish later cannot reprice this version (FR-007, INV-3).

Modifier groups ride the same saves: `modifiers` (optional) carries the customization
groups and options snapshotted onto the version, never repointed (order-modifiers spec,
design D6). An option's consumption quantities arrive as the same 3 dp strings and are
converted here; `price_delta_cents` is a whole number of cents and passes through, and
an option may carry `is_substitution` — the marker that lets it express a substitution
("Almond milk for dairy") — which passes through and `save_version` validates.

The dish's group references ride their own endpoints (shared-topping-catalog D2):
`POST /api/recipes/{id}/modifier-groups` attaches a catalog group (`{modifier_group_id}`),
and `DELETE /api/recipes/{id}/modifier-groups/{group_id}` detaches it. The join is
recipe-level and mutable, so a version save and a reference change never touch
each other — the carry-forward trap stays fixed.
"""

from collections.abc import Mapping
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, StrictStr
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.api.parsing import parse_count, parse_money, parse_quantity
from app.auth import current_user, get_session
from app.db import begin_immediate
from app.errors import NOT_FOUND, VALIDATION_ERROR, DomainError
from app.models import (
    Ingredient,
    ModifierGroup,
    Recipe,
    RecipeLine,
    RecipeModifierGroup,
    RecipeVersion,
)
from app.services.recipes import (
    recipe_catalog,
    recipe_header,
    requirements,
    save_version,
    version_summary,
)

RECIPE_FIELDS = ("name", "plates_per_batch", "selling_price", "lines", "modifiers")
LINE_FIELDS = ("ingredient_id", "recipe_id", "quantity_per_batch")
MODIFIER_GROUP_FIELDS = ("name", "options")
MODIFIER_OPTION_FIELDS = ("name", "price_delta_cents", "ingredients", "is_substitution")
MODIFIER_INGREDIENT_FIELDS = ("ingredient_id", "quantity_per_batch")
REFERENCE_FIELDS = ("modifier_group_id",)


class RecipeSave(BaseModel):
    """`{name, plates_per_batch, selling_price, lines, modifiers}` (contracts §Recipes).

    `name` is required by `POST` and optional by `PUT` — the contract's "same body as
    POST minus name changes optional". Unknown keys are refused by name below rather
    than by Pydantic, so the message names what the cook sent. `modifiers` (optional)
    are the customization groups this version offers — `[{name, options: [{name,
    price_delta_cents, ingredients, is_substitution?}]}]` — snapshotted onto the saved
    version and never repointed (order-modifiers spec, design D6); each consumption
    quantity is a 3 dp string in the ingredient's unit.
    """

    model_config = ConfigDict(extra="allow")

    name: StrictStr | None = None
    plates_per_batch: int | str
    selling_price: StrictStr
    lines: list[object]
    modifiers: list[object] | None = None


class RequirementPayload(BaseModel):
    """`{plates}`: the plate count to project (FR-008)."""

    model_config = ConfigDict(extra="allow")

    plates: object


class GroupReference(BaseModel):
    """`{modifier_group_id}`: the catalog group a dish attaches to itself (2.2).

    The reference is recipe-level (D2): it lives in the `recipe_modifier_group`
    join, not in the version, so a version save cannot touch it. Unknown keys
    are refused by name below rather than by Pydantic, so the message names
    what the client sent.
    """

    model_config = ConfigDict(extra="allow")

    modifier_group_id: object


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


def _convert_lines(session: Session, lines: list[object]) -> list[dict[str, int]]:
    """The contract's lines, with each quantity in the form the database stores.

    A line names one source: an ingredient, or another recipe this dish is built on.
    An ingredient quantity is the contract's 3 dp string in that ingredient's unit and
    becomes integer minor units; a sub-recipe quantity is a whole number of plates of
    the dish it names and needs no unit, because a recipe has no unit of measure and no
    stock balance. Reading the source is also what turns an unknown id into a 404
    naming the line. Empty versions, duplicate sources and unpriced ingredients are
    refused by `save_version`, the only write path, so this function only converts and
    locates.
    """
    if not isinstance(lines, list):
        raise DomainError(
            VALIDATION_ERROR, "lines must be a list of {ingredient_id|recipe_id, quantity_per_batch} objects"
        )

    parsed: list[dict[str, int]] = []
    for position, line in enumerate(lines, start=1):
        if not isinstance(line, Mapping):
            raise DomainError(
                VALIDATION_ERROR,
                f"line {position} must be an object with ingredient_id or recipe_id and quantity_per_batch, "
                f"got {type(line).__name__}",
            )
        if set(line) - set(LINE_FIELDS):
            sent = ", ".join(sorted(set(line) - set(LINE_FIELDS)))
            raise DomainError(
                VALIDATION_ERROR,
                f"line {position} accepts only {', '.join(LINE_FIELDS)}; {sent} is not a field of a recipe line",
            )
        if "quantity_per_batch" not in line:
            raise DomainError(VALIDATION_ERROR, f"line {position} is missing quantity_per_batch")

        has_ingredient = "ingredient_id" in line
        has_recipe = "recipe_id" in line
        if has_ingredient and has_recipe:
            raise DomainError(
                VALIDATION_ERROR,
                f"line {position} names both an ingredient and a recipe; a line has one source",
                ["use ingredient_id for a stock item, or recipe_id for a dish this recipe is built on"],
            )
        if not has_ingredient and not has_recipe:
            raise DomainError(VALIDATION_ERROR, f"line {position} names nothing; give it ingredient_id or recipe_id")

        if has_recipe:
            recipe_id = parse_count(line["recipe_id"], f"line {position} recipe_id", minimum=1)
            if session.get(Recipe, recipe_id) is None:
                raise DomainError(NOT_FOUND, f"line {position} names recipe {recipe_id}, which does not exist")
            # Plates of the nested dish, not a quantity in a stock unit (app.units.PLATES).
            parsed.append(
                {
                    "recipe_id": recipe_id,
                    "quantity_per_batch": parse_count(
                        line["quantity_per_batch"], f"line {position} quantity_per_batch", minimum=1
                    ),
                }
            )
            continue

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


def _convert_modifier_rows(session: Session, rows: object, name: str) -> list[dict[str, int]]:
    """An option's consumption rows: each quantity a 3 dp string becoming integer minor
    units, and each id resolved so an unknown ingredient is a 404 here, in the
    request's terms, like a line's. Shape, duplicates and the delta itself are the
    service's (`save_version`), which is also the CLI's write path.
    """
    if rows is None:
        return []
    if not isinstance(rows, list):
        raise DomainError(VALIDATION_ERROR, f"{name} ingredients must be a list of {{ingredient_id, quantity_per_batch}} objects")
    parsed: list[dict[str, int]] = []
    for position, row in enumerate(rows, start=1):
        row_name = f"{name} ingredient {position}"
        if not isinstance(row, Mapping):
            raise DomainError(VALIDATION_ERROR, f"{row_name} must be an object with ingredient_id and quantity_per_batch, got {type(row).__name__}")
        if set(row) - set(MODIFIER_INGREDIENT_FIELDS):
            sent = ", ".join(sorted(set(row) - set(MODIFIER_INGREDIENT_FIELDS)))
            raise DomainError(
                VALIDATION_ERROR,
                f"{row_name} accepts only {', '.join(MODIFIER_INGREDIENT_FIELDS)}; {sent} is not a field of a modifier ingredient",
            )
        if "ingredient_id" not in row:
            raise DomainError(VALIDATION_ERROR, f"{row_name} is missing ingredient_id")
        ingredient_id = parse_count(row["ingredient_id"], f"{row_name} ingredient_id", minimum=1)
        ingredient = session.get(Ingredient, ingredient_id)
        if ingredient is None:
            raise DomainError(NOT_FOUND, f"{row_name} names ingredient {ingredient_id}, which does not exist")
        if "quantity_per_batch" not in row:
            raise DomainError(VALIDATION_ERROR, f"{row_name} is missing quantity_per_batch")
        quantity = parse_quantity(row["quantity_per_batch"], ingredient.unit_of_measure, f"{row_name} quantity_per_batch")
        if quantity <= 0:
            raise DomainError(VALIDATION_ERROR, f"{row_name} quantity_per_batch {row['quantity_per_batch']!r} must be greater than 0")
        parsed.append({"ingredient_id": ingredient_id, "quantity_per_batch": quantity})
    return parsed


def _convert_modifiers(session: Session, modifiers: list[object] | None) -> list[dict[str, object]]:
    """The contract's modifier groups, with each consumption quantity in the form the
    database stores.

    Mirrors `_convert_lines`: a group names its options, an option its price delta in
    whole cents — passed through, `save_version` validates whole-number-ness — its
    optional `is_substitution` marker, also passed through, and the ingredients it
    consumes. Reading each ingredient is also what turns an unknown id into a 404
    naming the option.
    """
    if modifiers is None:
        return []
    if not isinstance(modifiers, list):
        raise DomainError(VALIDATION_ERROR, f"modifiers must be a list of modifier groups, got {type(modifiers).__name__}")
    parsed: list[dict[str, object]] = []
    for position, group in enumerate(modifiers, start=1):
        if not isinstance(group, Mapping):
            raise DomainError(VALIDATION_ERROR, f"modifier group {position} must be an object with name and options, got {type(group).__name__}")
        if set(group) - set(MODIFIER_GROUP_FIELDS):
            sent = ", ".join(sorted(set(group) - set(MODIFIER_GROUP_FIELDS)))
            raise DomainError(
                VALIDATION_ERROR,
                f"modifier group {position} accepts only {', '.join(MODIFIER_GROUP_FIELDS)}; {sent} is not a field of a modifier group",
            )
        if "name" not in group:
            raise DomainError(VALIDATION_ERROR, f"modifier group {position} is missing name")
        if "options" not in group:
            raise DomainError(VALIDATION_ERROR, f"modifier group {position} is missing options")
        options = group["options"]
        if not isinstance(options, list):
            raise DomainError(VALIDATION_ERROR, f"modifier group {position} options must be a list of option objects, got {type(options).__name__}")
        parsed_options: list[dict[str, object]] = []
        for option_position, option in enumerate(options, start=1):
            option_name = f"option {option_position} of modifier group {position}"
            if not isinstance(option, Mapping):
                raise DomainError(VALIDATION_ERROR, f"{option_name} must be an object with name and price_delta_cents, got {type(option).__name__}")
            if set(option) - set(MODIFIER_OPTION_FIELDS):
                sent = ", ".join(sorted(set(option) - set(MODIFIER_OPTION_FIELDS)))
                raise DomainError(
                    VALIDATION_ERROR,
                    f"{option_name} accepts only {', '.join(MODIFIER_OPTION_FIELDS)}; {sent} is not a field of a modifier option",
                )
            if "name" not in option:
                raise DomainError(VALIDATION_ERROR, f"{option_name} is missing name")
            if "price_delta_cents" not in option:
                raise DomainError(VALIDATION_ERROR, f"{option_name} is missing price_delta_cents")
            parsed_options.append(
                {
                    "name": option["name"],
                    "price_delta_cents": option["price_delta_cents"],
                    "ingredients": _convert_modifier_rows(session, option.get("ingredients"), option_name),
                    "is_substitution": option.get("is_substitution", False),
                }
            )
        parsed.append({"name": group["name"], "options": parsed_options})
    return parsed


def _current_version(session: Session, recipe_id: int) -> RecipeVersion:
    """The recipe a caller named, and the version in force — 404 if either is missing."""
    recipe = session.get(Recipe, recipe_id)
    if recipe is None:
        raise DomainError(NOT_FOUND, f"recipe {recipe_id} does not exist")
    version = recipe.current_version
    if version is None:
        raise DomainError(NOT_FOUND, f"recipe {recipe_id} has no saved version yet")
    return version


def _attached_groups(session: Session, recipe: Recipe) -> dict[str, object]:
    """The catalog groups a dish references, in id order (shared-topping-catalog
    D2) — what the reference endpoints answer with after an attach or a detach:
    the join is the recipe's reference set, so both answers are one shape.
    """
    rows = session.execute(
        select(ModifierGroup.id, ModifierGroup.name, ModifierGroup.hidden)
        .join(RecipeModifierGroup, RecipeModifierGroup.modifier_group_id == ModifierGroup.id)
        .where(RecipeModifierGroup.recipe_id == recipe.id)
        .order_by(ModifierGroup.id)
    ).all()
    return {
        "recipe_id": recipe.id,
        "modifier_groups": [
            {"id": group_id, "name": name, "hidden": hidden} for group_id, name, hidden in rows
        ],
    }


def create_recipes_router() -> APIRouter:
    """`/api/recipes`: the list, the two saves, the dish's group references, the
    version history, the plate projection."""
    router = APIRouter(prefix="/api/recipes")

    @router.get("")
    def list_recipes(
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[object, Depends(current_user)],
    ) -> list[dict[str, object]]:
        """Every dish with its current version's cost and margin at today's prices (FR-010, FR-011)."""
        return recipe_catalog(session)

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
        lines = _convert_lines(session, payload.lines)
        modifiers = _convert_modifiers(session, payload.modifiers)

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
                    modifiers=modifiers,
                )
                return recipe_header(session, recipe)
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
        lines = _convert_lines(session, payload.lines)
        modifiers = _convert_modifiers(session, payload.modifiers)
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
                    modifiers=modifiers,
                )
                if name is not None:
                    recipe.name = name
                return {"recipe_id": recipe_id, **version_summary(session, version, version.created_at)}
        except IntegrityError:
            raise DomainError(VALIDATION_ERROR, f"another recipe is already named {name!r}") from None

    @router.post("/{recipe_id}/modifier-groups", status_code=201)
    def attach_modifier_group(
        recipe_id: int,
        payload: GroupReference,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[object, Depends(current_user)],
    ) -> dict[str, object]:
        """Attach a catalog group to a dish (shared-topping-catalog D2/D5): the dish
        starts offering the group's visible options, read through the same
        `recipe_toppings` the picker renders from.

        The reference lives in the recipe-level join, outside the immutable version:
        saving the recipe again (price or lines) appends a version and cannot touch
        the join, so a save can never strip the dish's toppings — the carry-forward
        trap stays fixed. Any signed-in staff member may attach or detach, the
        recipe save's own gate: the catalog entries are manager territory (D5), the
        dish's references are the recipe screen's.
        """
        _reject_extra_fields(
            payload.model_extra, endpoint="attaching a modifier group to a recipe", allowed=REFERENCE_FIELDS
        )
        group_id = parse_count(payload.modifier_group_id, "modifier_group_id", minimum=1)
        with begin_immediate(session):
            recipe = session.get(Recipe, recipe_id)
            if recipe is None:
                raise DomainError(NOT_FOUND, f"recipe {recipe_id} does not exist")
            group = session.get(ModifierGroup, group_id)
            if group is None:
                raise DomainError(NOT_FOUND, f"modifier group {group_id} does not exist")
            if (
                session.scalar(
                    select(RecipeModifierGroup.id).where(
                        RecipeModifierGroup.recipe_id == recipe.id,
                        RecipeModifierGroup.modifier_group_id == group.id,
                    )
                )
                is not None
            ):
                raise DomainError(VALIDATION_ERROR, f"{recipe.name} already references modifier group {group.id}")
            session.add(RecipeModifierGroup(recipe_id=recipe.id, modifier_group_id=group.id))
            try:
                session.flush()  # the UNIQUE constraint is the second line of defence
            except IntegrityError:
                raise DomainError(
                    VALIDATION_ERROR, f"{recipe.name} already references modifier group {group.id}"
                ) from None
            return _attached_groups(session, recipe)

    @router.delete("/{recipe_id}/modifier-groups/{group_id}")
    def detach_modifier_group(
        recipe_id: int,
        group_id: int,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[object, Depends(current_user)],
    ) -> dict[str, object]:
        """Detach a catalog group from a dish: the join row goes, so the picker stops
        offering the group for new orders.

        Idempotent — detaching a group the dish never referenced is still success,
        the reference simply is not there to remove; order lines that already
        selected the group's options keep their snapshots. The dish and the group
        must both exist.
        """
        with begin_immediate(session):
            recipe = session.get(Recipe, recipe_id)
            if recipe is None:
                raise DomainError(NOT_FOUND, f"recipe {recipe_id} does not exist")
            group = session.get(ModifierGroup, group_id)
            if group is None:
                raise DomainError(NOT_FOUND, f"modifier group {group_id} does not exist")
            session.execute(
                delete(RecipeModifierGroup).where(
                    RecipeModifierGroup.recipe_id == recipe.id,
                    RecipeModifierGroup.modifier_group_id == group.id,
                )
            )
            return _attached_groups(session, recipe)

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
        return [version_summary(session, version, version.created_at) for version in versions]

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
