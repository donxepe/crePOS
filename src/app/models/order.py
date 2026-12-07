"""The order entities: the mutable unit of work, its lines, and its event log
(order-lifecycle spec; design D1, D2, D4, D5).

An `Order` is the work an order represents — its channel, its state, and its
lines — and it stays mutable until it is `fired` (D7): lines can be edited
while the order is `received` or `accepted`. The state machine
`received → accepted → fired → ready → handed_off → paid → closed` (D2)
moves it forward, and `cancelled` is terminal. Revenue is a separate record
(D1): a `Sale` is written when the order reaches `paid`, so no money column
on the order itself can be rewritten by a later edit — the line prices are
snapshots taken at intake (INV-5), exactly as `SaleLine` pins them at sale
time. Lines also carry their modifier selections (5.1): each selected option
is recorded as an `OrderLineModifier` snapshotting the option's price delta at
intake, and a line's total is the unit price plus those deltas times the
plates.

Every transition — and every comp — appends an `OrderEvent` (D2, D5): actor,
reason, from→to states, and timestamp, in the same `BEGIN IMMEDIATE`
transaction as the state change, the append-only pattern `StockMovement`
established. A comp is an event, not a line mutation: it carries the comped
scope — a line, or the whole order when `comp_order_line_id` is null — and
the amount, and the charged total is Σ line totals − Σ comp amounts at
settlement (D5).

The channel (D4) is stored, not inferred: `whatsapp`, `uber_eats`, or
`counter`, all transcribed by the clerk on one intake screen. The `CHECK`
constraints are the second line of defence, as in every other entity: the
service (3.1–3.6) validates before the first row, and SQLite refuses any row
that would still break the rule — whole plates, non-negative money.
"""

from datetime import datetime
from enum import Enum

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy import Enum as SQLAlchemyEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models import utc_now
from app.models.modifier import ModifierOption
from app.models.recipe import RecipeVersion
from app.models.user import User


class OrderChannel(Enum):
    """Where an order arrives from (design D4, order-lifecycle spec).

    Values equal the spec's channel names, so the stored text matches what
    the API echoes and the intake screen offers. All three are transcribed
    by the clerk on one screen; there is no external integration.
    """

    WHATSAPP = "whatsapp"
    UBER_EATS = "uber_eats"
    COUNTER = "counter"


class OrderStatus(Enum):
    """The states of the order state machine (design D2, order-lifecycle spec).

    The forward path is `received → accepted → fired → ready → handed_off →
    paid → closed`; `cancelled` is terminal. Values equal the spec's state
    names. SQLite `CHECK` cannot express cross-row transitions, so the
    service (3.3) is the enforcement point and the enum keeps the stored
    text to this set.
    """

    RECEIVED = "received"
    ACCEPTED = "accepted"
    FIRED = "fired"
    READY = "ready"
    HANDLED_OFF = "handed_off"
    PAID = "paid"
    CLOSED = "closed"
    CANCELLED = "cancelled"


class Order(Base):
    """One order: the mutable unit of work between intake and settlement."""

    __tablename__ = "order"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Where the order arrived from (D4); stored, not inferred.
    channel: Mapped[OrderChannel] = mapped_column(SQLAlchemyEnum(OrderChannel))
    # The current state (D2); the service moves it along the allowed forward
    # path and refuses a skipped state.
    status: Mapped[OrderStatus] = mapped_column(SQLAlchemyEnum(OrderStatus))
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id"))  # the clerk who submitted the intake
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)

    user: Mapped[User] = relationship()
    lines: Mapped[list["OrderLine"]] = relationship(
        order_by="OrderLine.id", back_populates="order"
    )
    # The transition log (D2): one row per transition, appended in the same
    # transaction as the state change.
    events: Mapped[list["OrderEvent"]] = relationship(
        order_by="OrderEvent.id", back_populates="order"
    )


