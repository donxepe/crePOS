"""The recipe service: the only write path for a recipe version, and the plate-count
projection that turns a version into ingredient quantities (FR-006, FR-007, FR-008,
FR-014; INV-3, INV-6, INV-7).

`save_version` is what makes INV-3 true. Nothing here updates or deletes a version or
a line: a save appends a `RecipeVersion` (1-based, strictly increasing per recipe)
with its own lines and repoints `Recipe.current_version_id`, so a production entry
pinned to version 3 keeps reading version 3's quantities forever. Every rule is
checked before the first row is written, inside one `BEGIN IMMEDIATE` transaction, so
a refused save leaves no version, no lines and no repoint (conformance #3):

* a version with no lines is invalid — an empty dish would book a zero-cost dish;
* one ingredient, or one nested dish, may not appear on two lines of the same version;
* a line may name another recipe, and that recipe must already have a saved version;
* every ingredient a version is finally made of — directly, or through any nesting —
  must already have an `IngredientPrice` row, otherwise the save is refused naming
  that ingredient (FR-014): cost is never computed from a price nobody recorded;
* modifier groups and options are snapshotted onto the version that was saved and
  never repointed: editing a modifier is a save, not an edit (order-modifiers spec,
  design D6);
* modifier consumption rows are exempt from the price rule above — design D6 keeps
  modifier consumption out of costing, so a modifier may name an ingredient that has
  no price row.

`requirements(session, recipe_version, plates)` answers "what do N plates take?" with
`units.ceil_quantity` — the same round-up rule the production logger uses (INV-6) — so
the projection is exactly what logging will deduct, never "whole batches rounded up".
Its cost sums already-rounded line values at the prices in force now (research R3).
Nested dishes are expanded to the ingredients they are made of, so a projection names
things a cook can buy rather than things a cook has to make first.

The batch/plate/margin arithmetic is not here: `services/costing.py` (T041) owns it, and
`version_summary` asks it for the numbers the API and the screen print (FR-010, FR-011),
so no second cost formula exists for the UI to disagree with.
"""

from collections.abc import Mapping, Sequence
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db import begin_immediate
from app.errors import MISSING_PRICE, NOT_FOUND, VALIDATION_ERROR, DomainError
from app.models import utc_now
from app.models.ingredient import Ingredient, IngredientPrice
from app.models.modifier import ModifierGroup, ModifierOption, ModifierOptionIngredient
from app.models.recipe import Recipe, RecipeLine, RecipeModifierGroup, RecipeVersion
from app.services.costing import (
    flatten_candidate,
    flatten_version,
    ingredients_by_id,
    line_cost_at,
    version_cost,
)
from app.times import format_timestamp
from app.units import (
    PLATES,
    format_cents,
    format_plates,
    format_quantity,
)

# A parsed line: which kind of source it names, the row it names, and the quantity.
LineKind = str
ParsedLine = tuple[LineKind, int, int]

# A parsed modifier option: its name, its whole-cent price delta, the consumption
# rows it carries as (ingredient_id, quantity_per_batch) pairs in the ingredient's
# minor units, and its substitution marker (5.1). A parsed group: its name and
# its options, in payload order.
ParsedConsumption = tuple[int, int]
ParsedOption = tuple[str, int, list[ParsedConsumption], bool]
ParsedGroup = tuple[str, list[ParsedOption]]


