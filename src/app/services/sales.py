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
* `get_sale` and `get_sale_row` answer one sale by id, or refuse with 404;
* `ticket_lines` renders the dishes a kitchen ticket shows — name and plate
  count, no money, because a ticket is a work order, not a bill.

A sale touches no stock. Plates are deducted when they are made
(`services/production.py`, FR-008); the ticket the order prints is what tells
the kitchen to make them, and logging production against it is the only
deduction path (INV-1).
"""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.errors import NOT_FOUND, DomainError
from app.models.recipe import RecipeVersion
from app.models.sale import Sale, SaleLine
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