class OrderLine(Base):
    """One dish of one order: plates at the price in force at intake.

    The price is a snapshot taken at intake (INV-5): a later change to the
    dish's price never rewrites the line, exactly as `SaleLine` pins it at
    sale time. `line_total_cents` is the line's whole charge at write time —
    the unit price plus the price deltas of the modifier options selected on
    it (5.1), times the plates — the "line total" the settlement sums (D5).
    Lines are editable
    while the order is `received` or `accepted` and frozen at `fired` (D7);
    the service enforces that window, the `CHECK`s refuse a row that would
    still break the rule.

    The line carries its own surrogate id — unlike `SaleLine`'s
    (sale, version) key — because a production entry links to one line
    (1.3, 5.2) and modifier selections attach to one line (5.1), and the
    same version can legitimately appear twice with different selections
    ("no onions" and "extra cheese" on the same dish).
    """

    __tablename__ = "order_line"
    __table_args__ = (
        # A sold dish is whole plates (research R3), and every money column
        # is a non-negative charge.
        CheckConstraint("plates >= 1"),
        CheckConstraint("unit_price_cents >= 0"),
        CheckConstraint("line_total_cents >= 0"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("order.id"))
    # The version in force at intake; never repointed (INV-3).
    recipe_version_id: Mapped[int] = mapped_column(ForeignKey("recipe_version.id"))
    plates: Mapped[int] = mapped_column()
    unit_price_cents: Mapped[int] = mapped_column()  # version's selling_price_cents at intake
    # (unit_price_cents + Σ selection deltas) × plates: exact, because every
    # factor is an integer.
    line_total_cents: Mapped[int] = mapped_column()

    order: Mapped["Order"] = relationship(back_populates="lines")
    recipe_version: Mapped[RecipeVersion] = relationship()
    # The modifier options selected on this line (5.1): each selection row
    # snapshots the option's price delta at intake, so a later change to the
    # option can never rewrite the recorded line (INV-5). The selections die
    # with the line: a removed line leaves no selection behind.
    modifier_selections: Mapped[list["OrderLineModifier"]] = relationship(
        order_by="OrderLineModifier.id",
        back_populates="order_line",
        cascade="all, delete-orphan",
    )


class OrderLineModifier(Base):
    """One modifier option selected on one order line (5.1, order-modifiers spec).

    The selection is the order's record of the customization: it names the
    option the customer chose and snapshots the option's `price_delta_cents`
    as it was at intake (INV-5) — a later change to the option, however it
    came about, can never rewrite the recorded line, exactly as the line's
    own price snapshot is never rewritten. The delta joins the line's charge
    per plate: `line_total_cents` is `(unit_price_cents + Σ deltas) ×
    plates`, so the charged total (D5) and the settlement carry the
    customization without a second figure.

    The same option twice on one line is refused by the service and by the
    UNIQUE constraint: a selection is a choice, not a quantity. A
    substitution option ("Almond milk for dairy") is an ordinary selection of
    an option marked `is_substitution` — the line records the substitution by
    recording the selection.
    """

    __tablename__ = "order_line_modifier"
    __table_args__ = (
        # One selection of an option per line: a choice, not a quantity.
        UniqueConstraint("order_line_id", "modifier_option_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_line_id: Mapped[int] = mapped_column(ForeignKey("order_line.id"))
    modifier_option_id: Mapped[int] = mapped_column(ForeignKey("modifier_option.id"))
    # The option's price delta snapshotted at intake (INV-5); the sign is the
    # option's, so a discount option may carry a negative delta.
    price_delta_cents: Mapped[int] = mapped_column()

    order_line: Mapped["OrderLine"] = relationship(back_populates="modifier_selections")
    modifier_option: Mapped[ModifierOption] = relationship()


class OrderEvent(Base):
    """One row in an order's log: a transition, or a comp (D2, D5).

    Every transition appends the actor, the reason, the from→to states, and
    the timestamp in the same transaction as the state change, so the log is
    the audit trail behind `Order.status` (D2 — the append-only pattern
    `StockMovement` established). A comp is an event, not a line mutation:
    it carries the comped scope — a line, or the whole order when
    `comp_order_line_id` is null — and the amount, and the charged total is
    Σ line totals − Σ comp amounts at settlement (D5). A transition is not a
    comp and carries neither comp column; a comp is not a transition and
    carries neither status. A cancellation's reason is required by the
    service (3.4); forward transitions carry none, so `reason` is nullable.
    """

    __tablename__ = "order_event"
    __table_args__ = (
        # A comp's amount is money, never negative; a transition carries no
        # comp amount (null).
        CheckConstraint("comp_amount_cents IS NULL OR comp_amount_cents >= 0"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("order.id"))
    actor_id: Mapped[int] = mapped_column(ForeignKey("user.id"))  # who made the transition or comp
    # The transition's endpoints; a comp is not a transition (null).
    from_status: Mapped[OrderStatus | None] = mapped_column(SQLAlchemyEnum(OrderStatus))
    to_status: Mapped[OrderStatus | None] = mapped_column(SQLAlchemyEnum(OrderStatus))
    reason: Mapped[str | None] = mapped_column()  # required for cancel and comp, by the service
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    # The comped scope (D5): a line, or the whole order when null.
    comp_order_line_id: Mapped[int | None] = mapped_column(ForeignKey("order_line.id"))
    comp_amount_cents: Mapped[int | None] = mapped_column()  # null unless this event is a comp

    order: Mapped["Order"] = relationship(back_populates="events")
    actor: Mapped[User] = relationship()
    comp_order_line: Mapped["OrderLine | None"] = relationship()