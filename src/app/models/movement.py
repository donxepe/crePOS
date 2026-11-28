"""The stock ledger: one row per stock change (data-model.md §StockMovement; FR-003).

Every balance in `ingredient_stock` is explained by these rows — INV-1 is
`quantity == initial + Σ quantity_signed`, and the contract test recomputes it
from this table on every integration run. `id` is "ordered for history views":
in SQLite the primary key is the rowid, so a history query is just
`ORDER BY id DESC` with `id < :before` as the cursor (contracts/http-api.md).

Two things a movement row carries that a plain delta does not:
* `unit_cost_cents` is the price *in force at entry time* (research R4). Historical
  summaries therefore recompute from stored snapshots and stay stable when a
  price is appended later (INV-5).
* `price_unknown` marks the rows where no `IngredientPrice` existed yet — only
  possible for waste/correction, since recipe lines are blocked by FR-014 — so
  summaries "report these rows as unpriced rather than as a 0 value".

The CHECK constraints below are the second line of defence: the mutation path in
`services/stock.py` (T019) validates the sign and the reason before it writes,
and SQLite refuses any row that would still break the rule.
"""

from datetime import datetime
from enum import Enum

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index
from sqlalchemy import Enum as SQLAlchemyEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models import utc_now
from app.models.ingredient import Ingredient
from app.models.user import User


class MovementType(Enum):
    """The four kinds of stock change, with their sign fixed by the type.

    data-model.md: "`RECEIPT` (+), `PRODUCTION_USAGE` (−), `WASTE` (−, reason
    required: e.g. expired/spilled), `CORRECTION` (±)". Values equal the member
    names, so the stored text matches the type names the API echoes.
    """

    RECEIPT = "RECEIPT"  # bought in, FR-002
    PRODUCTION_USAGE = "PRODUCTION_USAGE"  # deducted by a production entry, FR-008
    WASTE = "WASTE"  # spoiled/spilled, FR-003
    CORRECTION = "CORRECTION"  # manual adjustment, either direction


class StockMovement(Base):
    """One row per stock change (FR-003), the audit trail behind every balance."""

    __tablename__ = "stock_movement"
    __table_args__ = (
        # "`unit_cost_cents` int ... `0` only when `price_unknown`" — an unpriced
        # movement is flagged, never silently booked as a zero-cost item.
        CheckConstraint("unit_cost_cents >= 0"),
        CheckConstraint("unit_cost_cents > 0 OR price_unknown"),
        # "`negative for the two deduction types; positive for receipts and
        # up-corrections" — the type decides the sign, so a row cannot be filed
        # as one type and booked with another type's sign. The four branches also
        # rule out a zero delta, which is not a movement.
        CheckConstraint(
            "(type = 'RECEIPT' AND quantity_signed > 0) "
            "OR (type = 'PRODUCTION_USAGE' AND quantity_signed < 0) "
            "OR (type = 'WASTE' AND quantity_signed < 0) "
            "OR (type = 'CORRECTION' AND quantity_signed != 0)"
        ),
        # "`WASTE` (−, reason required: e.g. expired/spilled)" — the reason text
        # is carried in `source_ref`.
        CheckConstraint("type <> 'WASTE' OR (source_ref IS NOT NULL AND source_ref <> '')"),
        # SQLite indexes nothing on a bare foreign key (research R8), so both reads
        # that touch this table need their own. `(ingredient_id, id)` serves the
        # ingredient history page (`api/ingredients.py`: `WHERE ingredient_id = ?
        # AND id < cursor ORDER BY id DESC`), so it is a seek, not a scan. The period
        # summary instead asks one question across the whole kitchen — "every
        # movement between two instants" (FR-012) — so `created_at` gets its own
        # index: measured at a year of history (T048), scanning the ledger was the
        # summary's dominant cost, and the index turns it into a range seek.
        Index("ix_stock_movement_ingredient_id_id", "ingredient_id", "id"),
        Index("ix_stock_movement_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    ingredient_id: Mapped[int] = mapped_column(ForeignKey("ingredient.id"))
    type: Mapped[MovementType] = mapped_column(SQLAlchemyEnum(MovementType))
    quantity_signed: Mapped[int] = mapped_column()  # minor units, sign per `type`
    unit_cost_cents: Mapped[int] = mapped_column()  # snapshot at entry time (INV-5)
    price_unknown: Mapped[bool] = mapped_column(default=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id"))  # attribution, FR-003
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    source_ref: Mapped[str | None] = mapped_column()  # production entry id, supplier note, waste reason

    ingredient: Mapped[Ingredient] = relationship()
    user: Mapped[User] = relationship()
