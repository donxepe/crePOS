"""Sales endpoints (feature 005; contracts §Sales).

Both routes read: a sale is written by the order lifecycle, never here.
`services/orders.py::settle_order` records the `Sale` on the move to `paid`
(order-intake-lifecycle D9), which superseded the direct recording endpoint —
`POST /api/sales` is gone, and no route in this router accepts a write.

`GET /api/sales?from&to` answers the sales list newest-first, and
`GET /api/sales/{sale_id}` answers one sale — the shape the sales page prints
and a receipt reprint needs. Both bounds are inclusive and read in UTC through
the shared `app.api.parsing.parse_window_bound`, exactly as the production log
reads them.

No arithmetic happens here: the line prices and the total are the snapshots the
settlement wrote, rendered by `services/sales.py::sale_row` — the same renderer
the sales page (feature 005) uses, so the amount a client reads and the amount
a clerk sees cannot disagree (INV-5).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.parsing import parse_window_bound
from app.auth import current_user, get_session
from app.services.sales import get_sale_row, list_sales


def create_sales_router() -> APIRouter:
    """`/api/sales`: read the sales list and read one sale."""
    router = APIRouter(prefix="/api/sales")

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
