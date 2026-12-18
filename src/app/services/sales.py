"""The sale record: what the order lifecycle charged, and how it reads back
(feature 005; FR: record sales, charge the customer, register payment).

A `Sale` is written by the order lifecycle, never here:
`services/orders.py::settle_order` records it on the move to `paid`,
referencing the order it settled (D1) and carrying the charged amount — the
sum of the order's line totals minus its comps. `POST /api/sales`, the direct
recording endpoint this module used to serve, is gone
(order-intake-lifecycle D9): the order's lines and event log are the record of
the dishes, so a settled order's sale holds no `SaleLine` of its own.

This module is the read and render half of that record:

* `sale_row` renders one sale in the shape the API answers and the sales page
  prints. Nothing here is recomputed — `unit_price`, `line_total` and `total`
  are the snapshots the sale was written with, so a later recipe save cannot
  rewrite a past charge (INV-5, INV-3). Money renders as the contract's 2 dp
  strings (research R3), and the version number printed on a line is the
  version the sale pinned;
* `list_sales` answers every sale newest-first, optionally bracketed by an
  inclusive `from`/`to` window;
* `sales_summary` answers a window's revenue — totals, fixed-key zero-filled
  breakdowns by payment method and channel, and the per-dish section merging
  both recording paths with comps netted by scope — as SQL-grouped reads over
  the `sale` ledger (sales-reports D2/D3/D4/D6);
* `get_sale` and `get_sale_row` answer one sale by id, or refuse with 404;
* `ticket_lines` renders the dishes a kitchen ticket shows — name and plate
  count, no money, because a ticket is a work order, not a bill.

A sale touches no stock. Plates are deducted when they are made
(`services/production.py`, FR-008); the ticket the order prints is what tells
the kitchen to make them, and logging production against it is the only
deduction path (INV-1).
"""

from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.errors import NOT_FOUND, DomainError
from app.models.order import Order, OrderChannel, OrderEvent, OrderLine
from app.models.recipe import Recipe, RecipeVersion
from app.models.sale import PaymentMethod, Sale, SaleLine
from app.times import format_timestamp
from app.units import format_cents, format_plates


def sale_row(sale: Sale) -> dict[str, object]:
    """One recorded sale, in the shape the API answers and the sales page prints.

    Nothing here is recomputed: `unit_price`, `line_total` and `total` are the
    snapshots the sale was written with, so a later recipe save cannot rewrite a
    past charge (INV-5, INV-3). Money renders as the contract's 2 dp strings
    (research R3); the version number printed on a line is the version the sale
    pinned.
    """
    return {
        "id": sale.id,
        "user": {
            "id": sale.user.id,
            "login_name": sale.user.login_name,
            "display_name": sale.user.display_name,
        },
        "created_at": format_timestamp(sale.created_at),
        "payment_method": sale.payment_method.value,
        "total": format_cents(sale.total_cents),
        "lines": [
            {
                "recipe_id": line.recipe_version.recipe_id,
                "recipe_name": line.recipe_version.recipe.name,
                "recipe_version_id": line.recipe_version_id,
                "version": line.recipe_version.version,
                "plates": line.plates,
                "unit_price": format_cents(line.unit_price_cents),
                "line_total": format_cents(line.line_total_cents),
            }
            for line in sale.lines
        ],
    }


def _sale_query():
    """The base query: sales with their user and lines loaded, dish joins ready."""
    return (
        select(Sale)
        .options(
            selectinload(Sale.user),
            selectinload(Sale.lines).joinedload(SaleLine.recipe_version).joinedload(RecipeVersion.recipe),
        )
    )


