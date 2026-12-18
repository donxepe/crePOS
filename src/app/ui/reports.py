"""The reports page (T046; FR-012, SC-005; data-model.md `price_unknown`).

`GET /reports` is the screen an owner opens instead of a spreadsheet: a per-dish
cost / plate / margin table, a period picker that re-renders the page for the chosen
window, and what the stock on the shelf is worth right now. Every figure is the one the
API already answers with — `services/recipes.py::recipe_catalog` for the dish table (the
exact rows `GET /api/recipes` returns), `services/summaries.py::period_summary` for the
window (the payload `GET /api/summaries/period` returns, T044/T045), and
`services/summaries.py::stock_valuation` for the shelf — so the page and the endpoint
cannot report different numbers for the same ledger (SC-002). No reported figure is
computed here or in the template; the only arithmetic in this module is the date maths
behind the preset links.

The sales-and-revenue section (sales-reports change, D5) reads
`services/sales.py::sales_summary` once for the same window the page's bounds name —
the exact payload `GET /api/summaries/sales` returns — so page and endpoint cannot
disagree, and the section renders no figure of its own.

The window is a plain GET form: `?from=2026-10-22&to=2026-11-22`. Bounds go through the
same `api/parsing.py::parse_window_bound` the production log and the summary endpoint use,
so a bare date means the whole UTC day at both ends, an omitted bound leaves that side
open, and an unreadable bound is the contract 400 envelope naming the field rather than
an empty report. Dish costs and the shelf value are always "at the prices in force now";
only the production rows, the waste section and the four movement totals are frozen to
the window (INV-5).

`price_unknown` is why the page carries its own unpriced sections: an unpriced movement
has no snapshot, so it adds 0 cents to the contract's totals, and printing `0.00` there
would read as "this stock moved for free" (data-model.md: summaries report those rows as
unpriced, not as a 0 value). The service hands the page the flagged rows — waste items
carry `price_unknown`, the shelf valuation names the ingredients with no price in force,
and `unpriced_movements` lists every unpriced row in the window with its quantity and
entry time — and the template prints them as unpriced.

T017 (feature 003) wires the route through `layout.render_page` — the shell's
`currency`, `user` and `page` are injected there — and rewrote the template to extend
`base.html`; the route's context and figures are otherwise unchanged. It also swaps
`current_user` for `layout.require_session`, so a browser navigation without a session
gets the `303 → /signin?next=/reports` redirect the page contract promises
(contracts/pages.md §1) while a JSON request still gets the `401` envelope verbatim.
"""

from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.api.parsing import parse_window_bound
from app.auth import get_session
from app.models import utc_now
from app.services.recipes import recipe_catalog
from app.services.sales import sales_summary
from app.services.summaries import period_summary, stock_valuation, unpriced_movements
from app.ui.layout import render_page, require_session

# The quick windows the picker links to, so SC-005's 30-day report is one click. A
# `days` value of 0 means "no bounds at all" — the whole ledger.
PRESET_WINDOWS: tuple[tuple[str, int], ...] = (("Last 7 days", 7), ("Last 30 days", 30), ("Whole ledger", 0))


def preset_links() -> list[dict[str, str]]:
    """The quick windows as `from`/`to` query strings, dated in UTC like the ledger.

    "Last 30 days" is today plus 29 days back, inclusive at both ends — the same whole
    UTC day the bound parser applies to a bare date (SC-005).
    """
    today = utc_now().date()
    links = []
    for label, days in PRESET_WINDOWS:
        if days == 0:
            links.append({"label": label, "from": "", "to": ""})
        else:
            links.append({"label": label, "from": (today - timedelta(days=days - 1)).isoformat(), "to": today.isoformat()})
    return links


def create_reports_ui_router() -> APIRouter:
    """`GET /reports`: the dish cost table, the period summary, the sales-and-revenue
    section, the shelf value."""
    router = APIRouter()

    @router.get("/reports")
    def reports(
        request: Request,
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[object, Depends(require_session)],
        from_date: Annotated[str | None, Query(alias="from", description="ISO-8601 date or datetime, inclusive")] = None,
        to_date: Annotated[str | None, Query(alias="to", description="ISO-8601 date or datetime, inclusive")] = None,
    ):
        """The report for one window, read from the same service the summary endpoint uses."""
        lower = parse_window_bound(from_date, "from", is_upper=False) if from_date else None
        upper = parse_window_bound(to_date, "to", is_upper=True) if to_date else None
        summary = period_summary(session, from_at=lower, to_at=upper)
        # The same single read `GET /api/summaries/sales` answers with (sales-reports D5):
        # one `sales_summary` call over the parsed window, no figure computed here.
        sales = sales_summary(session, from_at=lower, to_at=upper)
        valuation = stock_valuation(session)
        # `layout.render_page` injects the shell's `currency`, `user` and `page`;
        # the page's own figures stay exactly as the services computed them.
        return render_page(
            request,
            "reports.html",
            {
                "from_date": from_date or "",
                "to_date": to_date or "",
                "window_label": window_label(from_date, to_date),
                "presets": preset_links(),
                "dishes": recipe_catalog(session),
                "summary": summary,
                "sales": sales,
                "unpriced": unpriced_movements(session, from_at=lower, to_at=upper),
                "stock_value": summary["ending_stock_value"],
                "stock_rows": valuation.rows,
                "unpriced_stock": [row for row in valuation.rows if row["price_unknown"]],
            },
        )

    return router


def window_label(from_date: str | None, to_date: str | None) -> str:
    """What the page calls the window it just read, in the words the cook typed.

    Only the two bound strings the caller sent are echoed; the instants the parser built
    from them are the service's business.
    """
    if from_date and to_date:
        return f"{from_date} to {to_date}"
    if from_date:
        return f"from {from_date} onward"
    if to_date:
        return f"up to {to_date}"
    return "the whole ledger"
