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

* **what a nested dish costs** — a recipe line names another recipe, and this module
  is the only place that nesting is resolved (`flatten_version`, `flatten_candidate`).
  A dish that takes a crepe base is costed as the flour, milk and eggs that crepe base
  is made of, priced at the instant the caller names; the sub-recipe's *version* is
  snapshotted on the line, so editing the sub-recipe later cannot reprice a version
  that was already saved (FR-010, INV-3), exactly as a price row cannot. Nesting is
  acyclic by construction — a version can only reference versions created before it.

`margin` is derived, never stored: `selling_price_cents − cost_per_plate`, and it is
reported as a negative number when the dish loses money (FR-011). A line whose
ingredient has no price row in force at the instant is refused with `MISSING_PRICE`,
naming the ingredient (FR-014, INV-7) — crePOS never books a cost it was not given.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import MISSING_PRICE, NOT_FOUND, VALIDATION_ERROR, DomainError
from app.models.ingredient import Ingredient, IngredientPrice
from app.models.recipe import RecipeVersion
from app.times import format_timestamp
from app.units import UNIT_SCALE, ceil_quantity, format_quantity, round_half_up

# How many levels of nesting a recipe may go through. Nesting is acyclic by
# construction (a version can only reference versions created before it, see
# `RecipeLine`), so this is a guard against a pathological chain, not a cycle
# check: past it, the expansion is refused rather than run away with a request.
MAX_RECIPE_DEPTH = 10

# One line of a version, read as its source: an ingredient, or a sub-recipe version.
LineSource = tuple[Ingredient | None, RecipeVersion | None, int]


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


def _line_sources(version: RecipeVersion) -> list[LineSource]:
    """A version's lines as `(ingredient, sub-recipe version, quantity_per_batch)` triples."""
    return [(line.ingredient, line.sub_recipe_version, line.quantity_per_batch) for line in version.lines]


def _share(quantity_per_batch: int, plates: int, plates_per_batch: int, *, round_up: bool) -> int:
    """One line's share of `plates` plates, under the caller's rounding rule.

    `ceil_quantity` is what a run takes out of stock (INV-6); `round_half_up` is what a
    stored batch is worth. At `plates == plates_per_batch` both return the stored
    quantity exactly, so costing a batch never invents a rounding residue.
    """
    return (
        ceil_quantity(quantity_per_batch, plates, plates_per_batch)
        if round_up
        else round_half_up(quantity_per_batch * plates, plates_per_batch)
    )


