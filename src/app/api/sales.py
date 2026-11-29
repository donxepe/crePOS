"""Sales endpoints (feature 005; contracts §Sales).

`POST /api/sales` is a thin adapter over `services/sales.py::record_sale`: it
converts the contract body `{lines: [{recipe_id, plates}], payment_method}` and
renders the sale the service wrote. It repeats no validation — every refusal
(malformed lines or plate counts, unknown payment method naming the allowed
set, unknown dish, dish with no saved version, unknown staff account) is raised
inside the service's single `BEGIN IMMEDIATE` transaction before the first row
is written, so a refused order leaves nothing observable behind (conformance
#3), and reaches the client through the shared envelope handler in
`app/main.py` (contracts §Error format).

`GET /api/sales?from&to` answers the sales list newest-first, and
`GET /api/sales/{sale_id}` answers one sale — the shape the sales page prints
and a receipt reprint needs. Both bounds are inclusive and read in UTC through
the shared `app.api.parsing.parse_window_bound`, exactly as the production log
reads them.

No arithmetic happens here: the line prices and the total are the snapshots
`record_sale` wrote, rendered by `services/sales.py::sale_row` — the same
renderer the sales page (feature 005) uses, so the amount a client reads and
the amount a clerk sees cannot disagree (INV-5).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.api.parsing import parse_window_bound
from app.auth import current_user, get_session
from app.errors import VALIDATION_ERROR, DomainError
from app.models.user import User
from app.services.sales import get_sale_row, list_sales, record_sale, sale_row

SALE_FIELDS = ("lines", "payment_method")


class SalesOrder(BaseModel):
    """`{lines, payment_method}` (contracts §Sales).

    `extra="allow"` on purpose: unknown keys land in `model_extra` so the
    refusal can name the field the clerk actually sent instead of returning
    Pydantic's 422.
    """

    model_config = ConfigDict(extra="allow")

    lines: object
    payment_method: object


def _reject_extra_fields(extra: dict[str, object] | None) -> None:
    """Name every field this payload does not accept."""
    if not extra:
        return
    sent = ", ".join(sorted(extra))
    raise DomainError(
        VALIDATION_ERROR,
        f"recording a sale accepts only {', '.join(SALE_FIELDS)}; {sent} is not a field of this request",
        [f"sent: {sent}"],
    )


def create_sales_router() -> APIRouter:
    """`/api/sales`: record an order, read the sales list, read one sale."""
    router = APIRouter(prefix="/api/sales")

    @router.post("", status_code=201)
    def record_order(
        payload: SalesOrder,
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[User, Depends(current_user)],
    ) -> dict[str, object]:
        """Record an order: `lines` of plates sold, paid by `payment_method` (feature 005).

        The service pins the recipe versions in force at this instant, copies
        their selling prices onto the lines, sums the line totals into the
        amount charged, and refuses the whole order before writing anything if
        any part of it is invalid (conformance #3).
        """
        _reject_extra_fields(payload.model_extra)
        sale = record_sale(session, payload.lines, payload.payment_method, user_id=user.id)
        return sale_row(sale)

    @router.get("")
    def sales_list(
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[object, Depends(current_user)],
        from_date: Annotated[str | None, Query(alias="from", description="ISO-8601 date or datetime, inclusive")] = None,
        to_date: Annotated[str | None, Query(alias="to", description="ISO-8601 date or datetime, inclusive")] = None,
    ) -> list[dict[str, object]]:
        """The sales list, newest first, optionally bracketed by `from`/`to` (feature 005)."""
        # An empty bound (`from=`, what a form submits for an untouched date
        # field) leaves that side open, exactly as leaving the parameter out does.
        lower = parse_window_bound(from_date, "from", is_upper=False) if from_date else None
        upper = parse_window_bound(to_date, "to", is_upper=True) if to_date else None
        return list_sales(session, from_at=lower, to_at=upper)

    @router.get("/{sale_id}")
    def read_sale(
        sale_id: int,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[object, Depends(current_user)],
    ) -> dict[str, object]:
        """One recorded sale by id — the receipt a reprint or an API client needs."""
        return get_sale_row(session, sale_id)

    return router
