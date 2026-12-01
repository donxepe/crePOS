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
The minimum a balance is compared against is edited by `form.edit`, which posts
`PATCH /api/ingredients/{id}` — the same edit a script makes — so changing a reorder
level needs no page-only route and writes no movement.
The history printed beside each form comes from `movement_row`, the same renderer
the POST response and `GET /api/ingredients/{id}/movements` use, so a recorded
quantity, user and timestamp read identically on the page and in the JSON — nothing
is re-derived, rounded or dropped (FR-003: history is never silently rewritten).

Rows arrive ordered by name from the query and are re-ordered here so items below
their minimum come first: the reorder list is at the top of the screen rather than
scattered through it (SC-006). Only ordering happens in this module; no displayed
number is computed here.

T011 (feature 003) wires the route through `layout.render_page` — the shell's
`currency`, `user` and `page` are injected there — and swaps `current_user` for
`layout.require_session`, so a browser navigation without a session gets the
`303 → /signin?next=/stock` the page contract promises (contracts/pages.md §1,
research R2) while every API client still gets the `401` envelope untouched.
The template now extends `base.html`: history opens only for below-minimum
items (research R6), the page carries a client-side name filter (R11), and the
empty state names the first action (FR-021). The context and the figures are
unchanged.

Feature 006 adds `GET /ingredients/{id}` to this router (research R1): the
details page prints one ingredient's stored balance and its whole ledger,
paged at `DETAILS_PAGE_SIZE` through the shared `movements_for` cursor query,
so every figure repeats what `/stock` and the API print (SC-003). An unknown
id answers by `Accept` — the shared unknown-item page at 404 for HTML
navigation, the `NOT_FOUND` envelope for every other caller — and the
display-unit form's sole home is that page (FR-004).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select, union_all
from sqlalchemy.orm import Session

from app.auth import get_session
from app.errors import NOT_FOUND, DomainError
from app.models import StockMovement
from app.models.ingredient import Ingredient
from app.models.user import User
from app.services.stock import (
    get_ingredient_row,
    list_stock,
    movement_fields,
    movements_for,
)
from app.ui.layout import _wants_html, render_page, require_session
from app.units import DISPLAY_UNITS

# The page prints the tail of each item's ledger; the remainder is linked, never
# hidden, so a long history stays reachable through the history endpoint (FR-005).
RECENT_MOVEMENTS = 20
# SQLite allows 500 terms in a compound SELECT; one batch of this size covers
# plan.md's ceiling of <200 ingredients in a single round trip, and the next
# batch is only built if a database exceeds it.
LEDGER_BATCH = 250

# The details page prints this many ledger rows per page (contracts/pages.md §2);
# the probe row beyond it decides whether the older affordance appears (research R3).
DETAILS_PAGE_SIZE = 50


def _page_cursor(value: str | None) -> int | None:
    """The `before` cursor for the HTML page: a positive integer id, else the newest page.

    The API's strict `VALIDATION_ERROR` on a malformed cursor is deliberately not
    mirrored here (contracts/pages.md §1): rendered links only ever carry valid ids,
    and a consult-only ledger must not dead-end on a hand-typed URL.
    """
    if value is None:
        return None
    try:
        cursor = int(value)
    except ValueError:
        return None
    return cursor if cursor > 0 else None


# The columns the ledger prints, in result-tuple order (see `ledger`).
LEDGER_COLUMNS = (
    StockMovement.ingredient_id,
    StockMovement.id,
    StockMovement.type,
    StockMovement.quantity_signed,
    Ingredient.unit_of_measure,
    Ingredient.display_unit,
    StockMovement.unit_cost_cents,
    User.id,
    User.login_name,
    User.display_name,
    StockMovement.created_at,
    StockMovement.source_ref,
    StockMovement.price_unknown,
)


def _recent_movements(session: Session, ingredient_ids: list[int]) -> list[tuple]:
    """The last `RECENT_MOVEMENTS` movements of every listed ingredient, minimal rows.

    Each batch is one compound SELECT of per-ingredient ``ORDER BY id DESC LIMIT
    n`` blocks, which the ``(ingredient_id, id)`` index answers as a seek per item
    (T047): a year of history is never scanned just to print twenty rows per item
    (research R8). Plain columns, not `StockMovement` entities — constructing one
    ORM object per movement was the stock page's dominant cost once ten sessions
    arrived at once (T053).
    """
    statement = None
    for start in range(0, len(ingredient_ids), LEDGER_BATCH):
        block = union_all(
            *(
                select(*LEDGER_COLUMNS)
                .join(Ingredient, Ingredient.id == StockMovement.ingredient_id)
                .join(User, User.id == StockMovement.user_id)
                .where(StockMovement.ingredient_id == ingredient_id)
                .order_by(StockMovement.id.desc())
                .limit(RECENT_MOVEMENTS)
                .subquery()
                .select()
                for ingredient_id in ingredient_ids[start : start + LEDGER_BATCH]
            )
        )
        statement = block if statement is None else union_all(statement, block)
    if statement is None:
        return []
    return session.execute(statement).all()