def _line_row(line: RecipeLine) -> dict[str, object]:
    """One saved line in the contract's shape, as an ingredient or as a nested dish.

    A sub-recipe line carries `recipe_id` and is counted in plates (`app.units.PLATES`),
    not in a stock unit: a recipe has no balance and no price history, so the only
    honest way to say how much of it a batch takes is "how many plates of it". The
    version it points at is printed too, because it is the snapshot that keeps this
    version's cost from moving when the sub-recipe is edited (INV-3, FR-010).
    """
    sub_version = line.sub_recipe_version
    if sub_version is not None:
        return {
            "kind": "recipe",
            "recipe_id": sub_version.recipe_id,
            "name": sub_version.recipe.name,
            "sub_recipe_version": sub_version.version,
            "unit_of_measure": PLATES,
            "quantity_per_batch": format_plates(line.quantity_per_batch),
        }
    ingredient = line.ingredient
    if ingredient is None:
        # Unreachable through `save_version` or the `RecipeLine` CHECK.
        raise DomainError(NOT_FOUND, f"recipe line {line.id} names neither an ingredient nor a sub-recipe")
    return {
        "kind": "ingredient",
        "ingredient_id": ingredient.id,
        "name": ingredient.name,
        "unit_of_measure": ingredient.unit_of_measure,
        "quantity_per_batch": format_quantity(line.quantity_per_batch, ingredient.unit_of_measure),
    }


def version_summary(session: Session, recipe_version: RecipeVersion, at: datetime) -> dict[str, object]:
    """One version in the contract's shape, costed at the prices in force at `at` (FR-010, FR-011).

    Shared by `api/recipes.py` (T029) and `ui/recipes.py` (T030): the JSON an API client
    reads and the version a screen prints are built by this one function, so the editor
    and the endpoint cannot report different costs for the same dish (SC-002). `margin`
    is derived here rather than stored, because the cost behind it moves with prices.
    """
    cost = version_cost(session, recipe_version, at)
    return {
        "version": recipe_version.version,
        "created_at": format_timestamp(recipe_version.created_at),
        "plates_per_batch": recipe_version.plates_per_batch,
        "selling_price": format_cents(recipe_version.selling_price_cents),
        "cost_per_batch": format_cents(cost.batch_cents),
        "cost_per_plate": format_cents(cost.plate_cents),
        "margin": format_cents(recipe_version.selling_price_cents - cost.plate_cents),
        "lines": [_line_row(line) for line in recipe_version.lines],
    }


def recipe_header(session: Session, recipe: Recipe) -> dict[str, object]:
    """A dish's identity plus the version in force, costed at today's prices."""
    version = recipe.current_version
    if version is None:
        # Not reachable through this API or the CLI — a recipe is created with version 1
        # in the same transaction. Rendered as zero so the header always carries the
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
    return {"id": recipe.id, "name": recipe.name, **version_summary(session, version, utc_now())}


def recipe_catalog(session: Session) -> list[dict[str, object]]:
    """Every dish's header, in name order, costed at the prices in force now.

    One query, shared by `GET /api/recipes`, the production picker (T037) and the
    reports table (T046): no screen builds its own dish list or its own cost, so a
    plate cost cannot "quietly differ" between two pages (SC-002).
    """
    recipes = session.execute(
        select(Recipe)
        .options(
            selectinload(Recipe.current_version).selectinload(RecipeVersion.lines).joinedload(RecipeLine.ingredient)
        )
        .order_by(Recipe.name)
    ).scalars()
    return [recipe_header(session, recipe) for recipe in recipes]


