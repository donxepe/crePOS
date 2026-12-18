"""The period-summary endpoint (T045; contracts/http-api.md §Production & reports; FR-012, SC-005)
and the sales-summary endpoint (sales-reports change, task 3.2; design D5).

`GET /api/summaries/period?from&to` is a thin adapter over
`services/summaries.py::period_summary` (T044): it turns the two query parameters into
instants and hands back the four contract sections the service already builds —
`production_cost_by_dish`, `waste`, `movement_totals` and `ending_stock_value` — with no
arithmetic of its own. That is what makes the payload stable: every figure is read from
the row's stored snapshot (`ProductionEntry.total_cost_cents`,
`StockMovement.unit_cost_cents`), never from today's price table, so a price row
appended after `from` cannot rewrite a period a cook already read (INV-5). Only
`ending_stock_value` re-prices, at the price in force now (FR-012).

`GET /api/summaries/sales?from&to` is the same adapter over
`services/sales.py::sales_summary`: the revenue report lives on its own endpoint, next
to `/period`, with the same `current_user` dependency and the same bound-parsing block,
so the frozen period payload keeps exactly its four sections and page and endpoint
cannot disagree (SC-002).

Both bounds are inclusive and read in UTC, the zone `created_at` is stored in, using the
same `parsing.parse_window_bound` the production log uses: `from=2026-11-22` starts at
00:00:00 that day and `to=2026-11-22` runs to its last microsecond, so a whole calendar
day is inside the window (SC-005's 30-day report is asked for as
`from=<today-30>&to=<today>`). Omitting a bound leaves that side open — no bound at all
means "everything on the ledger". A bound `fromisoformat` cannot read is refused with a
400 envelope naming the field, never with an empty period silently substituted.

Money and quantity strings are rendered by the service, so the route returns exactly the
2 dp / 3 dp decimal strings the contract guarantees (research R3), and an unpriced
movement arrives with `price_unknown: true` rather than as a 0.00 value.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.parsing import parse_window_bound
from app.auth import current_user, get_session
from app.services.sales import sales_summary
from app.services.summaries import period_summary


def create_summaries_router() -> APIRouter:
    """`/api/summaries`: the period and sales reports."""
    router = APIRouter(prefix="/api/summaries")

    @router.get("/period")
    def read_period(
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[object, Depends(current_user)],
        from_date: Annotated[str | None, Query(alias="from", description="ISO-8601 date or datetime, inclusive")] = None,
        to_date: Annotated[str | None, Query(alias="to", description="ISO-8601 date or datetime, inclusive")] = None,
    ) -> dict[str, object]:
        """Production by dish, waste, movement totals and stock value for the window (FR-012).

        The window brackets the ledger: dish rows are the runs logged inside it, the
        waste section the `WASTE` rows inside it, and the four movement totals the value
        of every row inside it. `ending_stock_value` is the shelf as it stands now, at
        the prices in force now.
        """
        # An empty bound (`from=`, what the reports form submits for an untouched date
        # field) leaves that side open, exactly as leaving the parameter out does.
        lower = parse_window_bound(from_date, "from", is_upper=False) if from_date else None
        upper = parse_window_bound(to_date, "to", is_upper=True) if to_date else None
        return period_summary(session, from_at=lower, to_at=upper)

    @router.get("/sales")
    def read_sales(
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[object, Depends(current_user)],
        from_date: Annotated[str | None, Query(alias="from", description="ISO-8601 date or datetime, inclusive")] = None,
        to_date: Annotated[str | None, Query(alias="to", description="ISO-8601 date or datetime, inclusive")] = None,
    ) -> dict[str, object]:
        """Revenue for the window over the `sale` ledger (sales-reports change, D5).

        A thin adapter over `sales_summary`: totals, the fixed-key payment-method and
        channel breakdowns, the merged per-dish rows and the whole-order comp deduction,
        exactly as the service renders them — no arithmetic of this route's own, so the
        reports page (which reads the same function) and the endpoint cannot disagree.
        """
        # An empty bound (`from=`, what the reports form submits for an untouched date
        # field) leaves that side open, exactly as leaving the parameter out does.
        lower = parse_window_bound(from_date, "from", is_upper=False) if from_date else None
        upper = parse_window_bound(to_date, "to", is_upper=True) if to_date else None
        return sales_summary(session, from_at=lower, to_at=upper)

    return router
