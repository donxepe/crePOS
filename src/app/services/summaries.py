"""The period summary: four figures read straight off the ledger (T044; FR-012, INV-5).

`period_summary` answers exactly the four sections `contracts/http-api.md` names —
production cost per dish, waste, movement totals, ending stock value — and nothing
else, so the payload a client reads is the shape the contract guarantees
(conformance #1). Every figure is integer cents or integer minor units until the last
line of each row, where `units.format_cents` / `units.format_quantity` renders it; no
float is computed anywhere (research R3).

Where each number comes from, and why it cannot move:

* **production cost per dish** — the `total_cost_cents` each `ProductionEntry` was
  *written with*, summed per dish and per plate count. It is never re-derived from the
  price table: an entry logged at 5.00/kg butter still reads 3.06 after a 9.00/kg
  price row is appended (INV-5), so the dish row is exactly the sum of the costs the
  production log already shows for those runs.
* **waste** — the `WASTE` rows in the window, grouped by ingredient: quantity is the
  sum of their signed quantities taken unsigned, value the sum of the entry-time
  snapshot each delta was booked at. `PRODUCTION_USAGE` is a different movement type,
  so the butter a run consumed never lands in the waste section and the butter thrown
  away never lands in the dish's cost (spec edge case "Waste vs usage").
* **movement totals** — the same rows bucketed by the four types, each total the sum of
  that row's rounded cent value. They are money, not quantity: 5 kg cannot be added to
  3 L, so a quantity total is not defined. They are unsigned, because a period report
  asks "how much stock moved in this window", not "what did the balance do": a −0.200
  kg correction contributes 1.00, not −1.00.
* **ending stock value** — the balance on the shelf now, priced at the price in force
  now (the `services/costing.py::price_at` rule, read for every ingredient in one
  query). This is the one section INV-5 does not freeze (FR-012: "ending stock value at
  current prices"): appending a price row moves it while the dish rows, the waste
  section and the movement totals stay put.

Rounding is the same rule at every site: `round_half_up(unit_cost_cents ×
|quantity_signed| ÷ UNIT_SCALE)` per row, then whole cents summed — totals sum
already-rounded values, never raw products (research R3).

`price_unknown` rows (possible only for waste and correction, since recipe lines are
blocked by FR-014) have no snapshot to add, so they contribute 0 cents to every money
figure; the waste rows carry the flag so the reports page (T046) can print them as
unpriced rather than as free.

Window bounds are instants in naive UTC — the shape `created_at` is stored in — and
both are inclusive; turning a bare `?from=2026-11-22` query parameter into that day's
first and last microsecond is the HTTP layer's job, as `api/production.py` already does
for the log. Omitting a bound leaves that side open.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import case, func, literal, select
from sqlalchemy.orm import Session

from app.models import utc_now
from app.models.ingredient import Ingredient, IngredientPrice, IngredientStock
from app.models.movement import MovementType, StockMovement
from app.models.production import ProductionEntry
from app.models.recipe import Recipe, RecipeVersion
from app.times import format_timestamp
from app.units import UNIT_SCALE, format_cents, format_quantity, round_half_up

# A movement as the report needs it: (type, signed quantity, snapshot cost,
# unpriced flag, ingredient name, ingredient unit, entry time). The timestamp is
# not used by the four contract figures; it is what lets the reports page name the
# row it is calling unpriced (T046).
MovementRow = tuple[MovementType, int, int, bool, str, str, datetime]

# The contract's four total keys, in the order the contract lists them.
TOTAL_KEYS: tuple[tuple[str, MovementType], ...] = (
    ("received", MovementType.RECEIPT),
    ("produced", MovementType.PRODUCTION_USAGE),
    ("wasted", MovementType.WASTE),
    ("corrected", MovementType.CORRECTION),
)


def _movement_rows(
    session: Session,
    *,
    from_at: datetime | None,
    to_at: datetime | None,
) -> list[MovementRow]:
    """Every movement in the window, with the name and unit of its ingredient.

    One query feeds both the waste section and the movement totals, so the two cannot
    disagree about which rows are inside the window. The unit travels with the row
    because the per-row value needs `UNIT_SCALE` to turn minor units into cents, and
    the name is what the waste section is keyed by.
    """
    query = (
        select(
            StockMovement.type,
            StockMovement.quantity_signed,
            StockMovement.unit_cost_cents,
            StockMovement.price_unknown,
            Ingredient.name,
            Ingredient.unit_of_measure,
            StockMovement.created_at,
        )
        .join(Ingredient, Ingredient.id == StockMovement.ingredient_id)
    )
    if from_at is not None:
        query = query.where(StockMovement.created_at >= from_at)
    if to_at is not None:
        query = query.where(StockMovement.created_at <= to_at)
    return list(session.execute(query.order_by(StockMovement.id)).all())


def _movement_value_cents_sql():
    """A movement's entry-time value, unsigned, as the SQL twin of `round_half_up`.

    `(unit_cost_cents × |quantity_signed| + scale // 2) // scale` is the exact integer
    expression `units.round_half_up` evaluates; `UNIT_SCALE` arrives as a CASE over the
    ingredient's unit. Both operands are integers, so SQLite's `/` is integer division —
    no float, and the halves-up rule stays the same one the Python function applies.
    """
    scale = case(
        *[(Ingredient.unit_of_measure == unit, literal(scale)) for unit, scale in UNIT_SCALE.items()],
    )
    unsigned_value = StockMovement.unit_cost_cents * func.abs(StockMovement.quantity_signed)
    return (unsigned_value + scale // 2) // scale


def _waste_section(
    session: Session,
    *,
    from_at: datetime | None,
    to_at: datetime | None,
) -> dict[str, Any]:
    """`{quantity_by_item, total_value}` from the window's `WASTE` rows (FR-012).

    One row per ingredient actually wasted, ordered by name — nothing with zero waste
    is listed, so an empty period reports an empty list. An ingredient whose waste rows
    are all unpriced still appears: the quantity is real even when the price is not.
    Grouped in SQL: a 30-day report at research R8's scale has thousands of movement
    rows, and returning them all just to sum them made the read CPU-bound under ten
    concurrent sessions (T048).
    """
    query = (
        select(
            Ingredient.name,
            Ingredient.unit_of_measure,
            func.sum(func.abs(StockMovement.quantity_signed)).label("quantity"),
            func.sum(_movement_value_cents_sql()).label("value"),
            func.max(StockMovement.price_unknown).label("price_unknown"),
        )
        .join(Ingredient, Ingredient.id == StockMovement.ingredient_id)
        .where(StockMovement.type == MovementType.WASTE)
        .group_by(Ingredient.name, Ingredient.unit_of_measure)
        .order_by(Ingredient.name)
    )
    if from_at is not None:
        query = query.where(StockMovement.created_at >= from_at)
    if to_at is not None:
        query = query.where(StockMovement.created_at <= to_at)

    rows = session.execute(query).all()
    return {
        "quantity_by_item": [
            {
                "name": name,  # the same key the stock list uses for an ingredient
                "unit_of_measure": unit,  # the unit the 3 dp quantity is in
                "quantity": format_quantity(quantity, unit),
                "value": format_cents(value),
                "price_unknown": bool(price_unknown),
            }
            for name, unit, quantity, value, price_unknown in rows
        ],
        "total_value": format_cents(sum(row.value for row in rows)),
    }


def _movement_totals(
    session: Session,
    *,
    from_at: datetime | None,
    to_at: datetime | None,
) -> dict[str, str]:
    """The value of each movement type in the window, as the contract's four keys.

    `produced` is the value of the `PRODUCTION_USAGE` rows, which by construction
    equals the sum of the dish rows' costs: the logger books one usage movement per
    line from the same snapshot it costed the entry with (INV-5). The per-row rounding
    runs in SQL for the same reason `_waste_section` does (T048).
    """
    query = (
        select(StockMovement.type, func.sum(_movement_value_cents_sql()))
        .join(Ingredient, Ingredient.id == StockMovement.ingredient_id)
        .group_by(StockMovement.type)
    )
    if from_at is not None:
        query = query.where(StockMovement.created_at >= from_at)
    if to_at is not None:
        query = query.where(StockMovement.created_at <= to_at)

    totals: dict[MovementType, int] = {member: 0 for member in MovementType}
    for type_, cents in session.execute(query).all():
        totals[type_] += cents
    return {key: format_cents(totals[member]) for key, member in TOTAL_KEYS}


def unpriced_movements(
    session: Session,
    *,
    from_at: datetime | None = None,
    to_at: datetime | None = None,
) -> list[dict[str, Any]]:
    """Every movement in the window booked without a price (`price_unknown`, data-model.md).

    Such a row has no snapshot, so it adds 0 cents to the contract's totals — and the
    data-model is explicit that a summary must report it as unpriced rather than as a 0
    value. The reports page (T046) prints one row per unpriced movement naming the item,
    the quantity, the type and the moment it was entered, so a `0.00` total is never read
    as "this stock moved for free".
    """
    return [
        {
            # The type is printed with the same name `services/stock.py::movement_row`
            # puts in the movement history, so a row on the report and a row in the
            # history read as the same event (SC-002).
            "type": type_.name,
            "name": name,
            "unit_of_measure": unit,
            "quantity": format_quantity(abs(quantity_signed), unit),
            "created_at": format_timestamp(created_at),
        }
        for type_, quantity_signed, _, price_unknown, name, unit, created_at in _movement_rows(
            session, from_at=from_at, to_at=to_at
        )
        if price_unknown
    ]


def _production_by_dish(
    session: Session,
    *,
    from_at: datetime | None,
    to_at: datetime | None,
) -> list[dict[str, Any]]:
    """One row per dish produced in the window: `{dish, plates, cost}` (FR-012).

    `cost` is the sum of the entries' stored `total_cost_cents`, so it is exactly the
    sum of the costs the production log already reports for those runs — no price is
    read here, which is what keeps INV-5 true for a period. Biggest cost first, dish
    name as the tie-break, so the report opens with the dish that cost the most.
    """
    total_cost = func.sum(ProductionEntry.total_cost_cents)
    query = (
        select(Recipe.name, func.sum(ProductionEntry.plates), total_cost)
        .join(RecipeVersion, RecipeVersion.id == ProductionEntry.recipe_version_id)
        .join(Recipe, Recipe.id == RecipeVersion.recipe_id)
    )
    if from_at is not None:
        query = query.where(ProductionEntry.created_at >= from_at)
    if to_at is not None:
        query = query.where(ProductionEntry.created_at <= to_at)

    return [
        {"dish": name, "plates": plates, "cost": format_cents(cost)}
        for name, plates, cost in session.execute(
            query.group_by(Recipe.name).order_by(total_cost.desc(), Recipe.name)
        ).all()
    ]


@dataclass(frozen=True)
class StockValuation:
    """The shelf at one instant: the total in cents and the item rows it is made of."""

    total_cents: int
    rows: list[dict[str, Any]]


def stock_valuation(session: Session, *, at: datetime | None = None) -> StockValuation:
    """Every ingredient on the shelf, priced at the price in force at `at` (FR-012).

    The materialized balance is priced row by row — `round_half_up(quantity ×
    unit_cost_cents ÷ UNIT_SCALE)` — and the already-rounded cent values are summed, the
    same rule as every other money figure here (research R3). An ingredient with no price
    row in force has no value to report: its row carries `price_unknown: True` and no
    `value` at all, contributing 0 cents to the total, so the reports page (T046) prints
    it as unpriced instead of as a 0.00 figure. Rows come in name order, the same order
    the stock list uses, so the total can be checked line by line.
    """
    instant = at if at is not None else utc_now()
    # One windowed read of the price in force per ingredient, not one query per
    # ingredient (32 statements at the quickstart scale). Same rule as `price_at`:
    # greatest `effective_from` at or before the instant, later append breaking a tie.
    priced = (
        select(
            IngredientPrice.ingredient_id.label("ingredient_id"),
            IngredientPrice.unit_cost_cents.label("unit_cost_cents"),
            func.row_number()
            .over(
                partition_by=IngredientPrice.ingredient_id,
                order_by=(IngredientPrice.effective_from.desc(), IngredientPrice.id.desc()),
            )
            .label("position"),
        )
        .where(IngredientPrice.effective_from <= instant)
        .subquery()
    )
    prices = dict(
        session.execute(
            select(priced.c.ingredient_id, priced.c.unit_cost_cents).where(priced.c.position == 1)
        ).all()
    )
    total_cents = 0
    rows: list[dict[str, Any]] = []
    for ingredient, quantity in session.execute(
        select(Ingredient, IngredientStock.quantity)
        .join(IngredientStock, IngredientStock.ingredient_id == Ingredient.id)
        .order_by(Ingredient.name)
    ).all():
        unit_cost = prices.get(ingredient.id)
        if unit_cost is None:
            rows.append(
                {
                    "name": ingredient.name,
                    "unit_of_measure": ingredient.unit_of_measure,
                    "quantity": format_quantity(quantity, ingredient.unit_of_measure),
                    "unit_cost": None,
                    "value": None,
                    "price_unknown": True,
                }
            )
            continue
        value_cents = round_half_up(unit_cost * quantity, UNIT_SCALE[ingredient.unit_of_measure])
        total_cents += value_cents
        rows.append(
            {
                "name": ingredient.name,
                "unit_of_measure": ingredient.unit_of_measure,
                "quantity": format_quantity(quantity, ingredient.unit_of_measure),
                "unit_cost": format_cents(unit_cost),
                "value": format_cents(value_cents),
                "price_unknown": False,
            }
        )
    return StockValuation(total_cents=total_cents, rows=rows)


def ending_stock_value(session: Session, *, at: datetime | None = None) -> str:
    """What the stock on the shelf is worth at the prices in force at `at` (FR-012).

    The one section INV-5 does not freeze: appending a price row moves this figure while
    the dish rows, the waste section and the movement totals stay put. Ingredients with no
    price in force contribute nothing — see `stock_valuation` for the rows the reports
    page prints as unpriced.
    """
    return format_cents(stock_valuation(session, at=at).total_cents)


def period_summary(
    session: Session,
    *,
    from_at: datetime | None = None,
    to_at: datetime | None = None,
) -> dict[str, Any]:
    """The contract's period payload, in the contract's key order (FR-012).

    `{"production_cost_by_dish": [{dish, plates, cost}], "waste": {quantity_by_item,
    total_value}, "movement_totals": {received, produced, wasted, corrected},
    "ending_stock_value": "15.44"}` — every figure in the first three sections comes
    from a row's stored snapshot, so re-reading the same window after a price row is
    appended returns the same numbers (INV-5); only `ending_stock_value` moves.
    """
    return {
        "production_cost_by_dish": _production_by_dish(session, from_at=from_at, to_at=to_at),
        "waste": _waste_section(session, from_at=from_at, to_at=to_at),
        "movement_totals": _movement_totals(session, from_at=from_at, to_at=to_at),
        "ending_stock_value": ending_stock_value(session),
    }
