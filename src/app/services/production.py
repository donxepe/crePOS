"""The production logger: one run of plates, the lines it consumed, and the
movements that took them out of stock, in a single `BEGIN IMMEDIATE` transaction
(data-model.md §ProductionEntry/§ProductionLine; FR-008, FR-003, INV-1, INV-5, INV-6).

The order of operations *is* the guarantee (INV-1, V-1, conformance #3):

1. resolve the recipe and the version in force at log time — the entry pins that
   version and is never repointed, so a later save cannot rewrite what was made
   (INV-3, FR-007);
2. compute every ingredient's `ceil(quantity_per_batch × plates ÷ plates_per_batch)`
   with `units.ceil_quantity` — the identical rule `services/recipes.py::requirements`
   projects with, so the projection equals what this entry deducts (INV-6,
   conformance #4) — expanding nested dishes into the ingredients they are made of,
   and snapshot the price in force at that same instant (INV-5);
3. check V-1 — "for every line, `IngredientStock.quantity >= quantity_used`" —
   before a single row is written. Any shortfall raises `INSUFFICIENT_STOCK` with
   one `{ingredient_id, name, available, required}` detail per short ingredient
   (contracts/http-api.md §Error format), naming every item, not just the first;
4. only then insert the entry, its lines and one `PRODUCTION_USAGE` movement per
   line, through `services/stock.py::apply_movement` (T019), the one stock mutation
   path, with `source_ref` = the production entry id.

When the run is logged against an order line (`order_line_id`, 5.2), the
consumption is the version's lines **plus** the selected options' ingredient rows
(spec order-modifiers §"Ingredient-consuming modifiers deduct stock", design D6):
each option row scales by the same INV-6 batch rule, merges per ingredient into the
flattened leaves, and prices through the same rule as any recipe line. An unlinked
batch log is unchanged.

`begin_immediate` reuses a transaction the caller already opened, so each
`apply_movement` joins this transaction instead of committing its own: the entry,
its lines and its movements commit together or not at all, and a refusal leaves
no entry, no lines, no movements and no balance change.

Costs are snapshots, never recomputed: `unit_cost_cents` on the line is the price
in force at log time and `total_cost_cents` is the sum of the already-rounded line
values (research R3), so a later price change cannot rewrite a past run (INV-5).
"""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db import begin_immediate
from app.errors import (
    INSUFFICIENT_STOCK,
    MISSING_PRICE,
    NOT_FOUND,
    VALIDATION_ERROR,
    DomainError,
)
from app.models import utc_now
from app.models.ingredient import Ingredient, IngredientStock
from app.models.movement import MovementType
from app.models.order import OrderLine
from app.models.production import ProductionEntry, ProductionLine
from app.models.recipe import Recipe, RecipeVersion
from app.models.user import User
from app.services.costing import (
    flatten_version,
    ingredients_by_id,
    line_cost_cents,
    price_at,
)
from app.services.stock import apply_movement
from app.times import format_timestamp
from app.units import ceil_quantity, format_cents, format_quantity


@dataclass(frozen=True)
class PlannedLine:
    """One line of the run, as it will be booked: quantity and price, before any write."""

    ingredient: Ingredient
    quantity_used: int
    unit_cost_cents: int
    line_cost_cents: int


