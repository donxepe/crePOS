"""The stock page (T023 + T024; SC-001, FR-004, FR-005, SC-006).

`GET /stock` renders balance, unit, minimum and the low-stock badge for every
ingredient from the same rows `GET /api/ingredients?low_stock=all` returns
(`services/stock.py::list_stock`): the page and the API cannot print different
figures for one balance (SC-002), and the comparison with the minimum is made by
the server — the manager reads a badge instead of doing the arithmetic (SC-001).

T024 adds the entry forms. The forms post to the
movement endpoints themselves (`/api/ingredients/{id}/receipts|waste|corrections`),
so the page has no second write path: what the cook submits goes through
`services/stock.py::apply_movement` exactly as an API client's request does (INV-1).
The minimum a balance is compared against is read-only here: the ingredient-minimum
change records it from the ingredient's page through `PATCH
/api/ingredients/{id}` — the same edit a script makes — so changing a reorder
level needs no page-only route and writes no movement (spec R3).
The movement log is one global list fed by `services/stock.py::global_movements`
(feature 007): the newest entries across every ingredient, newest first, formatted
by the same `movement_fields` the POST response and `GET /api/ingredients/{id}/movements`
use, so a recorded quantity, user and timestamp read identically on the page and in
the JSON — nothing is re-derived, rounded or dropped (FR-003: history is never
silently rewritten).

Rows arrive ordered by name from the query and are re-ordered here so items below
their minimum come first: the reorder list is at the top of the screen rather than
scattered through it (SC-006). Only ordering happens in this module; no displayed
number is computed here.

T011 (feature 003) wires the route through `layout.render_page` — the shell's
`currency`, `user` and `page` are injected there — and swaps `current_user` for
`layout.require_session`, so a browser navigation without a session gets the
`303 → /signin?next=/stock` the page contract promises (contracts/pages.md §1,
research R2) while every API client still gets the `401` envelope untouched.
The template now extends `base.html`: the movement log is one collapsed-by-default
global list (feature 007 — the per-item `<details open>` panels are gone), the page
carries a client-side name filter (R11), and the empty state names the first action
(FR-021). The context and the figures are unchanged.

Feature 006 adds `GET /ingredients/{id}` to this router (research R1): the
details page prints one ingredient's stored balance and its whole ledger,
paged at `DETAILS_PAGE_SIZE` through the shared `movements_for` cursor query,
so every figure repeats what `/stock` and the API print (SC-003). An unknown
id answers by `Accept` — the shared unknown-item page at 404 for HTML
navigation, the `NOT_FOUND` envelope for every other caller — and the
display-unit form's sole home is that page (FR-004).

The ingredient-price-entry change adds the price in force to that page (spec
R2): `costing.price_at` at request time, printed as `units.format_cents`
output per the registered unit of measure — never recomputed for the display
unit — or the stated "no price recorded" when no price row is in force.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.auth import get_session
from app.errors import NOT_FOUND, DomainError
from app.models import utc_now
from app.services.costing import price_at
from app.services.stock import (
    get_ingredient_row,
    global_movements,
    list_stock,
    movements_for,
)
from app.ui.layout import _wants_html, render_page, require_session
from app.units import DISPLAY_UNITS, format_cents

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
        # Feature 007: one global log — the newest movements across every
        # ingredient, formatted by the shared service so the page cannot
        # disagree with the API or the details page (SC-003/SC-004).
        movements = global_movements(session)
        # T011: the shell's shared context (currency, user, page) comes from
        # `layout.render_page`; the page's own figures stay exactly as computed.
        return render_page(
            request,
            "stock.html",
            {
                "rows": rows,
                "low_count": sum(1 for row in rows if row["is_low_stock"]),
                "movements": movements,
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
        The price in force follows the same rule (ingredient-price-entry spec
        R2): `costing.price_at` at request time rendered by `format_cents` — or
        `None` when no price row is in force, which the page states as "no price
        recorded" rather than printing a zero.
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
        # The price in force (ingredient-price-entry spec R2): the price service's
        # own read at request time, rendered by the contract's money formatter — the
        # page prints it per the registered unit of measure and never recomputes it
        # for the display unit. `None` means no price row is in force.
        unit_cost = price_at(session, ingredient_id, utc_now())

        return render_page(
            request,
            "ingredient.html",
            {
                "row": row,
                "unit_cost": format_cents(unit_cost) if unit_cost is not None else None,
                "movements": shown,
                "older_href": older_href,
                "paged": cursor is not None,
                "display_options": DISPLAY_UNITS,
            },
        )

    return router