def recipe_toppings(session: Session) -> dict[int, list[dict[str, object]]]:
    """The toppings each dish offers, keyed by recipe id (shared-topping-catalog D3).

    For every dish: the groups it references through `recipe_modifier_group`
    (D2) — not the version's snapshots — each with its visible options: the
    option id, its name, and its price delta as a signed money string ("+0.50")
    — and nothing else. The soft-hide takes effect here (D4): a hidden group
    drops out whole and a hidden option drops out of its group, so the picker
    offers exactly what the catalog currently shows for new orders; order lines
    keep their order-time snapshots, so history stays correct. A dish that
    references no group offers nothing and appears under no key. `recipe_catalog`
    stays the shared header contract (SC-002): this read duplicates no dish list
    and no cost, only the customization catalog the picker needs, and the intake
    picker is unchanged — it keeps rendering whatever this returns.
    """
    rows = session.execute(
        select(
            Recipe.id,
            ModifierGroup.id,
            ModifierGroup.name,
            ModifierOption.id,
            ModifierOption.name,
            ModifierOption.price_delta_cents,
        )
        .join(RecipeModifierGroup, RecipeModifierGroup.recipe_id == Recipe.id)
        .join(ModifierGroup, ModifierGroup.id == RecipeModifierGroup.modifier_group_id)
        .join(ModifierOption, ModifierOption.modifier_group_id == ModifierGroup.id)
        .where(ModifierGroup.hidden.is_(False), ModifierOption.hidden.is_(False))
        .order_by(Recipe.name, ModifierGroup.id, ModifierOption.id)
    ).all()
    group_names: dict[tuple[int, int], str] = {}
    group_options: dict[tuple[int, int], list[dict[str, object]]] = {}
    for recipe_id, group_id, group_name, option_id, option_name, delta_cents in rows:
        key = (recipe_id, group_id)
        if key not in group_names:
            group_names[key] = group_name
            group_options[key] = []
        # The delta renders signed: a price adjustment reads as "+0.50"; a
        # negative one keeps format_cents' own minus.
        delta = format_cents(delta_cents)
        group_options[key].append(
            {"id": option_id, "name": option_name, "price_delta": delta if delta.startswith("-") else f"+{delta}"}
        )
    toppings: dict[int, list[dict[str, object]]] = {}
    for (recipe_id, _group_id), group_name in group_names.items():
        toppings.setdefault(recipe_id, []).append(
            {"name": group_name, "options": group_options[(recipe_id, _group_id)]}
        )
    return toppings


