"""The production entry page (T037; FR-008, FR-003, SC-002; INV-1, INV-5, INV-6).

`GET /production` is the screen a cook uses to log a run: pick the dish, type the
plate count, submit. Like the stock and recipe pages there is no page-only write
route — the form posts JSON to `POST /api/production` (T036), the same endpoint an
API client hits, so the run goes through `services/production.py::log_production`
and its V-1 check inside one `BEGIN IMMEDIATE` transaction exactly as any other
client's request does (INV-1). A 409 comes back with the contract's shortfall rows
and the page prints them as a list: every ingredient short, what the run needs and
what is on the shelf (spec US3 scenario 2).

Nothing on the screen is computed in the browser. The log rows are
`services/production.py::production_row` — the identical renderer
`GET /api/production` uses — and the balances come from
`services/stock.py::list_stock`, the same rows `GET /api/ingredients` returns, so
the quantity and the total a cook reads are byte-for-byte the quantity the
movement booked (INV-1, INV-5, INV-6): "staff see what left stock, not a figure
that quietly differs from it". After a successful run the page reloads and re-reads
from the database rather than echoing what the browser just posted.

Only the picker ordering and the cap of the printed log are decided here; no
displayed number is derived in this module.

T013 (feature 003) wires the route through `layout.render_page` — the shell's
`currency`, `user` and `page` are injected there — and swaps `current_user`
for `layout.require_session`, so a browser navigation without a session gets
the `303 → /signin?next=/production` redirect (FR-002, research R2) while
API-shaped requests keep the `401` envelope. The ingredient→unit map the old
inline script needed is gone: the shared `/static/app.js` reads the unit a
shortfall row is quoted in from the on-hand strip's printed text
(contracts/pages.md §4), so the page carries no page-specific data any more.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import get_session
from app.models.production import ProductionEntry
from app.services.production import list_production
from app.services.recipes import recipe_catalog
from app.services.stock import list_stock
from app.ui.layout import render_page, require_session

# The page prints the tail of the log; the rest is linked, never hidden, so an
# older run stays reachable through the API's windowed query (FR-008).
RECENT_ENTRIES = 20


def create_production_ui_router() -> APIRouter:
    """`GET /production`: the run form, the on-hand strip and the log."""
    router = APIRouter()

    @router.get("/production")
    def production_page(
        request: Request,
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[object, Depends(require_session)],
    ):
        """Log a run, and show exactly what previous runs took out of stock (FR-008)."""
        entries = list_production(session)[:RECENT_ENTRIES]
        total_entries = session.scalar(select(func.count()).select_from(ProductionEntry)) or 0
        balances = list_stock(session)
        # Every figure on the page is a service row; the shell's `currency`,
        # `user` and `page` come from `layout.render_page`.
        return render_page(
            request,
            "production.html",
            {
                "dishes": recipe_catalog(session),
                "entries": entries,
                "total_entries": total_entries,
                "recent_limit": RECENT_ENTRIES,
                "balances": balances,
            },
        )

    return router
