"""The sale entities: what was sold, at what price, and how it was paid
(data-model.md §Sale/§SaleLine; feature 005).

A sale is one order recorded at the counter: the dishes and plate counts the
customer ordered, the amount charged, and the form of payment. Like a production
entry, every money figure on it is a snapshot taken at write time:
`SaleLine.unit_price_cents` is the pinned recipe version's `selling_price_cents`
at sale time and `line_total_cents` is that price times the plate count — exact
integer money, because a price is whole cents and a plate count is a whole
number, so no rounding rule applies here (research R3). `Sale.total_cents` sums
the already-stored line values, never a re-multiplication, so a later recipe
save with a new selling price cannot rewrite what a customer was charged
(INV-5, INV-3 — the same guarantee production entries have).

A sale is a record of revenue, not a stock mutation: plates leave stock when
they are made (`services/production.py`, FR-008), and recording a sale writes no
`StockMovement` row. The kitchen works from the printed ticket; the cook logs
production against it, and that is the only deduction path (INV-1).

The line key is `(sale_id, recipe_version_id)`: one dish appears once per sale,
because `services/sales.py` merges repeated taps on the same dish into one
plate count before writing — the same "one source, one line" rule a recipe
version enforces (FR-014). The `CHECK` constraints are the second line of
defence, as in every other entity: the service validates before the first row,
and SQLite refuses any row that would still break the rule.
"""

from datetime import datetime
from enum import Enum

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index
from sqlalchemy import Enum as SQLAlchemyEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models import utc_now
from app.models.order import Order
from app.models.recipe import RecipeVersion
from app.models.user import User


class PaymentMethod(Enum):
    """The forms of payment a sale can be registered against.

    Values equal the member names, so the stored text matches the names the API
    echoes and the UI offers. The set is deliberately small: crePOS records how
    the money arrived, not where it went, and an unknown method is refused with
    `VALIDATION_ERROR` naming this set rather than stored as free text.
    """

    CASH = "CASH"  # handed over at the counter
    CARD = "CARD"  # terminal, no change given
    TRANSFER = "TRANSFER"  # bank transfer, settled later
    PLATFORM = "PLATFORM"  # uber_eats settlement (D5); only that channel uses it


class Sale(Base):
    """One recorded order: what was sold, the amount charged, and how it was paid.

    Order settlement (`services/orders.py::settle_order`, 3.6) is the writer:
    when an order reaches `paid` it writes the settlement row, referencing the
    order via `order_id` (D1) and carrying its charged total. A settlement
    writes no `SaleLine` rows — the order's lines and event log are the record
    of the dishes — so `SaleLine` belongs to the sales that predate orders (the
    counter path, feature 005): they keep NULL `order_id` and stay valid
    (migration 1.3).
    """

    __tablename__ = "sale"
    __table_args__ = (
        CheckConstraint("total_cents >= 0"),  # sum of line snapshots, never negative
        # The sales list and the period view both select sales by date range
        # (`created_at` between two instants), so the window is resolved by
        # index rather than by scanning a year of orders (feature 005).
        Index("ix_sale_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id"))  # attribution, FR-003
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    payment_method: Mapped[PaymentMethod] = mapped_column(SQLAlchemyEnum(PaymentMethod))
    # The amount the customer was charged: Σ line_total_cents at write time on
    # the counter path (INV-5), or the order's charged total — Σ order line
    # totals − Σ comp amounts — on a settlement sale (D5). Never negative.
    total_cents: Mapped[int] = mapped_column()
    # The order this sale settles (D1): nullable — the sales that predate
    # orders keep NULL and stay valid (migration 1.3).
    order_id: Mapped[int | None] = mapped_column(ForeignKey("order.id"))

    user: Mapped[User] = relationship()
    order: Mapped[Order | None] = relationship()
    # No surrogate id on the line: the key is (sale, version), so the version id
    # is the stable order for a line list.
    lines: Mapped[list["SaleLine"]] = relationship(
        order_by="SaleLine.recipe_version_id", back_populates="sale"
    )


class SaleLine(Base):
    """One dish of one sale: plates ordered at the price in force at sale time."""

    __tablename__ = "sale_line"
    __table_args__ = (
        # A sold dish is whole plates (research R3: plates are the smallest
        # division of a dish), and every money column is a non-negative charge.
        CheckConstraint("plates >= 1"),
        CheckConstraint("unit_price_cents >= 0"),
        CheckConstraint("line_total_cents >= 0"),
    )

    sale_id: Mapped[int] = mapped_column(ForeignKey("sale.id"), primary_key=True)
    # The version in force at sale time; never repointed (INV-3), so the price
    # printed on a past sale is the price that dish version carried.
    recipe_version_id: Mapped[int] = mapped_column(ForeignKey("recipe_version.id"), primary_key=True)
    plates: Mapped[int] = mapped_column()
    unit_price_cents: Mapped[int] = mapped_column()  # version's selling_price_cents at sale time
    # unit_price_cents × plates: exact, because both factors are integers.
    line_total_cents: Mapped[int] = mapped_column()

    sale: Mapped[Sale] = relationship(back_populates="lines")
    recipe_version: Mapped[RecipeVersion] = relationship()