def list_sales(session: Session, *, from_at: datetime | None = None, to_at: datetime | None = None) -> list[dict[str, object]]:
    """Every recorded sale, newest first, optionally bracketed by a window (feature 005).

    The window is applied in the query, not by the caller, and both bounds are
    inclusive: `from_at` and `to_at` are instants in naive UTC, which is how
    `created_at` is stored (`app.models.utc_now`, `app.times`). Lines and dishes
    are loaded with the sales, so the list renders without a query per row.
    """
    query = _sale_query()
    if from_at is not None:
        query = query.where(Sale.created_at >= from_at)
    if to_at is not None:
        query = query.where(Sale.created_at <= to_at)

    rows = session.execute(query.order_by(Sale.created_at.desc(), Sale.id.desc())).scalars()
    return [sale_row(sale) for sale in rows]


def get_sale_row(session: Session, sale_id: int) -> dict[str, object]:
    """One recorded sale by id, in the same shape the list answers (feature 005)."""
    sale = session.execute(
        _sale_query().where(Sale.id == sale_id)
    ).scalar_one_or_none()
    if sale is None:
        raise DomainError(NOT_FOUND, f"sale {sale_id} does not exist")
    return sale_row(sale)


def get_sale(session: Session, sale_id: int) -> Sale:
    """The `Sale` row with its lines and dish joins loaded, or a 404 refusal.

    The ticket page needs the row itself (not the money-rendered dict): a
    kitchen ticket prints dishes and plate counts, never prices.
    """
    sale = session.execute(_sale_query().where(Sale.id == sale_id)).scalar_one_or_none()
    if sale is None:
        raise DomainError(NOT_FOUND, f"sale {sale_id} does not exist")
    return sale


# The fixed channel key for a sale that settled no order (D4): the legacy
# counter path predates orders and keeps NULL `order_id` (migration 1.3), so
# its revenue is reported under this label rather than dropped or guessed at.
UNATTRIBUTED = "unattributed"


def _in_window(query, from_at: datetime | None, to_at: datetime | None):
    """A sale query bracketed by the window, both bounds inclusive.

    The same bounds rule `list_sales` applies — instants in naive UTC against
    `created_at`, which is how it is stored — so a window means one thing
    across every read here (design D2), and `ix_sale_created_at` resolves it.
    """
    if from_at is not None:
        query = query.where(Sale.created_at >= from_at)
    if to_at is not None:
        query = query.where(Sale.created_at <= to_at)
    return query


def _window_totals(session: Session, *, from_at: datetime | None, to_at: datetime | None) -> tuple[int, int]:
    """`(total cents, sale count)` of the sales in the window, one aggregate read.

    The figure is the stored snapshots summed — `Sale.total_cents`, never a
    re-multiplication — so a later recipe save cannot move a past window
    (INV-5). `COALESCE` makes an empty window answer 0 cents: zeros, not
    absence (the delta's empty-window scenario).
    """
    query = _in_window(
        select(func.count(), func.coalesce(func.sum(Sale.total_cents), 0)).select_from(Sale),
        from_at,
        to_at,
    )
    sale_count, total_cents = session.execute(query).one()
    return total_cents, sale_count


def _window_method_totals(session: Session, *, from_at: datetime | None, to_at: datetime | None) -> dict[str, str]:
    """Revenue per payment method in the window, every method listed (D4).

    Grouped in SQL over the `sale` ledger; the keys are filled from the enum,
    so an unused method appears at `0.00` rather than being omitted, and the
    figures sum to the window's total by construction — every sale has exactly
    one method.
    """
    query = _in_window(
        select(Sale.payment_method, func.sum(Sale.total_cents))
        .select_from(Sale)
        .group_by(Sale.payment_method),
        from_at,
        to_at,
    )
    sums = dict(session.execute(query).all())
    return {method.name: format_cents(sums.get(method, 0)) for method in PaymentMethod}