def ledger(session: Session) -> tuple[dict[int, list[dict[str, object]]], dict[int, int]]:
    """Newest movements per ingredient, plus how many movements each item has in total.

    The rows are grouped here because a compound SELECT does not promise an order
    across its blocks; within an ingredient the id, newest first, is the history
    order (data-model.md). Each row goes through `movement_fields`, the same
    formatter `movement_row` uses, so the numbers printed here are byte-identical
    to what the API returns for the same movement (SC-002).
    """
    ingredient_ids = [
        row[0] for row in session.execute(select(StockMovement.ingredient_id).distinct()).all()
    ]
    rows: dict[int, list[dict[str, object]]] = {}
    for (
        ingredient_id,
        movement_id,
        movement_type,
        quantity_signed,
        unit_of_measure,
        display_unit,
        unit_cost_cents,
        user_id,
        login_name,
        display_name,
        created_at,
        source_ref,
        price_unknown,
    ) in sorted(
        _recent_movements(session, ingredient_ids),
        key=lambda row: (row[0], -row[1]),
    ):
        rows.setdefault(ingredient_id, []).append(
            movement_fields(
                id=movement_id,
                type_name=movement_type.name,
                quantity_signed=quantity_signed,
                unit_of_measure=unit_of_measure,
                display_unit=display_unit,
                unit_cost_cents=unit_cost_cents,
                user_id=user_id,
                login_name=login_name,
                display_name=display_name,
                created_at=created_at,
                source_ref=source_ref,
                price_unknown=price_unknown,
            )
        )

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
        user: Annotated[object, Depends(require_session)],
    ):
        rows = list_stock(session, low_stock="all")
        rows.sort(key=lambda row: (not row["is_low_stock"], row["name"]))
        movements, totals = ledger(session)
        # T011: the shell's shared context (currency, user, page) comes from
        # `layout.render_page`; the page's own figures stay exactly as computed.
        return render_page(
            request,
            "stock.html",
            {
                "rows": rows,
                "low_count": sum(1 for row in rows if row["is_low_stock"]),
                "movements": movements,
                "totals": totals,
            },
        )

    @router.get("/ingredients/{ingredient_id}")
    def ingredient_details(
        request: Request,
        ingredient_id: int,
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[object, Depends(require_session)],
        before: Annotated[str | None, Query(description="movement id: show only movements older than this one")] = None,
    ):
        """One ingredient: its stored balance and its whole ledger, paged at `DETAILS_PAGE_SIZE`.

        Every figure is service output — `get_ingredient_row` and `movements_for`
        format the same rows `/stock` and the API print — so the page cannot
        disagree with either and computes nothing itself (SC-003, FR-003, FR-012).
        The ledger is the shared cursor query: `?before=<last shown id>` walks
        strictly older rows, and the single `.load-older` link appears only when
        the `+1` probe fetch found a further row, vanishing at the terminus
        (FR-002, research R3). An unknown id answers by `Accept` (research R1):
        an HTML navigation gets the shared unknown-item page at 404, every other
        caller keeps the `NOT_FOUND` envelope — parity with the recipe editor.
        """
        row = get_ingredient_row(session, ingredient_id)
        if row is None:
            if _wants_html(request):
                response = render_page(request, "ingredient_unknown.html", {"ingredient_id": ingredient_id})
                response.status_code = 404
                return response
            raise DomainError(NOT_FOUND, f"ingredient {ingredient_id} does not exist")

        cursor = _page_cursor(before)
        fetched = movements_for(session, ingredient_id, before=cursor, limit=DETAILS_PAGE_SIZE + 1)
        shown = fetched[:DETAILS_PAGE_SIZE]
        older_href = (
            f"/ingredients/{ingredient_id}?before={shown[-1]['id']}"
            if len(fetched) > DETAILS_PAGE_SIZE and shown
            else None
        )
        return render_page(
            request,
            "ingredient.html",
            {
                "row": row,
                "movements": shown,
                "older_href": older_href,
                "paged": cursor is not None,
                "display_options": DISPLAY_UNITS,
            },
        )

    return router
