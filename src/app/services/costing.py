"""Costing: the effective-dated price read and the batch/plate/margin arithmetic
(T041; FR-009, FR-010, FR-011; INV-2, INV-5, INV-6; research R3, R4).

Two rules live here and nowhere else:

* **which price applies** — the append-only `ingredient_price` history is read by the
  greatest `effective_from` at or before the instant the caller names (FR-009, INV-5).
  `effective_from` is inclusive, so a price is in force at its own timestamp; because
  rows are never updated or deleted (INV-2), two rows sharing an instant are resolved
  by write order, the later append winning. Costing is a pure read: it writes no price
  row, no movement, no version, so costing the same version twice at the same instant
  returns the same number (INV-5: an already-costed figure does not move when a new
  receipt is recorded).
* **what it costs** — every line is priced in whole cents *before* anything is summed
  (`round_half_up(unit_cost_cents × quantity_minor ÷ UNIT_SCALE)`, research R3), the
  batch total is the sum of those already-rounded line values, and the plate figure is
  `round_half_up(batch ÷ plates_per_batch)` (INV-6). Money rounds half-up; consumed
  quantities round up elsewhere (`units.ceil_quantity`), and costing never touches a
  stored quantity — a batch is priced at its stored `quantity_per_batch`.

`margin` is derived, never stored: `selling_price_cents − cost_per_plate`, and it is
reported as a negative number when the dish loses money (FR-011). A line whose
ingredient has no price row in force at the instant is refused with `MISSING_PRICE`,
naming the ingredient (FR-014, INV-7) — crePOS never books a cost it was not given.
"""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import MISSING_PRICE, NOT_FOUND, DomainError
from app.models.ingredient import Ingredient, IngredientPrice
from app.models.recipe import RecipeVersion
from app.times import format_timestamp
from app.units import UNIT_SCALE, format_quantity, round_half_up


@dataclass(frozen=True)
class VersionCost:
    """A version's batch cost, plate cost and margin at one instant, in whole cents.

    `margin_cents` may be negative — a loss-making dish is shown as a loss (FR-011).
    """

    batch_cents: int
    plate_cents: int
    margin_cents: int


def price_at(session: Session, ingredient_id: int, at: datetime) -> int | None:
    """The `unit_cost_cents` in force for `ingredient_id` at `at` (FR-009, INV-5).

    `None` means no price row is effective then, which is the only case a caller has to
    handle: an ingredient nobody has ever bought cannot be costed (FR-014).
    """
    return session.scalar(
        select(IngredientPrice.unit_cost_cents)
        .where(IngredientPrice.ingredient_id == ingredient_id, IngredientPrice.effective_from <= at)
        .order_by(IngredientPrice.effective_from.desc(), IngredientPrice.id.desc())
        .limit(1)
    )


def line_cost_cents(unit_cost_cents: int, quantity_minor: int, unit: str) -> int:
    """One line's cost: a quantity in minor units priced in whole cents, halves up (research R3).

    `UNIT_SCALE[unit]` converts the minor unit back to a full unit of measure
    (kg -> 1 000 000 mg, L -> 1 000 mL, pieces -> 1), so the price is per full unit.
    """
    return round_half_up(unit_cost_cents * quantity_minor, UNIT_SCALE[unit])


def line_cost_at(session: Session, ingredient: Ingredient, quantity_minor: int, at: datetime) -> int:
    """Cost `quantity_minor` minor units of `ingredient` at the price in force at `at`.

    Refusing when no price row applies is the point (FR-014, INV-7): the error names the
    ingredient and the quantity so the cook can record the price instead of being shown
    a number that came from nowhere.
    """
    unit_cost = price_at(session, ingredient.id, at)
    if unit_cost is None:
        raise DomainError(
            MISSING_PRICE,
            f"{ingredient.name} has no unit cost in force at {format_timestamp(at)}, so its "
            f"{format_quantity(quantity_minor, ingredient.unit_of_measure)} cannot be costed (FR-014)",
        )
    return line_cost_cents(unit_cost, quantity_minor, ingredient.unit_of_measure)


def _resolve_version(session: Session, recipe_version: RecipeVersion | int) -> RecipeVersion:
    """The version object, given either the row or its id (FR-010)."""
    if isinstance(recipe_version, int):
        version = session.get(RecipeVersion, recipe_version)
        if version is None:
            raise DomainError(NOT_FOUND, f"recipe version {recipe_version} does not exist")
        return version
    return recipe_version


def version_cost(session: Session, recipe_version: RecipeVersion | int, at: datetime) -> VersionCost:
    """Batch cost, plate cost and margin for a recipe version at the prices in force at `at`.

    `at` is the moment the prices are read from: the API passes "now" for the current
    version and each version's own `created_at` for the history, which is what keeps
    version 1 at the flour price it was saved at after the price changes (FR-010,
    research R4). Line quantities are the stored `quantity_per_batch`, priced and then
    rounded half-up — never rounded up, which is a rule for consumed quantities only
    (INV-6).
    """
    version = _resolve_version(session, recipe_version)

    batch_cents = sum(
        line_cost_at(session, line.ingredient, line.quantity_per_batch, at) for line in version.lines
    )
    plate_cents = round_half_up(batch_cents, version.plates_per_batch)
    return VersionCost(
        batch_cents=batch_cents,
        plate_cents=plate_cents,
        margin_cents=version.selling_price_cents - plate_cents,
    )
