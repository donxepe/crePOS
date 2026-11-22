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
  now through `services/costing.py::price_at`. This is the one section INV-5 does not
  freeze (FR-012: "ending stock value at current prices"): appending a price row moves
  it while the dish rows, the waste section and the movement totals stay put.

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

from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import utc_now
from app.models.ingredient import Ingredient, IngredientStock
from app.models.movement import MovementType, StockMovement
from app.models.production import ProductionEntry
from app.models.recipe import Recipe, RecipeVersion
from app.services.costing import price_at
from app.units import UNIT_SCALE, format_cents, format_quantity, round_half_up

# A movement as the summary needs it: (type, signed quantity, snapshot cost,
# unpriced flag, ingredient name, ingredient unit).
MovementRow = tuple[MovementType, int, int, bool, str, str]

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
        )
        .join(Ingredient, Ingredient.id == StockMovement.ingredient_id)
    )
    if from_at is not None:
        query = query.where(StockMovement.created_at >= from_at)
    if to_at is not None:
        query = query.where(StockMovement.created_at <= to_at)
    return list(session.execute(query.order_by(StockMovement.id)).all())


def _movement_value_cents(unit_cost_cents: int, quantity_signed: int, unit: str) -> int:
    """One movement's entry-time value, unsigned (research R3).

    `unit_cost_cents` is the snapshot the row was written with, never today's price. An
    unpriced row's snapshot is 0, which is why it carries `price_unknown` instead of
    being booked as a free movement.
    """
    return round_half_up(unit_cost_cents * abs(quantity_signed), UNIT_SCALE[unit])


def _waste_section(rows: list[MovementRow]) -> dict[str, Any]:
    """`{quantity_by_item, total_value}` from the window's `WASTE` rows (FR-012).

    One row per ingredient actually wasted, ordered by name — nothing with zero waste
    is listed, so an empty period reports an empty list. An ingredient whose waste rows
    are all unpriced still appears: the quantity is real even when the price is not.
    """
    by_item: dict[str, dict[str, Any]] = {}
    total_cents = 0
    for type_, quantity_signed, unit_cost_cents, price_unknown, name, unit in rows:
        if type_ is not MovementType.WASTE:
            continue
        value = _movement_value_cents(unit_cost_cents, quantity_signed, unit)
        item = by_item.setdefault(name, {"unit_of_measure": unit, "quantity": 0, "value": 0, "price_unknown": False})
        item["quantity"] += abs(quantity_signed)
        item["value"] += value
        item["price_unknown"] = item["price_unknown"] or price_unknown
        total_cents += value

    return {
        "quantity_by_item": [
            {
                "name": name,  # the same key the stock list uses for an ingredient
                "unit_of_measure": item["unit_of_measure"],  # the unit the 3 dp quantity is in
                "quantity": format_quantity(item["quantity"], item["unit_of_measure"]),
                "value": format_cents(item["value"]),
                "price_unknown": item["price_unknown"],
            }
            for name, item in sorted(by_item.items())
        ],
        "total_value": format_cents(total_cents),
    }


def _movement_totals(rows: list[MovementRow]) -> dict[str, str]:
    """The value of each movement type in the window, as the contract's four keys.

    `produced` is the value of the `PRODUCTION_USAGE` rows, which by construction
    equals the sum of the dish rows' costs: the logger books one usage movement per
    line from the same snapshot it costed the entry with (INV-5).
    """
    totals: dict[MovementType, int] = {member: 0 for member in MovementType}
    for type_, quantity_signed, unit_cost_cents, _, _, unit in rows:
        totals[type_] += _movement_value_cents(unit_cost_cents, quantity_signed, unit)
    return {key: format_cents(totals[member]) for key, member in TOTAL_KEYS}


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


def ending_stock_value(session: Session, *, at: datetime | None = None) -> str:
    """What the stock on the shelf is worth at the prices in force at `at` (FR-012).

    The materialized balance is priced row by row — `round_half_up(quantity ×
    unit_cost_cents ÷ UNIT_SCALE)` — and the already-rounded cent values are summed. An
    ingredient with no price row in force has no value to report and contributes 0;
    the stock list and the reports page (T046) surface it as unpriced rather than as a
    0.00 figure.
    """
    instant = at if at is not None else utc_now()
    total_cents = 0
    for ingredient, quantity in session.execute(
        select(Ingredient, IngredientStock.quantity).join(
            IngredientStock, IngredientStock.ingredient_id == Ingredient.id
        )
    ).all():
        unit_cost = price_at(session, ingredient.id, instant)
        if unit_cost is None:
            continue
        total_cents += round_half_up(unit_cost * quantity, UNIT_SCALE[ingredient.unit_of_measure])
    return format_cents(total_cents)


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
    rows = _movement_rows(session, from_at=from_at, to_at=to_at)
    return {
        "production_cost_by_dish": _production_by_dish(session, from_at=from_at, to_at=to_at),
        "waste": _waste_section(rows),
        "movement_totals": _movement_totals(rows),
        "ending_stock_value": ending_stock_value(session),
    }