def _window_channel_totals(session: Session, *, from_at: datetime | None, to_at: datetime | None) -> dict[str, str]:
    """Revenue per order channel in the window, orderless sales under `unattributed` (D4).

    The channel is the order each sale settled, read through the `order_id`
    reference (D1); a sale that settled no order — the legacy counter path —
    has NULL `order_id` and is reported under `UNATTRIBUTED` rather than
    dropped or guessed. Fixed keys, zero-filled, summing to the total by
    construction: every sale carries exactly one channel label.
    """
    query = _in_window(
        select(Order.channel, func.sum(Sale.total_cents))
        .select_from(Sale)
        .join(Order, Sale.order_id == Order.id, isouter=True)
        .group_by(Order.channel),
        from_at,
        to_at,
    )
    sums: dict[str, int] = {}
    for channel, cents in session.execute(query).all():
        key = UNATTRIBUTED if channel is None else channel.value
        sums[key] = sums.get(key, 0) + cents
    return {
        **{channel.value: format_cents(sums.get(channel.value, 0)) for channel in OrderChannel},
        UNATTRIBUTED: format_cents(sums.get(UNATTRIBUTED, 0)),
    }


def _window_dish_gross(session: Session, *, from_at: datetime | None, to_at: datetime | None) -> dict[str, list[int]]:
    """Gross plates and revenue per dish across both recording paths (D3).

    One query per path, merged in Python keyed by `Recipe.name` — the same
    grouping key `_production_by_dish` uses, so a dish reads as one name
    everywhere:

    * the legacy path: `SaleLine` rows of the window's sales (no comps exist
      on this path — comps are an order-lifecycle concept);
    * the settled path: `OrderLine` rows of the orders the window's sales
      settled, joined through `Sale.order_id` — a settlement sale holds no
      `SaleLine`, so the two paths never double-count a dish.

    Every figure is a stored snapshot summed (`line_total_cents`, `plates`),
    never a re-multiplication, so a later recipe save cannot move a past
    window (INV-5).
    """
    legacy = (
        select(Recipe.name, func.sum(SaleLine.plates), func.sum(SaleLine.line_total_cents))
        .select_from(SaleLine)
        .join(Sale, SaleLine.sale_id == Sale.id)
        .join(RecipeVersion, RecipeVersion.id == SaleLine.recipe_version_id)
        .join(Recipe, Recipe.id == RecipeVersion.recipe_id)
    )
    settled = (
        select(Recipe.name, func.sum(OrderLine.plates), func.sum(OrderLine.line_total_cents))
        .select_from(Sale)
        .join(Order, Sale.order_id == Order.id)
        .join(OrderLine, OrderLine.order_id == Order.id)
        .join(RecipeVersion, RecipeVersion.id == OrderLine.recipe_version_id)
        .join(Recipe, Recipe.id == RecipeVersion.recipe_id)
    )
    dishes: dict[str, list[int]] = {}
    for query in (legacy, settled):
        for name, plates, cents in session.execute(
            _in_window(query, from_at, to_at).group_by(Recipe.name)
        ).all():
            entry = dishes.setdefault(name, [0, 0])
            entry[0] += plates
            entry[1] += cents
    return dishes


def _window_line_comp_totals(session: Session, *, from_at: datetime | None, to_at: datetime | None) -> dict[str, int]:
    """Line-scoped comp amounts per dish over the window's settled orders (D3).

    A comp is an `OrderEvent` scoped to one line (`comp_order_line_id` set),
    and it reduces the dish that line belongs to. The window rides on the
    sale that settled the order (D2); the service guarantees a comp never
    exceeds its scope's remainder, so netting it here cannot drive a dish
    negative.
    """
    query = (
        select(Recipe.name, func.sum(OrderEvent.comp_amount_cents))
        .select_from(OrderEvent)
        .join(OrderLine, OrderLine.id == OrderEvent.comp_order_line_id)
        .join(RecipeVersion, RecipeVersion.id == OrderLine.recipe_version_id)
        .join(Recipe, Recipe.id == RecipeVersion.recipe_id)
        .join(Sale, Sale.order_id == OrderLine.order_id)
        .where(OrderEvent.comp_amount_cents.is_not(None))
    )
    return dict(
        session.execute(_in_window(query, from_at, to_at).group_by(Recipe.name)).all()
    )


