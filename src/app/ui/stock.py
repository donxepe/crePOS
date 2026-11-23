"""The stock page (T023 + T024; SC-001, FR-004, FR-005, SC-006).

`GET /stock` renders balance, unit, minimum and the low-stock badge for every
ingredient from the same rows `GET /api/ingredients?low_stock=all` returns
(`services/stock.py::list_stock`): the page and the API cannot print different
figures for one balance (SC-002), and the comparison with the minimum is made by
the server — the manager reads a badge instead of doing the arithmetic (SC-001).

T024 adds the entry forms and the ledger under each item. The forms post to the
movement endpoints themselves (`/api/ingredients/{id}/receipts|waste|corrections`),
so the page has no second write path: what the cook submits goes through
`services/stock.py::apply_movement` exactly as an API client's request does (INV-1).
The history printed beside each form comes from `movement_row`, the same renderer
the POST response and `GET /api/ingredients/{id}/movements` use, so a recorded
quantity, user and timestamp read identically on the page and in the JSON — nothing
is re-derived, rounded or dropped (FR-003: history is never silently rewritten).

Rows arrive ordered by name from the query and are re-ordered here so items below
their minimum come first: the reorder list is at the top of the screen rather than
scattered through it (SC-006). Only ordering happens in this module; no displayed
number is computed here.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.auth import current_user, get_session
from app.models import StockMovement
from app.services.stock import list_stock, movement_row

# The page prints the tail of each item's ledger; the remainder is linked, never
# hidden, so a long history stays reachable through the history endpoint (FR-005).
RECENT_MOVEMENTS = 20


def ledger(session: Session) -> tuple[dict[int, list[dict[str, object]]], dict[int, int]]:
    """Newest movements per ingredient, plus how many movements each item has in total.

    Two queries for the whole kitchen rather than one per ingredient. The newest
    ``RECENT_MOVEMENTS`` rows are ranked in SQL and only those are hydrated, so a year
    of ledger is never loaded just to print twenty rows per item (research R8). Each
    rendered row goes through `movement_row`, so the numbers printed here are
    byte-identical to what the API returns for the same movement.
    """
    ranked = (
        select(
            StockMovement.id.label("movement_id"),
            func.row_number()
            .over(partition_by=StockMovement.ingredient_id, order_by=StockMovement.id.desc())
            .label("position"),
        )
        .subquery()
    )
    recent = session.execute(
        select(StockMovement)
        .options(joinedload(StockMovement.ingredient), joinedload(StockMovement.user))
        .join(ranked, ranked.c.movement_id == StockMovement.id)
        .where(ranked.c.position <= RECENT_MOVEMENTS)
        .order_by(StockMovement.ingredient_id, StockMovement.id.desc())
    ).scalars()

    rows: dict[int, list[dict[str, object]]] = {}
    for movement in recent:
        rows.setdefault(movement.ingredient_id, []).append(movement_row(movement))

    totals = dict(
        session.execute(
            select(StockMovement.ingredient_id, func.count()).group_by(StockMovement.ingredient_id)
        ).all()
    )
    return rows, totals


def create_stock_router() -> APIRouter:
    """The one screen a manager opens to see what is on the shelf and to book a movement."""
    router = APIRouter()

    @router.get("/stock")
    def stock_overview(
        request: Request,
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[object, Depends(current_user)],
    ):
        rows = list_stock(session, low_stock="all")
        rows.sort(key=lambda row: (not row["is_low_stock"], row["name"]))
        movements, totals = ledger(session)
        return request.app.state.templates.TemplateResponse(
            request,
            "stock.html",
            {
                "currency": request.app.state.config.currency,
                "user": user,
                "rows": rows,
                "low_count": sum(1 for row in rows if row["is_low_stock"]),
                "movements": movements,
                "totals": totals,
                "recent_limit": RECENT_MOVEMENTS,
            },
        )

    return router
