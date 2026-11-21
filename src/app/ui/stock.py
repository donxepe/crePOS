"""The stock overview page (T023; SC-001, FR-004, SC-006).

`GET /stock` renders balance, unit, minimum and the low-stock badge for every
ingredient from the same rows `GET /api/ingredients?low_stock=all` returns
(`services/stock.py::list_stock`): the page and the API cannot print different
figures for one balance (SC-002), and the comparison with the minimum is made by
the server — the manager reads a badge instead of doing the arithmetic (SC-001).

Rows arrive ordered by name from the query and are re-ordered here so items below
their minimum come first: the reorder list is at the top of the screen rather than
scattered through it (SC-006). Only ordering happens in this module; no displayed
number is computed here.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.auth import current_user, get_session
from app.services.stock import list_stock


def create_stock_router() -> APIRouter:
    """The one screen a manager opens to see what is on the shelf."""
    router = APIRouter()

    @router.get("/stock")
    def stock_overview(
        request: Request,
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[object, Depends(current_user)],
    ):
        rows = list_stock(session, low_stock="all")
        rows.sort(key=lambda row: (not row["is_low_stock"], row["name"]))
        return request.app.state.templates.TemplateResponse(
            request,
            "stock.html",
            {
                "currency": request.app.state.config.currency,
                "user": user,
                "rows": rows,
                "low_count": sum(1 for row in rows if row["is_low_stock"]),
            },
        )

    return router
