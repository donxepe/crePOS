"""The production entities: what was made, and what each line took
(data-model.md §ProductionEntry/§ProductionLine; FR-008, INV-3, INV-5, INV-6).

An entry is one logging of `plates` plates of one recipe version. The version it
points at is the one in force at log time and is never repointed, so an entry
logged against version 3 still reports version 3's quantities and prices after a
save appends version 4 (INV-3, FR-007). `plates` may span several batches —
fractional batches are computed, not rounded to whole batches — and the ingredient
each line consumed is stored on `ProductionLine` as the integer `ceil(...)` share
in the ingredient's minor unit (research R3, INV-6).

Both cost columns are snapshots taken at log time, not recomputed from the
`IngredientPrice` history: `unit_cost_cents` is the price in force when the entry
was written and `total_cost_cents` is the sum of the already-rounded line values
(INV-5, research R3). A later price change therefore cannot rewrite a past
production cost, which is what the period summaries depend on (FR-012).

The `CHECK` constraints are the second line of defence, as in every other entity:
the transaction in `services/production.py` (T035) validates V-1 — every line's
quantity must be available in `IngredientStock` — before it writes anything, and
SQLite refuses any row that would still break these rules.
"""

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models import utc_now
from app.models.ingredient import Ingredient
from app.models.order import OrderLine
from app.models.recipe import RecipeVersion
from app.models.user import User


class ProductionEntry(Base):
    """One row per production run: `plates` plates of a pinned recipe version."""

    __tablename__ = "production_entry"
    __table_args__ = (
        CheckConstraint("plates >= 1"),  # an entry that produced nothing is not a log
        CheckConstraint("total_cost_cents >= 0"),  # sum of line snapshots, never negative
        # The period report and the production log both select entries by date
        # range (`created_at` between two instants), so the window is resolved by
        # index rather than by scanning a year of entries (FR-012, R8).
        Index("ix_production_entry_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # The version in force at log time; never repointed (INV-3). `id` is also what
    # the generated `StockMovement.source_ref` carries (data-model.md §StockMovement).
    recipe_version_id: Mapped[int] = mapped_column(ForeignKey("recipe_version.id"))
    # Plates made, possibly more than one batch; batch fractions are computed
    # per line by `ceil`, not rounded here (FR-008, INV-6).
    plates: Mapped[int] = mapped_column()
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id"))  # attribution, FR-003
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    total_cost_cents: Mapped[int] = mapped_column()  # Σ line_cost_cents at log time (INV-5)
    # The order line this entry was logged against (D6): null for batch
    # production, which the order lifecycle leaves unchanged. 5.2 expands a
    # linked entry's consumption with the selected options' ingredient rows.
    order_line_id: Mapped[int | None] = mapped_column(ForeignKey("order_line.id"))

    recipe_version: Mapped[RecipeVersion] = relationship()
    user: Mapped[User] = relationship()
    order_line: Mapped[OrderLine | None] = relationship()
    # No surrogate id on the line: the key is (entry, ingredient), so the ingredient
    # id is the stable order for a line list.
    lines: Mapped[list["ProductionLine"]] = relationship(
        order_by="ProductionLine.ingredient_id", back_populates="entry"
    )


class ProductionLine(Base):
    """One ingredient consumed by one entry (data-model.md §ProductionLine).

    The primary key is the (entry, ingredient) pair: an ingredient appears at most
    once per entry — duplicate lines are rejected when the recipe version is saved
    (FR-014) — so one row per (entry, ingredient) is 1:1, exactly what the
    data model's "1:1 with entry for its ingredient" states.
    """

    __tablename__ = "production_line"
    __table_args__ = (
        # `quantity_used` is the rounded-up share of a positive line quantity, so a
        # booked line can never be zero (INV-6); the cost columns are non-negative.
        CheckConstraint("quantity_used > 0"),
        CheckConstraint("unit_cost_cents >= 0"),
        CheckConstraint("line_cost_cents >= 0"),
    )

    production_entry_id: Mapped[int] = mapped_column(
        ForeignKey("production_entry.id"), primary_key=True
    )
    ingredient_id: Mapped[int] = mapped_column(ForeignKey("ingredient.id"), primary_key=True)
    # ceil(quantity_per_batch × plates ÷ plates_per_batch) in minor units (INV-6).
    quantity_used: Mapped[int] = mapped_column()
    unit_cost_cents: Mapped[int] = mapped_column()  # price in force at log time (INV-5)
    # round_half_up(unit_cost_cents × quantity_used ÷ UNIT_SCALE), research R3.
    line_cost_cents: Mapped[int] = mapped_column()

    entry: Mapped[ProductionEntry] = relationship(back_populates="lines")
    ingredient: Mapped[Ingredient] = relationship()