def _whole_number(name: str, value: object, *, minimum: int | None = None) -> int:
    """A field the contract stores as a whole number, validated before any write.

    A float or a bool is not one (research R3): quantities here are integer minor
    units and money is integer cents, so a value that cannot be written back exactly
    is refused rather than silently rounded. `minimum` bounds the value; `None` accepts
    any whole number, so a negative price delta stays the payload's own.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise DomainError(VALIDATION_ERROR, f"{name} must be a whole number, got {type(value).__name__} ({value!r})")
    if minimum is not None and value < minimum:
        raise DomainError(VALIDATION_ERROR, f"{name} must be >= {minimum}, got {value}")
    return value


def _parse_lines(lines: Sequence[object]) -> list[ParsedLine]:
    """The line payloads as `(kind, id, quantity_per_batch)` triples, in input order.

    Every line must carry `quantity_per_batch` and exactly one of `ingredient_id` and
    `recipe_id`: a line names a purchased ingredient, or another recipe whose plates
    this batch consumes. Quantities are integer minor units for an ingredient and whole
    plates for a sub-recipe (data-model.md §RecipeLine: `quantity_per_batch` int > 0).
    """
    if not isinstance(lines, Sequence) or isinstance(lines, (str, bytes)):
        raise DomainError(
            VALIDATION_ERROR,
            "lines must be a list of {ingredient_id|recipe_id, quantity_per_batch} objects",
        )
    if not lines:
        # An empty version is a zero-cost dish, which corrupts costing (spec edge case).
        raise DomainError(VALIDATION_ERROR, "a recipe version needs at least one ingredient line")

    parsed: list[ParsedLine] = []
    for position, line in enumerate(lines, start=1):
        if not isinstance(line, Mapping):
            raise DomainError(
                VALIDATION_ERROR,
                f"line {position} must be an object with ingredient_id or recipe_id and quantity_per_batch, "
                f"got {type(line).__name__}",
            )
        if "quantity_per_batch" not in line:
            raise DomainError(VALIDATION_ERROR, f"line {position} is missing quantity_per_batch")
        quantity = _whole_number(f"line {position} quantity_per_batch", line["quantity_per_batch"], minimum=1)

        has_ingredient = "ingredient_id" in line
        has_recipe = "recipe_id" in line
        if has_ingredient and has_recipe:
            raise DomainError(
                VALIDATION_ERROR,
                f"line {position} names both an ingredient and a recipe; a line has one source",
                ["use ingredient_id for a stock item, or recipe_id for a dish this recipe is built on"],
            )
        if not has_ingredient and not has_recipe:
            raise DomainError(
                VALIDATION_ERROR,
                f"line {position} names nothing; give it ingredient_id or recipe_id",
            )
        kind: LineKind = "recipe" if has_recipe else "ingredient"
        reference = _whole_number(f"line {position} {kind}_id", line[f"{kind}_id"], minimum=1)
        parsed.append((kind, reference, quantity))
    return parsed


def _modifier_name(raw: object, name: str) -> str:
    """A group or option name: a non-empty string, stripped of surrounding whitespace."""
    if not isinstance(raw, str) or not raw.strip():
        raise DomainError(VALIDATION_ERROR, f"{name} must be a non-empty string, got {type(raw).__name__} ({raw!r})")
    return raw.strip()


def _parse_consumption(rows: object, name: str) -> list[ParsedConsumption]:
    """An option's ingredient-consumption rows, optional and `RecipeLine`-shaped.

    Each row names an ingredient and a positive integer of minor units — the same
    shape a line has, minus the sub-recipe option — and whether the ingredient
    exists is resolved inside the transaction, like a line's.
    """
    if rows is None:
        return []
    if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
        raise DomainError(VALIDATION_ERROR, f"{name} ingredients must be a list of {{ingredient_id, quantity_per_batch}} objects")
    parsed: list[ParsedConsumption] = []
    for position, row in enumerate(rows, start=1):
        row_name = f"{name} ingredient {position}"
        if not isinstance(row, Mapping):
            raise DomainError(VALIDATION_ERROR, f"{row_name} must be an object with ingredient_id and quantity_per_batch, got {type(row).__name__}")
        if "ingredient_id" not in row:
            raise DomainError(VALIDATION_ERROR, f"{row_name} is missing ingredient_id")
        ingredient_id = _whole_number(f"{row_name} ingredient_id", row["ingredient_id"], minimum=1)
        if "quantity_per_batch" not in row:
            raise DomainError(VALIDATION_ERROR, f"{row_name} is missing quantity_per_batch")
        quantity = _whole_number(f"{row_name} quantity_per_batch", row["quantity_per_batch"], minimum=1)
        parsed.append((ingredient_id, quantity))
    return parsed


def _parse_modifiers(modifiers: Sequence[object] | None) -> list[ParsedGroup]:
    """The modifier payloads as `(name, options)` groups, each option a
    `(name, price_delta_cents, consumption, is_substitution)` quadruple.

    Mirrors `_parse_lines`: shape and whole-number validation happen here, before any
    write; whether an ingredient exists is resolved inside the transaction. `modifiers`
    is optional — a dish with no customization simply carries none (order-modifiers
    spec). Group and option names are unique within their level (the database's UNIQUE
    constraints are the second line of defence), and a consumption quantity is a
    positive integer of minor units, mirroring `RecipeLine`. A `price_delta_cents` may
    be any whole number of cents; the sign is the payload's. An option may carry
    `is_substitution` — the marker that lets it express a substitution ("Almond
    milk for dairy", order-modifiers spec): optional, defaulting to false, and a
    boolean when present.
    """
    if modifiers is None:
        return []
    if not isinstance(modifiers, Sequence) or isinstance(modifiers, (str, bytes)):
        raise DomainError(VALIDATION_ERROR, f"modifiers must be a list of modifier groups, got {type(modifiers).__name__}")
    parsed: list[ParsedGroup] = []
    seen_groups: dict[str, int] = {}
    for position, group in enumerate(modifiers, start=1):
        if not isinstance(group, Mapping):
            raise DomainError(VALIDATION_ERROR, f"modifier group {position} must be an object with name and options, got {type(group).__name__}")
        if "name" not in group:
            raise DomainError(VALIDATION_ERROR, f"modifier group {position} is missing name")
        name = _modifier_name(group["name"], f"modifier group {position} name")
        if name in seen_groups:
            raise DomainError(
                VALIDATION_ERROR,
                f"the modifier group {name!r} appears more than once in this save",
                [f"modifier groups {seen_groups[name]} and {position} are both named {name!r}"],
            )
        if "options" not in group:
            raise DomainError(VALIDATION_ERROR, f"modifier group {position} is missing options")
        options = group["options"]
        if not isinstance(options, Sequence) or isinstance(options, (str, bytes)):
            raise DomainError(VALIDATION_ERROR, f"modifier group {name!r} options must be a list of option objects, got {type(options).__name__}")
        parsed_options: list[ParsedOption] = []
        seen_options: dict[str, int] = {}
        for option_position, option in enumerate(options, start=1):
            option_name = f"option {option_position} of modifier group {name!r}"
            if not isinstance(option, Mapping):
                raise DomainError(VALIDATION_ERROR, f"{option_name} must be an object with name and price_delta_cents, got {type(option).__name__}")
            if "name" not in option:
                raise DomainError(VALIDATION_ERROR, f"{option_name} is missing name")
            option_label = _modifier_name(option["name"], f"{option_name} name")
            if option_label in seen_options:
                raise DomainError(
                    VALIDATION_ERROR,
                    f"the option {option_label!r} appears more than once in modifier group {name!r}",
                    [f"options {seen_options[option_label]} and {option_position} of {name!r} are both named {option_label!r}"],
                )
            if "price_delta_cents" not in option:
                raise DomainError(VALIDATION_ERROR, f"{option_name} is missing price_delta_cents")
            delta = _whole_number(f"{option_name} price_delta_cents", option["price_delta_cents"], minimum=None)
            consumption = _parse_consumption(option.get("ingredients"), option_name)
            if "is_substitution" not in option:
                is_substitution = False
            else:
                is_substitution = option["is_substitution"]
                if not isinstance(is_substitution, bool):
                    raise DomainError(
                        VALIDATION_ERROR,
                        f"{option_name} is_substitution must be a boolean, got {type(is_substitution).__name__} ({is_substitution!r})",
                    )
            parsed_options.append((option_label, delta, consumption, is_substitution))
            seen_options[option_label] = option_position
        parsed.append((name, parsed_options))
        seen_groups[name] = position
    return parsed


def _has_recorded_price(session: Session, ingredient_id: int) -> bool:
    """FR-014 / INV-7: a line is only savable when the ingredient has a price row."""
    return (
        session.scalar(select(IngredientPrice.id).where(IngredientPrice.ingredient_id == ingredient_id).limit(1))
        is not None
    )


def save_version(
    session: Session,
    recipe_id: int,
    *,
    plates_per_batch: int,
    selling_price_cents: int,
    lines: Sequence[object],
    modifiers: Sequence[object] | None = None,
) -> RecipeVersion:
    """Append a new version of `recipe_id` and make it the current one (FR-006, FR-007).

    `lines` is a sequence of `{"ingredient_id": int, "quantity_per_batch": int}` or
    `{"recipe_id": int, "quantity_per_batch": int}` — never both keys. Ingredient
    quantities are integer minor units; a nested dish's quantity is whole plates of it
    (`app.units.PLATES`), resolved to that dish's version in force and snapshotted on
    the saved line. `modifiers` (optional) is the customization catalog this version
    offers: `[{"name": str, "options": [{"name": str, "price_delta_cents": int,
    "ingredients": [{"ingredient_id": int, "quantity_per_batch": int}],
    "is_substitution": bool?}]}]` — the groups and options are snapshotted onto
    this version and never repointed, so editing a modifier is a save, not an edit
    (order-modifiers spec, design D6). An option may carry `is_substitution`: the
    marker that lets it express a substitution ("Almond milk for dairy"); order
    lines record their selections of it, with the delta snapshotted at intake (5.1).
    Returns the flushed `RecipeVersion`; its `lines` are loaded, and
    `Recipe.current_version_id` now points at it.

    Every rejection raises `DomainError` before anything is written: no `RecipeVersion`
    row, no `RecipeLine` row, no modifier row, no repoint (conformance #3). A saved
    version is never edited or deleted (INV-3).
    """
    batch = _whole_number("plates_per_batch", plates_per_batch, minimum=1)  # FR-008: a batch yields >= 1 plate
    price = _whole_number("selling_price_cents", selling_price_cents, minimum=0)  # FR-011: margin input
    parsed_lines = _parse_lines(lines)
    parsed_modifiers = _parse_modifiers(modifiers)

    with begin_immediate(session):
        recipe = session.get(Recipe, recipe_id)
        if recipe is None:
            raise DomainError(NOT_FOUND, f"recipe {recipe_id} does not exist")

        # Duplicate lines are refused at input: two rows for one ingredient (or one
        # dish) make both the projection and the logged deduction ambiguous about
        # which quantity counts, and for a dish the two quantities could even name
        # different versions of it.
        first_position: dict[tuple[LineKind, int], int] = {}
        ingredients: dict[int, Ingredient] = {}
        sub_recipes: dict[int, RecipeVersion] = {}
        for position, (kind, reference, _) in enumerate(parsed_lines, start=1):
            if (kind, reference) in first_position:
                name = (
                    ingredients[reference].name
                    if kind == "ingredient"
                    else sub_recipes[reference].recipe.name
                )
                raise DomainError(
                    VALIDATION_ERROR,
                    f"{name} appears on more than one line of this recipe; put its quantities on one line",
                    [f"line {first_position[(kind, reference)]} and line {position} both list {name}"],
                )

            if kind == "ingredient":
                ingredient = session.get(Ingredient, reference)
                if ingredient is None:
                    raise DomainError(
                        NOT_FOUND, f"line {position} names ingredient {reference}, which does not exist"
                    )
                ingredients[reference] = ingredient
            else:
                dish = session.get(Recipe, reference)
                if dish is None:
                    raise DomainError(NOT_FOUND, f"line {position} names recipe {reference}, which does not exist")
                # A sub-recipe line snapshots the version in force now: the dish must
                # already be saved, and saving it again later cannot reprice this
                # version (INV-3, FR-010).
                current = dish.current_version
                if current is None:
                    raise DomainError(
                        VALIDATION_ERROR,
                        f"line {position} names recipe {dish.name!r}, which has no saved version yet",
                        [f"save {dish.name} before using it as a sub-recipe"],
                    )
                sub_recipes[reference] = current
            first_position[(kind, reference)] = position

        # FR-014 / INV-7 over the *expanded* recipe: a nested dish is only savable if
        # every ingredient it is finally made of has a recorded price. Naming the
        # deepest ingredient is the point — "Eggs" is the thing to buy, not "Crepa base".
        sources: list[tuple[Ingredient | None, RecipeVersion | None, int]] = [
            (
                ingredients[reference] if kind == "ingredient" else None,
                sub_recipes[reference] if kind == "recipe" else None,
                quantity,
            )
            for kind, reference, quantity in parsed_lines
        ]
        leaves = flatten_candidate(session, sources, batch, recipe.name)
        unpriced = [
            ingredient
            for ingredient in ingredients_by_id(session, leaves).values()
            if not _has_recorded_price(session, ingredient.id)
        ]
        if unpriced:
            names = ", ".join(ingredient.name for ingredient in unpriced)
            raise DomainError(
                MISSING_PRICE,
                f"recipe line{'' if len(unpriced) == 1 else 's'} for {names} cannot be saved: no unit cost is recorded",
                [
                    f"{ingredient.name}: record a receipt or a price before saving this recipe (FR-014)"
                    for ingredient in unpriced
                ],
            )

        # Modifier consumption rows name ingredients like lines do, and are resolved
        # inside the transaction for the same reason: an unknown id is a 404, and
        # nothing is written until every row has been validated. The rows are exempt
        # from the price rule above (design D6 keeps modifier consumption out of
        # costing), so no FR-014 check applies to them.
        for group_name, options in parsed_modifiers:
            for option_name, _delta, consumption, _is_substitution in options:
                for ingredient_id, _quantity in consumption:
                    if session.get(Ingredient, ingredient_id) is None:
                        raise DomainError(
                            NOT_FOUND,
                            f"modifier group {group_name!r} option {option_name!r} names ingredient {ingredient_id}, which does not exist",
                        )

        latest_version = session.scalar(
            select(RecipeVersion.version)
            .where(RecipeVersion.recipe_id == recipe.id)
            .order_by(RecipeVersion.version.desc())
            .limit(1)
        )
        version = RecipeVersion(
            recipe_id=recipe.id,
            version=(latest_version or 0) + 1,  # INV-3: appends, never reuses a number
            plates_per_batch=batch,
            selling_price_cents=price,
        )
        session.add(version)
        session.flush()  # version.id is needed by the lines
        for kind, reference, quantity in parsed_lines:
            session.add(
                RecipeLine(
                    recipe_version_id=version.id,
                    ingredient_id=reference if kind == "ingredient" else None,
                    sub_recipe_version_id=sub_recipes[reference].id if kind == "recipe" else None,
                    quantity_per_batch=quantity,
                )
            )

        # Modifier groups and options are snapshotted onto this version: new rows on
        # every save, never repointed, so an edit leaves earlier versions and the
        # order lines that reference them untouched (order-modifiers spec, design D6,
        # INV-3).
        for group_name, options in parsed_modifiers:
            group_row = ModifierGroup(recipe_version_id=version.id, name=group_name)
            session.add(group_row)
            session.flush()  # the group's id is needed by its options
            for option_name, delta, consumption, is_substitution in options:
                option_row = ModifierOption(
                    modifier_group_id=group_row.id,
                    name=option_name,
                    price_delta_cents=delta,
                    is_substitution=is_substitution,
                )
                session.add(option_row)
                session.flush()  # the option's id is needed by its consumption rows
                for ingredient_id, quantity in consumption:
                    session.add(
                        ModifierOptionIngredient(
                            modifier_option_id=option_row.id,
                            ingredient_id=ingredient_id,
                            quantity_per_batch=quantity,
                        )
                    )
        recipe.current_version_id = version.id
        session.flush()
        return version


def requirements(session: Session, recipe_version: RecipeVersion, plates: int) -> dict[str, object]:
    """What `plates` plates of this version need, and what it costs at today's prices.

    Nested dishes are expanded to the ingredients they are made of: `required` lists
    flour, milk and eggs, never "2 plates of Crepa base", because a dish has no stock
    balance and the cook can only buy ingredients. An ingredient that arrives both
    directly and through a nested dish is listed once with the two quantities summed,
    which is exactly the one deduction the run will book.

    Each quantity is `ceil(quantity_per_batch × plates ÷ plates_per_batch)` in the
    ingredient's minor unit — `units.ceil_quantity`, the identical rule the production
    logger uses (INV-6), applied at every level of nesting — so the projection equals
    what logging will actually take. `estimated_cost` sums each leaf's already-rounded
    cost (research R3), never the unrounded product.

    Returns the contract shape in the contract's key order:
    `{plates, batches, required: [{ingredient_id, quantity}], estimated_cost}`.
    """
    plate_count = _whole_number("plates", plates, minimum=1)

    now = utc_now()
    leaves = flatten_version(session, recipe_version, plate_count, round_up=True)
    ingredients = ingredients_by_id(session, leaves)

    required: list[dict[str, object]] = []
    total_cents = 0
    for ingredient_id, quantity in leaves.items():
        ingredient = ingredients.get(ingredient_id)
        if ingredient is None:
            raise DomainError(NOT_FOUND, f"recipe line names ingredient {ingredient_id}, which does not exist")
        # Cannot happen through `save_version` (FR-014), but a projection must
        # never price a line from nothing (INV-7): `costing.line_cost_at` refuses.
        total_cents += line_cost_at(session, ingredient, quantity, now)
        required.append(
            {"ingredient_id": ingredient_id, "quantity": format_quantity(quantity, ingredient.unit_of_measure)}
        )

    batches = float((Decimal(plate_count) / Decimal(recipe_version.plates_per_batch)).quantize(Decimal("0.01")))
    return {
        "plates": plate_count,
        "batches": batches,  # exact fraction, e.g. 2.33 for 7 plates of a 3-plate batch
        "required": required,
        "estimated_cost": format_cents(total_cents),
    }
