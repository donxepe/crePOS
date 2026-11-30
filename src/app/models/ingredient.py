"""The ingredient entities: the stock item, its materialized balance, and its
append-only price history (data-model.md; INV-2, INV-4).

Numeric conventions (research R3): every quantity here is an INTEGER in the
ingredient's minor unit — kg -> 1_000_000 mg, L -> 1_000 mL, pieces -> 1 — and
money is an integer number of cents. No column in this module holds a float.

`unit_of_measure` is fixed for the ingredient's lifetime: "changing it would
break movement history — no edit path exists in v1", so nothing here accepts a
new value for it (the API rejects it with `VALIDATION_ERROR`, T017). The unit
set is exactly the keys of `app.units.UNIT_SCALE`, the divisor that makes the
minor-unit arithmetic work.

`display_unit` is a rendering preference only: it is NULL ("show in the
registered unit") until a cook chooses a smaller sub-unit (grams for kg, millilitres
for litres), and it never changes the stored balance, the price, or the movement
history — `app.units.format_display_quantity` divides the same minor-unit integer
into the chosen unit.

The CHECK constraints are the second line of defence for the invariants: the
mutation path in `services/stock.py` (T019) validates the balance inside
`begin_immediate()` before it writes, and SQLite refuses any row that would
still break the rule.
"""

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models import utc_now
from app.units import UNIT_SCALE

ALLOWED_UNITS = ", ".join(f"'{unit}'" for unit in sorted(UNIT_SCALE))


class Ingredient(Base):
    """One row per physical stock item (flour, butter…), data-model.md."""

    __tablename__ = "ingredient"
    __table_args__ = (
        # "unit_of_measure (kg, L, pieces)" — fixed for the lifetime of the row.
        CheckConstraint(f"unit_of_measure IN ({ALLOWED_UNITS})"),
        CheckConstraint("min_stock_quantity >= 0"),  # low-stock threshold, FR-004
        # The preferred display unit, when set, must be a sub-unit of the fixed
        # registered unit (`app.units.DISPLAY_UNITS`): a kg item may be shown in
        # grams, never in litres. NULL means "no preference" — render in the
        # registered unit. The mutation path validates before it writes; this is
        # the second line of defence, exactly like the unit and minimum checks.
        CheckConstraint(
            "display_unit IS NULL OR "
            "(unit_of_measure = 'kg' AND display_unit IN ('kg', 'g')) OR "
            "(unit_of_measure = 'L' AND display_unit IN ('L', 'mL')) OR "
            "(unit_of_measure = 'pieces' AND display_unit = 'pieces')"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(unique=True)
    unit_of_measure: Mapped[str] = mapped_column()
    min_stock_quantity: Mapped[int] = mapped_column(default=0)  # minor units
    # How a quantity is *shown*, not what is stored: a display preference only
    # changes rendering, never the stored minor-unit balance or the price.
    display_unit: Mapped[str | None] = mapped_column(nullable=True, default=None)

    stock: Mapped["IngredientStock"] = relationship(uselist=False)
    # Oldest-first, so `prices[-1]` is the "current price = max(effective_from)".
    prices: Mapped[list["IngredientPrice"]] = relationship(order_by="IngredientPrice.effective_from")


class IngredientStock(Base):
    """The materialized balance, one row per ingredient (research R5)."""

    __tablename__ = "ingredient_stock"
    __table_args__ = (CheckConstraint("quantity >= 0"),)  # INV-4: "MUST be >= 0 at all times"

    # The primary key IS the foreign key: 1:1 with `ingredient`.
    ingredient_id: Mapped[int] = mapped_column(ForeignKey("ingredient.id"), primary_key=True)
    quantity: Mapped[int] = mapped_column(default=0)  # minor units


class IngredientPrice(Base):
    """Append-only effective-dated price history (research R4, FR-009, INV-2).

    Rows are never updated or deleted; the price in force at an instant is the
    greatest `effective_from` at or before that instant (INV-5 snapshots are
    taken from it at write time).
    """

    __tablename__ = "ingredient_price"
    __table_args__ = (
        CheckConstraint("unit_cost_cents >= 0"),
        # `services/costing.py::price_at` asks "the greatest `effective_from` at or
        # before this instant" for one ingredient, and the ending-stock valuation
        # runs it for every item on the shelf. This index is what keeps that a seek
        # per ingredient instead of a scan of the whole append-only history (R8).
        Index("ix_ingredient_price_ingredient_id_effective_from", "ingredient_id", "effective_from"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    ingredient_id: Mapped[int] = mapped_column(ForeignKey("ingredient.id"))
    unit_cost_cents: Mapped[int] = mapped_column()  # per one full unit of measure
    effective_from: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
