"""The order pages: the kitchen ticket of an order (change 5.3).

`GET /orders/{order_id}/ticket` is the kitchen ticket: the order's dishes,
plate counts, and the modifier options selected on each line — a work order,
not a bill, with no money on it. It is a plain read of the order's recorded
selections (`services/orders.py::get_order` + `order_ticket_lines`), the
same rows the API serves, so the ticket cannot show a dish or a
customization the order did not record. The ticket the kitchen works from
is the fired order's; an order prints whatever its lines carry, at any
state.

Like every other page, the route goes through `layout.render_page` (the
shell's `currency`, `user` and `page` are injected there) and
`layout.require_session`, so a browser navigation without a session gets
the `303 → /signin?next=…` redirect (contracts/pages.md §1) while
API-shaped requests keep the `401` envelope.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.auth import get_session
from app.services.orders import get_order, order_ticket_lines
from app.ui.layout import render_page, require_session


def create_orders_ui_router() -> APIRouter:
    """`GET /orders/{order_id}/ticket`: the kitchen ticket of one order."""
    router = APIRouter()

    @router.get("/orders/{order_id}/ticket")
    def ticket_page(
        request: Request,
        session: Annotated[Session, Depends(get_session)],
        order_id: int,
        user: Annotated[object, Depends(require_session)],
    ):
        """The kitchen ticket for one order: dishes, plate counts, and the
        selected modifiers — no prices."""
        order = get_order(session, order_id)
        return render_page(
            request,
            "ticket.html",
            {
                "ticket": order,
                "ticket_lines": order_ticket_lines(order),
            },
        )

    return router