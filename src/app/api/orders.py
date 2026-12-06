"""Order endpoints (order-lifecycle change 4.1–4.2; 6.1 line edits; design D1–D8).

`/api/orders` mounts the order lifecycle service as thin adapters: every
endpoint converts its body and renders the service's answer through the
same renderer the intake screen will use, and repeats no validation —
every refusal (unknown channel naming the allowed set, empty or malformed
lines, a plate count below one, a skipped state naming the forward path,
the reason gates of cancellation and comp, the manager gates of comp and
post-`fired` cancellation, the settlement methods each channel settles
with) is raised inside the service's single `BEGIN IMMEDIATE` transaction
before the first row is written, so a refused operation leaves nothing
observable behind (conformance #3), and reaches the client through the
shared envelope handler in `app/main.py` (contracts §Error format).

The endpoints, and the service operation each adapts:

* `POST /api/orders` — intake: `{channel, lines}` recorded in `received`
  (`services/orders.py::intake_order`), answered as the order row;
* `GET /api/orders?channel&status` — the order list, newest first,
  optionally filtered by channel and state (`list_orders`); an empty
  filter value leaves that side open, as leaving the parameter out does;
* `GET /api/orders/open` — the clerk's open order, found by account so a
  page reload and a session expiry with signing in again both restore it
  (`open_order_row`, 4.2, D8); a clerk with no open order is a 404;
* `GET /api/orders/{order_id}` — one order (`get_order_row`);
* `POST /api/orders/{order_id}/lines` — one dish line added to an open order
  (`services/orders.py::add_order_line`), snapshotted at the moment it is
  added; `modifiers` carries the customer's selections (5.1);
* `PATCH /api/orders/{order_id}/lines/{order_line_id}` — one line's plate
  count (`adjust_order_line`); the line keeps its price snapshot and the
  total recomputes from it (INV-5);
* `DELETE /api/orders/{order_id}/lines/{order_line_id}` — one line removed
  (`remove_order_line`); removing the last line is allowed, the empty-order
  rule is intake's (3.1);
* `POST /api/orders/{order_id}/transition` — one step along the forward
  path, `{to_status}` (`transition_order`); `paid` and `cancelled` are
  refused as targets — they are settlement's and cancellation's;
* `POST /api/orders/{order_id}/cancel` — cancellation with the required
  `{reason}` and its permission gate (`cancel_order`);
* `POST /api/orders/{order_id}/comp` — the manager's comp of one line
  (`order_line_id`) or the whole order, with the required `{reason}`
  (`comp_order`), answered as the order row whose charged total has dropped;
* `POST /api/orders/{order_id}/settle` — settlement on the move to `paid`,
  `{payment_method}` optional only for `uber_eats` (`settle_order`),
  answered as the `Sale` the settlement wrote — the revenue record D1
  separates from the order.

No arithmetic happens here: the line prices, the charged total, and the
settled amount are the service's figures — `charged_total_cents`, the sum
of line totals minus the sum of comp amounts (D5) — rendered by
`services/orders.py::order_row` and `services/sales.py::sale_row`, the
same renderers the intake screen and the sales page use, so the amount a
client reads and the amount a clerk sees cannot disagree (INV-5).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.auth import current_user, get_session
from app.errors import VALIDATION_ERROR, DomainError
from app.models.user import User
from app.services.orders import (
    add_order_line,
    adjust_order_line,
    cancel_order,
    comp_order,
    get_order_row,
    intake_order,
    list_orders,
    open_order_row,
    order_row,
    remove_order_line,
    settle_order,
    transition_order,
)
from app.services.sales import sale_row

# The fields each endpoint accepts, for the extra-field refusal that names
# what was sent instead of returning Pydantic's 422.
ORDER_FIELDS = ("channel", "lines")
TRANSITION_FIELDS = ("to_status",)
CANCEL_FIELDS = ("reason",)
COMP_FIELDS = ("reason", "order_line_id")
SETTLE_FIELDS = ("payment_method",)
LINE_FIELDS = ("recipe_id", "plates", "modifiers")
LINE_ADJUST_FIELDS = ("plates",)


class OrderIntake(BaseModel):
    """`{channel, lines}` — one intake (design D4, D7).

    `extra="allow"` on purpose: unknown keys land in `model_extra` so the
    refusal can name the field the clerk actually sent instead of returning
    Pydantic's 422.
    """

    model_config = ConfigDict(extra="allow")

    channel: object
    lines: object


class Transition(BaseModel):
    """`{to_status}` — one step along the forward path (design D2)."""

    model_config = ConfigDict(extra="allow")

    to_status: object


class Cancellation(BaseModel):
    """`{reason}` — the required free text of a cancellation (3.4)."""

    model_config = ConfigDict(extra="allow")

    reason: object


class Comp(BaseModel):
    """`{reason, order_line_id?}` — a comp of one line or the whole order
    (3.5, D5); `order_line_id` absent or null comps the whole order.

    Typed `int | None` rather than the `object` of the other fields: the
    service uses the id as a database key, not a value it parses, so a
    malformed id is refused by the request's own validation — the shared
    400 envelope — before the service is reached.
    """

    model_config = ConfigDict(extra="allow")

    reason: object
    order_line_id: int | None = None


class Settlement(BaseModel):
    """`{payment_method?}` — how an order is paid (3.6, D5); the method is
    optional only for `uber_eats`, which settles as PLATFORM without one."""

    model_config = ConfigDict(extra="allow")

    payment_method: object = None


class OrderLineAdd(BaseModel):
    """`{recipe_id, plates, modifiers?}` — one dish line added to an open
    order (6.1). The line pins the recipe version in force now and its price
    (INV-3); `modifiers` is the list of modifier option ids the customer
    selected (5.1), each snapshotted at the moment it is added."""

    model_config = ConfigDict(extra="allow")

    recipe_id: object
    plates: object
    modifiers: object = None


class OrderLineAdjust(BaseModel):
    """`{plates}` — one line's plate count (6.1); only the count changes, the
    line keeps the price snapshot taken when it was recorded (INV-5)."""

    model_config = ConfigDict(extra="allow")

    plates: object


def _reject_extra_fields(extra: dict[str, object] | None, *, fields: tuple[str, ...], action: str) -> None:
    """Name every field this payload does not accept."""
    if not extra:
        return
    sent = ", ".join(sorted(extra))
    raise DomainError(
        VALIDATION_ERROR,
        f"{action} accepts only {', '.join(fields)}; {sent} is not a field of this request",
        [f"sent: {sent}"],
    )


def create_orders_router() -> APIRouter:
    """`/api/orders`: the order lifecycle as thin adapters over the service."""
    router = APIRouter(prefix="/api/orders")

    @router.post("", status_code=201)
    def create_order(
        payload: OrderIntake,
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[User, Depends(current_user)],
    ) -> dict[str, object]:
        """Record one intake: `channel` carrying `lines` of plates (3.1, D4).

        The service starts the order in `received`, pins the recipe versions
        in force at intake, and refuses the whole intake before writing
        anything if any part of it is invalid (conformance #3).
        """
        _reject_extra_fields(payload.model_extra, fields=ORDER_FIELDS, action="recording an order intake")
        order = intake_order(session, payload.channel, payload.lines, user_id=user.id)
        return order_row(session, order)

    @router.get("")
    def order_list(
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[object, Depends(current_user)],
        channel: Annotated[str | None, Query(description="Filter to one channel: whatsapp, uber_eats, or counter")] = None,
        status: Annotated[str | None, Query(description="Filter to one state of the forward path")] = None,
    ) -> list[dict[str, object]]:
        """The order list, newest first, optionally filtered by channel and state."""
        # An empty filter (`channel=`, what a form submits for an untouched
        # select) leaves that side open, exactly as leaving the parameter out
        # does — as the sales list's empty window bounds do.
        return list_orders(
            session,
            channel=channel if channel else None,
            status=status if status else None,
        )

    @router.get("/open")
    def open_order(
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[User, Depends(current_user)],
    ) -> dict[str, object]:
        """The clerk's open order — the intake screen's restore read (4.2, D8).

        The order is found by the signed-in account, never by a session,
        so a page reload and a session expiry followed by signing in
        again both answer the same open order exactly as it was left. A
        clerk with no open order — one whose order has left the
        `received`/`accepted` window, or none at all — is a 404
        `NOT_FOUND`, not an empty order. Registered before
        `/{order_id}` so the literal `open` never reaches the id path's
        integer parse.
        """
        return open_order_row(session, user.id)

    @router.get("/{order_id}")
    def read_order(
        order_id: int,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[object, Depends(current_user)],
    ) -> dict[str, object]:
        """One order by id — the order the intake screen restores (4.2)."""
        return get_order_row(session, order_id)

    @router.post("/{order_id}/lines", status_code=201)
    def add_line(
        order_id: int,
        payload: OrderLineAdd,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[object, Depends(current_user)],
    ) -> dict[str, object]:
        """Add one dish line to an open order (6.1).

        The order must still be in the edit window (D7); the new line pins the
        recipe version in force now and its price (INV-3), and the answered
        order row carries the grown charged total. The intake screen's
        modifier picker is out of this screen's scope (5.1); `modifiers` is
        accepted for the lines a caller already carries selections for.
        """
        _reject_extra_fields(payload.model_extra, fields=LINE_FIELDS, action="adding a line to an order")
        add_order_line(session, order_id, payload.recipe_id, payload.plates, modifiers=payload.modifiers)
        return get_order_row(session, order_id)

    @router.patch("/{order_id}/lines/{order_line_id}")
    def adjust_line(
        order_id: int,
        order_line_id: int,
        payload: OrderLineAdjust,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[object, Depends(current_user)],
    ) -> dict[str, object]:
        """Change one line's plate count (6.1).

        The line keeps the price snapshot taken when it was recorded and the
        total recomputes from it (INV-5); a comped line is frozen (3.5)."""
        _reject_extra_fields(payload.model_extra, fields=LINE_ADJUST_FIELDS, action="adjusting an order line")
        adjust_order_line(session, order_id, order_line_id, payload.plates)
        return get_order_row(session, order_id)

    @router.delete("/{order_id}/lines/{order_line_id}")
    def remove_line(
        order_id: int,
        order_line_id: int,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[object, Depends(current_user)],
    ) -> dict[str, object]:
        """Remove one line from an open order (6.1).

        Removing the last line is allowed — an open order is work in progress,
        and the empty-order rule is intake's (3.1)."""
        remove_order_line(session, order_id, order_line_id)
        return get_order_row(session, order_id)

    @router.post("/{order_id}/transition")
    def transition(
        order_id: int,
        payload: Transition,
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[User, Depends(current_user)],
    ) -> dict[str, object]:
        """Move the order one step along the forward path (3.3, D2).

        `paid` and `cancelled` are refused as targets: the move to `paid` is
        settlement's operation, and cancellation carries the reason and the
        permission gate a transition does not.
        """
        _reject_extra_fields(payload.model_extra, fields=TRANSITION_FIELDS, action="transitioning an order")
        order = transition_order(session, order_id, payload.to_status, user_id=user.id)
        return order_row(session, order)

    @router.post("/{order_id}/cancel")
    def cancel(
        order_id: int,
        payload: Cancellation,
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[User, Depends(current_user)],
    ) -> dict[str, object]:
        """Cancel the order with the required reason (3.4).

        A clerk cancels only before the order is `fired`; at or after
        `fired` only a manager can; at or after `handed_off` the order is
        the customer's and cancellation is refused.
        """
        _reject_extra_fields(payload.model_extra, fields=CANCEL_FIELDS, action="cancelling an order")
        order = cancel_order(session, order_id, payload.reason, user_id=user.id)
        return order_row(session, order)

    @router.post("/{order_id}/comp")
    def comp(
        order_id: int,
        payload: Comp,
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[User, Depends(current_user)],
    ) -> dict[str, object]:
        """Comp one line (`order_line_id`) or the whole order (3.5, D5).

        A manager operation, refused once the order is `paid`: the comp is
        an event carrying the comped scope and amount, never a mutation of a
        line, and the answered order row carries the charged total the comp
        has dropped.
        """
        _reject_extra_fields(payload.model_extra, fields=COMP_FIELDS, action="comping an order")
        event = comp_order(
            session, order_id, payload.reason, user_id=user.id, order_line_id=payload.order_line_id
        )
        return get_order_row(session, event.order_id)

    @router.post("/{order_id}/settle", status_code=201)
    def settle(
        order_id: int,
        payload: Settlement,
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[User, Depends(current_user)],
    ) -> dict[str, object]:
        """Settle the order on the move to `paid` (3.6, D1/D5).

        The answer is the `Sale` the settlement wrote — the revenue record
        D1 separates from the order — carrying the charged amount and the
        method the channel settles with. `payment_method` is optional only
        for `uber_eats`, which settles as PLATFORM without one.
        """
        _reject_extra_fields(payload.model_extra, fields=SETTLE_FIELDS, action="settling an order")
        sale = settle_order(session, order_id, payload.payment_method, user_id=user.id)
        return sale_row(sale)

    return router