def _window_order_level_comp(session: Session, *, from_at: datetime | None, to_at: datetime | None) -> int:
    """Whole-order comp amounts over the window's settled orders, in cents (D3).

    A whole-order comp (`comp_order_line_id` null) is unattributable to any
    dish, so it is reported as its own deduction figure and never absorbed
    into a dish row — pro-rata absorption would invent a split the ledger
    never recorded.
    """
    query = (
        select(func.coalesce(func.sum(OrderEvent.comp_amount_cents), 0))
        .select_from(OrderEvent)
        .join(Sale, Sale.order_id == OrderEvent.order_id)
        .where(
            OrderEvent.comp_order_line_id.is_(None),
            OrderEvent.comp_amount_cents.is_not(None),
        )
    )
    return session.execute(_in_window(query, from_at, to_at)).scalar_one()


def sales_summary(
    session: Session,
    *,
    from_at: datetime | None = None,
    to_at: datetime | None = None,
) -> dict[str, Any]:
    """The window's revenue: totals, fixed-key breakdowns, and the per-dish
    section over the `sale` ledger.

    `{"total_revenue": "22.50", "sale_count": 2, "by_payment_method": {...},
    "by_channel": {...}, "by_dish": [...], "order_level_comp": "0.00"}`.
    Every figure is a `format_cents` string read from the amounts the sales
    were written with (`Sale.total_cents`), summed as integers in SQL — no
    float is computed anywhere — so a later price change cannot rewrite a
    past window (INV-5). The window is `sale.created_at`, both bounds
    inclusive, the same grammar `list_sales` uses (D2).

    The breakdowns are fixed-key and zero-filled (D4): `by_payment_method`
    lists every `PaymentMethod`, and `by_channel` the three `OrderChannel`
    values plus `unattributed` for sales that settled no order, so each dict
    sums to `total_revenue` without a missing-key branch. An empty window
    answers zeros, an empty `by_dish`, and zero-filled breakdowns, never an
    error or a missing section.

    The per-dish section merges both recording paths keyed by dish name (D3):
    each row is `{"dish": name, "plates": plates, "revenue": cents}`, ordered
    by revenue desc with the dish name as tie-break. Line-scoped comps net
    against their dish; whole-order comps are reported as `order_level_comp`,
    their own deduction. The identity `total_revenue = Σ dish revenue −
    order_level_comp` then holds by construction, because a settled sale's
    charged total is Σ line totals − Σ line comps − Σ order comps.
    """
    total_cents, sale_count = _window_totals(session, from_at=from_at, to_at=to_at)
    dishes = _window_dish_gross(session, from_at=from_at, to_at=to_at)
    for name, comp_cents in _window_line_comp_totals(session, from_at=from_at, to_at=to_at).items():
        dishes[name][1] -= comp_cents
    dish_rows = [
        {"dish": name, "plates": plates, "revenue": format_cents(cents)}
        for name, (plates, cents) in sorted(dishes.items(), key=lambda item: (-item[1][1], item[0]))
    ]
    return {
        "total_revenue": format_cents(total_cents),
        "sale_count": sale_count,
        "by_payment_method": _window_method_totals(session, from_at=from_at, to_at=to_at),
        "by_channel": _window_channel_totals(session, from_at=from_at, to_at=to_at),
        "by_dish": dish_rows,
        "order_level_comp": format_cents(_window_order_level_comp(session, from_at=from_at, to_at=to_at)),
    }


def ticket_lines(sale: Sale) -> list[dict[str, object]]:
    """The dishes a kitchen ticket must show: name, plates, and no modifiers.

    A ticket is a work order, not a bill — no money figure appears on it, so a
    kitchen cannot see (or leak) what a customer was charged. Plate counts
    render as whole numbers (`app.units.format_plates`). A sale records no
    modifier selections, so every line's `modifiers` is empty: the modifiers
    a kitchen works from ride on the order's ticket (5.3), which renders the
    same line shape with the selections filled in.
    """
    return [
        {
            "recipe_name": line.recipe_version.recipe.name,
            "plates": format_plates(line.plates),
            "modifiers": [],
        }
        for line in sale.lines
    ]