def _expand(
    session: Session,
    sources: Sequence[LineSource],
    plates: int,
    plates_per_batch: int,
    *,
    round_up: bool,
    depth: int,
    trail: tuple[str, ...],
) -> dict[int, int]:
    """Leaf ingredient minor-unit quantities for `plates` plates of `sources`.

    `sources` are the lines of one version and `plates_per_batch` is that version's
    batch size. A sub-recipe line contributes its `quantity_per_batch` plates of the
    dish it names, which are expanded against that dish's own snapshotted version, so
    a "morra basica" is finally counted as flour, milk, eggs, strawberries and nutella.

    Leaves arriving from two paths (flour both directly and inside the crepe base) are
    summed, because stock is one balance and one deduction has to cover both.

    `round_up` selects the rule, and every caller must use the same one:
    `units.ceil_quantity` for what a run will take out of stock (INV-6), and
    `round_half_up` for what a stored batch is worth. At `plates == plates_per_batch`
    both return the stored quantity exactly, so costing a batch never invents a
    rounding residue.

    Keys are kept in first-seen order, so a projection lists ingredients in the order
    the recipe lists them rather than in an order that changes with the nesting.
    """
    leaves: dict[int, int] = {}
    for ingredient, sub_version, quantity_per_batch in sources:
        if ingredient is not None:
            leaves[ingredient.id] = leaves.get(ingredient.id, 0) + _share(
                quantity_per_batch, plates, plates_per_batch, round_up=round_up
            )
            continue

        if sub_version is None:
            # Unreachable through `save_version` (which resolves the sub-recipe before
            # writing) or the `RecipeLine` CHECK; a hand-written row is a broken database.
            raise DomainError(
                NOT_FOUND,
                f"{trail[-1]} has a line with neither an ingredient nor a sub-recipe",
            )
        if depth >= MAX_RECIPE_DEPTH:
            raise DomainError(
                VALIDATION_ERROR,
                f"{' -> '.join(trail)} nests {MAX_RECIPE_DEPTH} recipes deep, which crePOS refuses to expand",
                ["flatten the deepest dish into direct ingredient lines instead"],
            )
        # The line says how many plates of the nested dish a *batch* takes; `plates`
        # plates of this version take that share of them, rounded by the caller's rule.
        # Only then is the nested dish expanded, so rounding happens once per level and
        # a 1-plate run of a 4-plate batch never takes a whole batch of the base.
        nested_plates = _share(quantity_per_batch, plates, plates_per_batch, round_up=round_up)
        nested = _expand(
            session,
            _line_sources(sub_version),
            nested_plates,
            sub_version.plates_per_batch,
            round_up=round_up,
            depth=depth + 1,
            trail=(*trail, sub_version.recipe.name),
        )
        for ingredient_id, quantity in nested.items():
            leaves[ingredient_id] = leaves.get(ingredient_id, 0) + quantity
    return leaves


def flatten_version(
    session: Session, recipe_version: RecipeVersion | int, plates: int, *, round_up: bool
) -> dict[int, int]:
    """Leaf ingredient quantities for `plates` plates of a version, nested dishes expanded.

    Returns `{ingredient_id: minor_units}`, ordered by first appearance. This is the
    only place a recipe's nesting is resolved, so the requirement projection, the
    logged deduction and the cost of a dish are the same expansion of the same lines
    (SC-002): what the screen says a plate needs is exactly what logging takes.
    """
    version = _resolve_version(session, recipe_version)
    return _expand(
        session,
        _line_sources(version),
        plates,
        version.plates_per_batch,
        round_up=round_up,
        depth=0,
        trail=(version.recipe.name,),
    )
def flatten_candidate(
    session: Session, sources: Sequence[LineSource], plates_per_batch: int, recipe_name: str
) -> dict[int, int]:
    """Leaf quantities for one batch of a version that has not been written yet.

    `save_version` needs to know what a proposed version is really made of before it
    commits: that is what lets it refuse a nesting whose deepest ingredient has no
    price (FR-014) instead of writing a dish that cannot be costed.
    """
    return _expand(
        session,
        sources,
        plates_per_batch,
        plates_per_batch,
        round_up=False,
        depth=0,
        trail=(recipe_name,),
    )

def ingredients_by_id(session: Session, ingredient_ids: Sequence[int]) -> dict[int, Ingredient]:
    """Every ingredient a flattened version needs, in one read (keyed by id)."""
    if not ingredient_ids:
        return {}
    return {
        ingredient.id: ingredient
        for ingredient in session.execute(select(Ingredient).where(Ingredient.id.in_(list(ingredient_ids)))).scalars()
    }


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

    # Nesting is resolved here and nowhere else: a dish that takes a crepe base is
    # costed as the flour, milk and eggs that crepe base is made of, priced at `at`.
    leaves = flatten_version(session, version, version.plates_per_batch, round_up=False)
    ingredients = ingredients_by_id(session, leaves)
    batch_cents = sum(
        line_cost_at(session, ingredients[ingredient_id], quantity, at) for ingredient_id, quantity in leaves.items()
    )
    plate_cents = round_half_up(batch_cents, version.plates_per_batch)
    return VersionCost(
        batch_cents=batch_cents,
        plate_cents=plate_cents,
        margin_cents=version.selling_price_cents - plate_cents,
    )
