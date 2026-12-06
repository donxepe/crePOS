"""The sales pages (feature 005; record an order, print a kitchen ticket).

`GET /sales` is the counter screen: every costed dish is a tap target that adds
a plate to the order, the cart shows what has been tapped, the payment method is
picked from a fixed set, and recording the order posts JSON to
`POST /api/sales` (feature 005) — the same endpoint an API client hits, so the
page has no second write path. The cart total is a preview of the server's
arithmetic; the amount actually charged is computed by `services/sales.py` from
the snapshot prices and printed from the database after the reload (FR-012).

`GET /sales/{sale_id}/ticket` is the kitchen ticket: the sale's dishes and plate
counts, dated, with no money on it — a work order, not a bill. It is a plain
read of `services/sales.py::get_sale`, the same row the API serves, so the
ticket cannot show a dish the sale did not record.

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
from app.services.recipes import recipe_catalog
from app.services.sales import get_sale, list_sales, ticket_lines
from app.ui.layout import render_page, require_session

# The page prints the tail of the sales list; the rest is linked, never hidden,
# so an older sale stays reachable through the API's windowed query (feature 005).
RECENT_SALES = 20

# The forms of payment the counter offers, in the order the select lists them.
PAYMENT_METHODS = ("CASH", "CARD", "TRANSFER")


def create_sales_ui_router() -> APIRouter:
    """`GET /sales`: the tap-to-order screen and the recent-sales list."""
    router = APIRouter()

    @router.get("/sales")
    def sales_page(
        request: Request,
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[object, Depends(require_session)],
    ):
        """Tap dishes into an order, pick how it was paid, and record it (feature 005)."""
        dishes = recipe_catalog(session)
        sales = list_sales(session)[:RECENT_SALES]
        total_sales = session.scalar(select(func.count()).select_from(Sale)) or 0
        return render_page(
            request,
            "sales.html",
            {
                "dishes": dishes,
                "sales": sales,
                "total_sales": total_sales,
                "payment_methods": PAYMENT_METHODS,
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
        return render_page(
            request,
            "ticket.html",
            {
                "ticket": sale,
                "ticket_lines": ticket_lines(sale),
            },
        )

    return router