def _plate_count(value: object) -> int:
    """`plates` as the whole number the contract stores (research R3, `plates >= 1`).

    A float or a bool cannot be written back exactly, and zero plates is not a run.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise DomainError(VALIDATION_ERROR, f"plates must be a whole number, got {type(value).__name__} ({value!r})")
    if value < 1:
        raise DomainError(VALIDATION_ERROR, f"plates must be >= 1, got {value}")
    return value


def _unit_of(ingredient: Ingredient) -> str:
    return ingredient.unit_of_measure


def _plan(
    session: Session,
    version: RecipeVersion,
    plate_count: int,
    at: datetime,
    extra: dict[int, int] | None = None,
) -> list[PlannedLine]:
    """Every line of the run, with its quantity and snapshot price, before anything is written.

    Raises `MISSING_PRICE` for a line whose ingredient has no price in force
    (FR-014: crePOS never invents a number for an ingredient nobody has bought — a
    version saved through `save_version` cannot reach this, but a version row
    written by hand could, and an option's consumption row is exempt from the
    price rule at save time by design D6). `extra` carries the option-consumption
    shares of a linked run (5.2): they merge into the flattened leaves per
    ingredient, so one ingredient is one line however many selections name it —
    `ProductionLine`'s primary key is the entry/ingredient pair — and every line,
    recipe row or option row, prices through the same rule.
    """
    planned: list[PlannedLine] = []
    # Nested dishes are expanded to the ingredients they are made of, so the entry
    # books flour, milk and eggs rather than "plates of Crepa base": a dish has no
    # stock balance, and one deduction per ingredient is what the shelf reconciles
    # against (INV-1). Leaves reached by two paths are summed, and the same
    # `flatten_version` the requirement projection uses decides the quantities (INV-6,
    # conformance #4).
    leaves = flatten_version(session, version, plate_count, round_up=True)
    if extra:
        for ingredient_id, quantity in extra.items():
            leaves[ingredient_id] = leaves.get(ingredient_id, 0) + quantity
    ingredients = ingredients_by_id(session, leaves)
    for ingredient_id, quantity in leaves.items():
        ingredient = ingredients.get(ingredient_id)
        if ingredient is None:
            raise DomainError(NOT_FOUND, f"recipe line names ingredient {ingredient_id}, which does not exist")
        unit_cost = price_at(session, ingredient.id, at)
        if unit_cost is None:
            raise DomainError(
                MISSING_PRICE,
                f"{ingredient.name} has no unit cost in force, so logging production cannot cost "
                f"its {format_quantity(quantity, _unit_of(ingredient))} (FR-014)",
            )
        planned.append(
            PlannedLine(ingredient, quantity, unit_cost, line_cost_cents(unit_cost, quantity, _unit_of(ingredient)))
        )
    return planned


def _option_extra(line: OrderLine, plate_count: int, version: RecipeVersion) -> dict[int, int]:
    """The option-consumption shares a linked run adds (5.2, design D6): every
    selection's ingredient rows, scaled by the INV-6 batch rule — the same rule the
    version's own lines follow — summed per ingredient, because the entry books one
    line per ingredient however many options name it."""
    extra: dict[int, int] = {}
    for selection in line.modifier_selections:
        for row in selection.modifier_option.ingredients:
            share = ceil_quantity(row.quantity_per_batch, plate_count, version.plates_per_batch)
            extra[row.ingredient_id] = extra.get(row.ingredient_id, 0) + share
    return extra


def _shortfalls(session: Session, planned: list[PlannedLine]) -> list[dict[str, object]]:
    """V-1: every line whose quantity is not in stock, in the contract's detail shape.

    The balance is read here, not left to `apply_movement`'s per-row check: the whole
    run must be refused with the complete list of short ingredients before anything
    is written, so the cook sees every missing item at once (V-1, user story 3).
    """
    balances = {
        ingredient_id: quantity
        for ingredient_id, quantity in session.execute(
            select(IngredientStock.ingredient_id, IngredientStock.quantity).where(
                IngredientStock.ingredient_id.in_(line.ingredient.id for line in planned)
            )
        ).all()
    }

    details: list[dict[str, object]] = []
    for line in planned:
        available = balances.get(line.ingredient.id)
        if available is None:
            # 1:1 with `ingredient`, created with it; without it there is no balance to check.
            raise DomainError(NOT_FOUND, f"{line.ingredient.name} has no stock balance row")
        if available < line.quantity_used:
            details.append(
                {
                    "ingredient_id": line.ingredient.id,
                    "name": line.ingredient.name,
                    "available": format_quantity(available, _unit_of(line.ingredient)),
                    "required": format_quantity(line.quantity_used, _unit_of(line.ingredient)),
                }
            )
    return details


def log_production(
    session: Session, recipe_id: int, plates: object, *, user_id: int, order_line_id: int | None = None
) -> ProductionEntry:
    """Log one production run: `plates` plates of the recipe's current version (FR-008).

    `order_line_id`, when given, links the run to the line of an order (5.2): the
    entry then pins the version **the line ordered** — the customer's dish snapshot
    — and its consumption includes the selected options' ingredient rows (design
    D6, spec order-modifiers §"Ingredient-consuming modifiers deduct stock"). An
    unlinked run is unchanged: it pins the recipe's current version.

    Returns the flushed `ProductionEntry` — pinned to the version it was logged
    against (INV-3), with its lines and one `PRODUCTION_USAGE` movement per line
    (`source_ref` = the entry id, INV-1). Raises `DomainError` and writes nothing
    at all when the run is refused: unknown recipe (404), unknown order line or a
    line of another recipe (404), unknown user (400, FR-003), `plates` not a whole
    number >= 1 (400), unpriced line (400, FR-014), or insufficient stock (409,
    V-1) with the per-ingredient shortfalls in `error.details`.
    """
    plate_count = _plate_count(plates)

    with begin_immediate(session):
        recipe = session.get(Recipe, recipe_id)
        if recipe is None:
            raise DomainError(NOT_FOUND, f"recipe {recipe_id} does not exist")
        if session.get(User, user_id) is None:
            raise DomainError(
                VALIDATION_ERROR,
                f"user {user_id} does not exist; every production entry must be attributed (FR-003)",
            )

        # The line is the customer's dish snapshot (5.2): a linked run pins the
        # version the line ordered and expands its consumption with the selected
        # options' ingredient rows (design D6); an unlinked run pins the recipe's
        # current version, unchanged.
        line = session.get(OrderLine, order_line_id) if order_line_id is not None else None
        if order_line_id is not None:
            if line is None:
                raise DomainError(NOT_FOUND, f"order line {order_line_id} does not exist")
            version = line.recipe_version
            if version.recipe_id != recipe.id:
                raise DomainError(
                    NOT_FOUND,
                    f"order line {line.id} is a line of recipe {version.recipe_id}, not recipe {recipe.id}",
                )
            extra = _option_extra(line, plate_count, version)
        else:
            version = recipe.current_version
            if version is None:
                # Not reachable through the API or the CLI: a recipe is created with version 1.
                raise DomainError(NOT_FOUND, f"recipe {recipe.id} has no saved version to log production against")
            extra = None

        # One instant for the whole run: the quantities, the prices and the entry's
        # timestamp are taken together, so the line costs and the movement snapshots
        # cannot disagree (INV-5).
        now = utc_now()
        planned = _plan(session, version, plate_count, now, extra)

        shortfalls = _shortfalls(session, planned)
        if shortfalls:
            plural = "ingredient" if len(shortfalls) == 1 else "ingredients"
            raise DomainError(
                INSUFFICIENT_STOCK,
                f"Cannot log production: stock insufficient for {len(shortfalls)} {plural}.",
                shortfalls,
            )

        entry = ProductionEntry(
            recipe_version_id=version.id,
            order_line_id=order_line_id,
            plates=plate_count,
            user_id=user_id,
            created_at=now,
            # INV-5 / research R3: the total sums already-rounded line values, never the raw products.
            total_cost_cents=sum(line.line_cost_cents for line in planned),
        )
        session.add(entry)
        session.flush()  # entry.id is the `source_ref` every movement carries

        for line in planned:
            session.add(
                ProductionLine(
                    production_entry_id=entry.id,
                    ingredient_id=line.ingredient.id,
                    quantity_used=line.quantity_used,
                    unit_cost_cents=line.unit_cost_cents,
                    line_cost_cents=line.line_cost_cents,
                )
            )
            # The single mutation path (T019) applies INV-4 again inside this same
            # transaction: it re-reads the price in force under the write lock and
            # books the snapshot this entry was costed from.
            apply_movement(
                session,
                line.ingredient.id,
                MovementType.PRODUCTION_USAGE,
                -line.quantity_used,
                user_id=user_id,
                source_ref=str(entry.id),
            )

        return entry


def production_row(entry: ProductionEntry, recipe_name: str) -> dict[str, object]:
    """One logged run, in the shape the API answers and the production page prints.

    Nothing here is recomputed: `quantity_used`, `unit_cost` and `line_cost` are the
    snapshots the entry was written with, so a later save or price change cannot
    rewrite a past run (INV-5, INV-6), and the version the entry pinned is the one it
    was logged against (INV-3, FR-007). Quantities render as the contract's 3 dp
    strings in the ingredient's unit and money as 2 dp strings (research R3).

    `order_line_id` is null for a batch log and names the order line a linked run
    was logged against (5.2).

    `recipe_name` is passed in rather than walked from the relationship: `ProductionEntry`
    links to the version, and the version's dish is a join the caller already has.
    """
    version = entry.recipe_version
    return {
        "id": entry.id,
        "recipe_id": version.recipe_id,
        "recipe_name": recipe_name,
        "version": version.version,
        "recipe_version_id": entry.recipe_version_id,
        "order_line_id": entry.order_line_id,
        "plates": entry.plates,
        "user": {
            "id": entry.user.id,
            "login_name": entry.user.login_name,
            "display_name": entry.user.display_name,
        },
        "created_at": format_timestamp(entry.created_at),
        "total_cost": format_cents(entry.total_cost_cents),
        "lines": [
            {
                "ingredient_id": line.ingredient_id,
                "name": line.ingredient.name,
                "unit_of_measure": line.ingredient.unit_of_measure,
                "quantity_used": format_quantity(line.quantity_used, line.ingredient.unit_of_measure),
                "unit_cost": format_cents(line.unit_cost_cents),
                "line_cost": format_cents(line.line_cost_cents),
            }
            for line in entry.lines
        ],
    }


def list_production(
    session: Session,
    *,
    from_at: datetime | None = None,
    to_at: datetime | None = None,
) -> list[dict[str, object]]:
    """Every logged run, newest first, optionally bracketed by a window (FR-008).

    The window is applied in the query, not by the caller, and both bounds are
    inclusive: `from_at` and `to_at` are already instants in naive UTC, which is how
    `created_at` is stored (`app.models.utc_now`, `app.times`). Lines and ingredients
    are loaded with the entries, so the log renders without a query per row.
    """
    query = (
        select(ProductionEntry, Recipe.name)
        .join(RecipeVersion, RecipeVersion.id == ProductionEntry.recipe_version_id)
        .join(Recipe, Recipe.id == RecipeVersion.recipe_id)
        .options(
            selectinload(ProductionEntry.recipe_version),
            selectinload(ProductionEntry.user),
            selectinload(ProductionEntry.lines).joinedload(ProductionLine.ingredient),
        )
    )
    if from_at is not None:
        query = query.where(ProductionEntry.created_at >= from_at)
    if to_at is not None:
        query = query.where(ProductionEntry.created_at <= to_at)

    rows = session.execute(query.order_by(ProductionEntry.created_at.desc(), ProductionEntry.id.desc())).all()
    return [production_row(entry, name) for entry, name in rows]
