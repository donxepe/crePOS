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
* one ingredient may not appear on two lines of the same version;
* every line's ingredient must already have an `IngredientPrice` row, otherwise the
  save is refused naming that ingredient (FR-014): cost is never computed from a
  price nobody recorded.

`requirements(session, recipe_version, plates)` answers "what do N plates take?" with
`units.ceil_quantity` — the same round-up rule the production logger uses (INV-6) — so
the projection is exactly what logging will deduct, never "whole batches rounded up".
Its cost sums already-rounded line values at the prices in force now (research R3).

`version_cost(session, recipe_version, at)` is the same arithmetic for a whole batch,
read at whatever moment the caller names: the API uses it for the recipe header ("now")
and for each row of the version history (that version's `created_at`), so no second
cost formula exists for the UI to disagree with (FR-010, research R4).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import begin_immediate
from app.errors import MISSING_PRICE, NOT_FOUND, VALIDATION_ERROR, DomainError
from app.models import utc_now
from app.models.ingredient import Ingredient, IngredientPrice
from app.models.recipe import Recipe, RecipeLine, RecipeVersion
from app.services.stock import price_in_force
from app.times import format_timestamp
from app.units import (
    UNIT_SCALE,
    ceil_quantity,
    format_cents,
    format_quantity,
    round_half_up,
)


@dataclass(frozen=True)
class VersionCost:
    """What one batch and one plate of a version cost at a given moment, in whole cents."""

    batch_cents: int
    plate_cents: int


def _line_cost_cents(unit_cost_cents: int, quantity_minor: int, unit: str) -> int:
    """One line's cost: its quantity priced in minor units, half-up to whole cents (research R3)."""
    return round_half_up(unit_cost_cents * quantity_minor, UNIT_SCALE[unit])


def _unit_of(line: RecipeLine) -> str:
    return line.ingredient.unit_of_measure


def _line_cost_at(session: Session, line: RecipeLine, quantity_minor: int, at: datetime) -> int:
    """One line's cost for `quantity_minor` minor units, priced at the cost in force at `at`.

    Refusing when no price row applies (FR-014, INV-7) is the point: crePOS never
    invents a number for an ingredient nobody has bought.
    """
    unit_cost = price_in_force(session, line.ingredient_id, at)
    if unit_cost is None:
        raise DomainError(
            MISSING_PRICE,
            f"{line.ingredient.name} has no unit cost in force at {format_timestamp(at)}, "
            f"so its {format_quantity(quantity_minor, _unit_of(line))} cannot be costed (FR-014)",
        )
    return _line_cost_cents(unit_cost, quantity_minor, _unit_of(line))


def version_cost(session: Session, recipe_version: RecipeVersion, at: datetime) -> VersionCost:
    """The cost of a version's batch and plate at the prices in force at `at` (FR-010, research R4).

    Every line is rounded to whole cents before it is summed, so the batch total is the
    sum of the costs a cook can actually see, never the unrounded product (research R3).
    The plate figure divides that total by the version's own `plates_per_batch`, halves
    rounding up — the same rule every money figure in crePOS uses.

    `at` is the moment the prices are read from: the API passes "now" for the recipe
    header and each version's `created_at` for the history, which is what makes an old
    version keep the price it was costed at (contracts/http-api.md §Recipes).
    """
    batch_cents = sum(_line_cost_at(session, line, line.quantity_per_batch, at) for line in recipe_version.lines)
    return VersionCost(
        batch_cents=batch_cents,
        plate_cents=round_half_up(batch_cents, recipe_version.plates_per_batch),
    )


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
        "lines": [
            {
                "ingredient_id": line.ingredient_id,
                "name": line.ingredient.name,
                "unit_of_measure": line.ingredient.unit_of_measure,
                "quantity_per_batch": format_quantity(line.quantity_per_batch, line.ingredient.unit_of_measure),
            }
            for line in recipe_version.lines
        ],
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


def _whole_number(name: str, value: object, *, minimum: int) -> int:
    """A field the contract stores as a whole number, validated before any write.

    A float or a bool is not one (research R3): quantities here are integer minor
    units and money is integer cents, so a value that cannot be written back exactly
    is refused rather than silently rounded.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise DomainError(VALIDATION_ERROR, f"{name} must be a whole number, got {type(value).__name__} ({value!r})")
    if value < minimum:
        raise DomainError(VALIDATION_ERROR, f"{name} must be >= {minimum}, got {value}")
    return value


def _parse_lines(lines: Sequence[object]) -> list[tuple[int, int]]:
    """The line payloads as `(ingredient_id, quantity_per_batch)` pairs, in input order.

    Every line must carry the two contract keys, with quantities as integer minor
    units (data-model.md §RecipeLine: `quantity_per_batch` int > 0).
    """
    if not isinstance(lines, Sequence) or isinstance(lines, (str, bytes)):
        raise DomainError(VALIDATION_ERROR, "lines must be a list of {ingredient_id, quantity_per_batch} objects")
    if not lines:
        # An empty version is a zero-cost dish, which corrupts costing (spec edge case).
        raise DomainError(VALIDATION_ERROR, "a recipe version needs at least one ingredient line")

    parsed: list[tuple[int, int]] = []
    for position, line in enumerate(lines, start=1):
        if not isinstance(line, Mapping):
            raise DomainError(
                VALIDATION_ERROR,
                f"line {position} must be an object with ingredient_id and quantity_per_batch, got {type(line).__name__}",
            )
        if "ingredient_id" not in line or "quantity_per_batch" not in line:
            raise DomainError(VALIDATION_ERROR, f"line {position} is missing ingredient_id or quantity_per_batch")
        ingredient_id = _whole_number(f"line {position} ingredient_id", line["ingredient_id"], minimum=1)
        quantity = _whole_number(f"line {position} quantity_per_batch", line["quantity_per_batch"], minimum=1)
        parsed.append((ingredient_id, quantity))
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
) -> RecipeVersion:
    """Append a new version of `recipe_id` and make it the current one (FR-006, FR-007).

    `lines` is a sequence of `{"ingredient_id": int, "quantity_per_batch": int}`, with
    quantities in integer minor units. Returns the flushed `RecipeVersion`; its `lines`
    are loaded, and `Recipe.current_version_id` now points at it.

    Every rejection raises `DomainError` before anything is written: no `RecipeVersion`
    row, no `RecipeLine` row, no repoint (conformance #3). A saved version is never
    edited or deleted (INV-3).
    """
    batch = _whole_number("plates_per_batch", plates_per_batch, minimum=1)  # FR-008: a batch yields >= 1 plate
    price = _whole_number("selling_price_cents", selling_price_cents, minimum=0)  # FR-011: margin input
    parsed_lines = _parse_lines(lines)

    with begin_immediate(session):
        recipe = session.get(Recipe, recipe_id)
        if recipe is None:
            raise DomainError(NOT_FOUND, f"recipe {recipe_id} does not exist")

        # Duplicate lines are refused at input: two rows for one ingredient make both
        # the projection and the logged deduction ambiguous about which quantity counts.
        first_position: dict[int, int] = {}
        ingredients: dict[int, Ingredient] = {}
        for position, (ingredient_id, _) in enumerate(parsed_lines, start=1):
            if ingredient_id in first_position:
                name = ingredients[ingredient_id].name
                raise DomainError(
                    VALIDATION_ERROR,
                    f"{name} appears on more than one line of this recipe; put its quantities on one line",
                    [f"line {first_position[ingredient_id]} and line {position} both list {name}"],
                )
            ingredient = session.get(Ingredient, ingredient_id)
            if ingredient is None:
                raise DomainError(NOT_FOUND, f"line {position} names ingredient {ingredient_id}, which does not exist")
            first_position[ingredient_id] = position
            ingredients[ingredient_id] = ingredient

        # FR-014: name every unpriced ingredient, not just the first, so the fix is
        # obvious in one message.
        unpriced = [ingredient for ingredient in ingredients.values() if not _has_recorded_price(session, ingredient.id)]
        if unpriced:
            names = ", ".join(ingredient.name for ingredient in unpriced)
            raise DomainError(
                MISSING_PRICE,
                f"recipe line{'' if len(unpriced) == 1 else 's'} for {names} cannot be saved: no unit cost is recorded",
                [f"{ingredient.name}: record a receipt or a price before saving this recipe (FR-014)" for ingredient in unpriced],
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
        for ingredient_id, quantity in parsed_lines:
            session.add(RecipeLine(recipe_version_id=version.id, ingredient_id=ingredient_id, quantity_per_batch=quantity))
        recipe.current_version_id = version.id
        session.flush()
        return version


def requirements(session: Session, recipe_version: RecipeVersion, plates: int) -> dict[str, object]:
    """What `plates` plates of this version need, and what it costs at today's prices.

    Each quantity is `ceil(quantity_per_batch × plates ÷ plates_per_batch)` in the
    ingredient's minor unit — `units.ceil_quantity`, the identical rule the production
    logger uses (INV-6), so the projection equals what logging will actually take.
    `estimated_cost` sums each line's already-rounded cost (research R3), never the
    unrounded product.

    Returns the contract shape in the contract's key order:
    `{plates, batches, required: [{ingredient_id, quantity}], estimated_cost}`.
    """
    plate_count = _whole_number("plates", plates, minimum=1)

    now = utc_now()
    required: list[dict[str, object]] = []
    total_cents = 0
    for line in recipe_version.lines:
        quantity = ceil_quantity(line.quantity_per_batch, plate_count, recipe_version.plates_per_batch)
        # Cannot happen through `save_version` (FR-014), but a projection must
        # never price a line from nothing (INV-7): `_line_cost_at` refuses.
        total_cents += _line_cost_at(session, line, quantity, now)
        required.append({"ingredient_id": line.ingredient_id, "quantity": format_quantity(quantity, _unit_of(line))})

    batches = float((Decimal(plate_count) / Decimal(recipe_version.plates_per_batch)).quantize(Decimal("0.01")))
    return {
        "plates": plate_count,
        "batches": batches,  # exact fraction, e.g. 2.33 for 7 plates of a 3-plate batch
        "required": required,
        "estimated_cost": format_cents(total_cents),
    }
