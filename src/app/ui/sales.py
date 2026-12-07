"""The sales pages (feature 005; read the sales record, print a kitchen ticket).

`GET /sales` is the sales record: the recent sales, newest first, each with the
amount charged, the payment method, who recorded it and when, and its kitchen
ticket — and the count of the older ones links to the API's full list. The page
records nothing: an order is built, edited, fired and settled on the order
intake screen (`GET /orders`), and the settlement is what writes the sale
(order-intake-lifecycle D9), so the tap-to-order cart and the write form that
used to live here are gone with `POST /api/sales`.

`GET /sales/{sale_id}/ticket` is the kitchen ticket: the sale's dishes and plate
counts, dated, with no money on it — a work order, not a bill. A sale that
settles an order records no lines of its own (D1): the order's lines and event
log are the record of the dishes, so its ticket prints the order's recorded
selections, modifiers included — the same rows the order's own ticket prints. A
sale that predates orders printed its own snapshot lines, and prints those.
Either way the ticket is a plain read of rows the API serves, so it cannot show
a dish the sale or its order did not record.

Like every other page, the route goes through `layout.render_page` (the shell's
`currency`, `user` and `page` are injected there) and `layout.require_session`,
so a browser navigation without a session gets the `303 → /signin?next=…`
redirect (contracts/pages.md §1) while API-shaped requests keep the `401`
envelope.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import get_session
from app.models.sale import Sale
from app.services.orders import get_order, order_ticket_lines
from app.services.sales import get_sale, list_sales, ticket_lines
from app.ui.layout import render_page, require_session

# The page prints the tail of the sales list; the rest is linked, never hidden,
# so an older sale stays reachable through the API's windowed query (feature 005).
RECENT_SALES = 20


def create_sales_ui_router() -> APIRouter:
    """`GET /sales`: the recent-sales record and one sale's kitchen ticket."""
    router = APIRouter()

    @router.get("/sales")
    def sales_page(
        request: Request,
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[object, Depends(require_session)],
    ):
        """The sales record: what was charged, by whom, and when (feature 005)."""
        sales = list_sales(session)[:RECENT_SALES]
        total_sales = session.scalar(select(func.count()).select_from(Sale)) or 0
        return render_page(
            request,
            "sales.html",
            {
                "sales": sales,
                "total_sales": total_sales,
            },
        )

    @router.get("/sales/{sale_id}/ticket")
    def ticket_page(
        request: Request,
        session: Annotated[Session, Depends(get_session)],
        sale_id: int,
        user: Annotated[object, Depends(require_session)],
    ):
        """The kitchen ticket for one sale: dishes, plate counts, date — no prices."""
        sale = get_sale(session, sale_id)
        if sale.order_id is None:
            # A sale that predates orders recorded its own snapshot lines; those
            # are the dishes the ticket prints.
            lines = ticket_lines(sale)
        else:
            # A settlement records no lines of its own (D1): the order's lines
            # and event log are the record of the dishes, so the ticket prints
            # the order's recorded selections, the same rows its own ticket
            # prints (5.3) — modifiers included, never a price.
            lines = order_ticket_lines(get_order(session, sale.order_id))
        return render_page(
            request,
            "ticket.html",
            {
                "ticket": sale,
                "ticket_lines": lines,
            },
        )

    return router