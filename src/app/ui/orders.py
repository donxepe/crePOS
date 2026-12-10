"""The order pages: the intake screen and the kitchen ticket (changes 5.3, 6.1).

`GET /orders` is the order intake screen (6.1, D8): the clerk's working order —
the newest order they hold that has not settled, been cancelled, or been
closed. While it is in the edit window (`received`/`accepted`) the screen
builds and edits it — add lines, adjust plate counts, remove lines, each
write going to the endpoint that owns the operation, the page reloading to
re-read the order from the database (FR-012); once fired it keeps its screen,
frozen, and the lifecycle carries on from it — fire, cancel, comp, settle —
until the order settles, so the whole intake → fire → settle walk happens on
one screen. A clerk holding no order in progress sees the intake form:
channel, first dish, plate count — the start of the order (3.1).

The dish grid presents the dishes in category sections (dish-categories D8):
one section per category that has dishes, in the manager's display order, and
the uncategorized dishes together in one trailing section.

The screen also feeds the picker its topping data (shared-topping-catalog D3):
`recipe_toppings` reads the groups the dish references and their visible
options — option id, name, price delta — in a dedicated read rather than the
shared `recipe_catalog`, and the template renders a hidden topping-checkbox
block per topping-bearing dish into both the start-order and add-line forms.

The screen holds no order state of its own: every control is a form posting
JSON to the API endpoint an API client uses (INV-1), and every figure it
prints — the lines, the charged total, the status — is read from the database
by `services/orders.py::working_order_row`, the same renderer the API's order
row goes through, so what the clerk sees and what the endpoint answers cannot
disagree. The order is found by the clerk's account, never by a session, so a
page reload and a session expiry followed by signing in again both restore the
same order exactly as it was left (4.2, D8).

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
from app.models.order import OrderChannel
from app.models.user import User, UserRole
from app.services.orders import (
    CANCELLABLE_ORDER_STATUSES,
    CHANNEL_NAMES,
    CHANNEL_PAYMENT_METHODS,
    CLERK_CANCELLABLE_ORDER_STATUSES,
    EDITABLE_ORDER_STATUSES,
    UNPAID_ORDER_STATUSES,
    forward_step,
    get_order,
    order_ticket_lines,
    working_order_row,
)
from app.services.recipes import recipe_catalog, recipe_toppings
from app.ui.layout import render_page, require_session

# The clerk's words for the order's next step along the forward path (D2).
# The transition endpoint stays the only write path; this only names the
# button. The move to `paid` is settlement's, not a transition's, so it is
# not here — the settle form names that step instead.
TRANSITION_LABELS = {
    "accepted": "Accept the order",
    "fired": "Fire to the kitchen",
    "ready": "Mark ready",
    "handed_off": "Hand off to the customer",
}


def _names(statuses: tuple) -> frozenset[str]:
    """The state names of a status tuple, for comparing a row's string status."""
    return frozenset(status.value for status in statuses)


def _dish_sections(dishes: list[dict[str, object]]) -> list[dict[str, object]]:
    """The intake grid's category sections (dish-categories D8, spec R3): the
    catalog's dishes grouped into one section per category that has dishes, in
    the manager's display order — `sort_order`, ties in creation order (`id`),
    the categories screen's convention (4.2) — with the uncategorized dishes
    together in one trailing section. A category with no dishes renders no
    section, and the trailing section exists exactly when uncategorized dishes
    do. Dishes keep the catalog's name order inside their section; the card
    markup itself stays Change 1's (D8)."""
    sections: dict[int, dict[str, object]] = {}
    uncategorized: list[dict[str, object]] = []
    for dish in dishes:
        category = dish["category"]
        if category is None:
            uncategorized.append(dish)
            continue
        section = sections.get(category["id"])
        if section is None:
            section = {
                "category_id": category["id"],
                "name": category["name"],
                "sort_order": category["sort_order"],
                "dishes": [],
            }
            sections[category["id"]] = section
        section["dishes"].append(dish)
    ordered = sorted(
        sections.values(), key=lambda section: (section["sort_order"], section["category_id"])
    )
    if uncategorized:
        ordered.append({"category_id": None, "name": "Uncategorized", "dishes": uncategorized})
    return ordered


def create_orders_ui_router() -> APIRouter:
    """`GET /orders` (the intake screen) and `GET /orders/{order_id}/ticket` (the kitchen ticket)."""
    router = APIRouter()

    @router.get("/orders")
    def intake_page(
        request: Request,
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[User, Depends(require_session)],
    ):
        """The order intake screen (6.1, D8): the working order, or the intake form."""
        dishes = recipe_catalog(session)
        toppings = recipe_toppings(session)
        order = working_order_row(session, user.id)
        is_manager = user.role is UserRole.MANAGER
        context: dict[str, object] = {
            "dishes": dishes,
            "dish_sections": _dish_sections(dishes),
            "toppings": toppings,
            "channels": CHANNEL_NAMES,
            "order": order,
            "is_manager": is_manager,
            "editable": False,
            "next_step": None,
            "next_label": None,
            "show_cancel": False,
            "comp_allowed": False,
            "whole_comped": False,
            "comped_line_ids": frozenset(),
            "settle_allowed": False,
            "payment_methods": [],
        }
        if order is not None:
            status = order["status"]
            # A comp is the audit record of a zeroed charge: a comped line —
            # or any line of an order comped as a whole — is frozen like a
            # fired order's lines (3.5), so the screen freezes it with it
            # rather than offering a control the endpoint would refuse.
            comp_events = [event for event in order["events"] if event["comp_amount"] is not None]
            whole_comped = any(event["comp_order_line_id"] is None for event in comp_events)
            comped_line_ids = frozenset(
                event["comp_order_line_id"] for event in comp_events if event["comp_order_line_id"] is not None
            )
            next_step = forward_step(status)
            context.update(
                {
                    "editable": status in _names(EDITABLE_ORDER_STATUSES),
                    "next_step": next_step.value if next_step is not None else None,
                    "next_label": TRANSITION_LABELS.get(next_step.value) if next_step is not None else None,
                    # Cancellation (3.4): a clerk cancels before the order is
                    # `fired`; at or after firing, only a manager; at or after
                    # handing off, never — the order is the customer's.
                    "show_cancel": status in _names(CLERK_CANCELLABLE_ORDER_STATUSES)
                    or (is_manager and status in _names(CANCELLABLE_ORDER_STATUSES)),
                    # Comp (3.5): the manager's operation on every unpaid
                    # state; the screen hides a control once the scope it
                    # would comp is already comped.
                    "comp_allowed": is_manager and status in _names(UNPAID_ORDER_STATUSES),
                    "whole_comped": whole_comped,
                    "comped_line_ids": comped_line_ids,
                    "settle_allowed": status == "handed_off",
                    # The methods this channel settles with (D5): the select
                    # lists them; uber_eats settles as PLATFORM without one —
                    # the platform collects the money, the clerk only records
                    # that it did, so no select is offered.
                    "payment_methods": [
                        method.value
                        for method in CHANNEL_PAYMENT_METHODS[OrderChannel(order["channel"])]
                    ],
                }
            )
        return render_page(request, "order_intake.html", context)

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