"""Integration coverage for the reports page's sales-and-revenue section (sales-reports change, task 4.1).

Everything is asserted at the HTTP boundary, through the surface its user uses:
`GET /reports` is the screen an owner opens, `GET /api/summaries/sales` is the
endpoint it must not disagree with, and the anonymous/clerk requests are the
page's own access rules. Three things are pinned, straight from the delta spec:

* **the page and the endpoint agree** (SC-002, design D5): the page's
  sales-and-revenue section prints exactly what the endpoint answers for the
  same window — total revenue, sale count, the fixed-key payment-method and
  channel breakdowns (the legacy counter sale under `unattributed`), the
  per-dish rows in the endpoint's order, and the whole-order comp as its own
  deduction figure. A screen that recomputed any of them is a screen that can
  "quietly differ";
* **the quick-window picker reaches the section** (SC-005): every preset link
  re-renders the section for the bounds it sends — equal to the endpoint for
  those bounds, and visibly different between windows that hold different
  sales — and an empty window still renders the section at zero, never drops
  it;
* **no new gate** (delta spec "No new gate appears"): a signed-in clerk — the
  seeded demo role, not a manager — sees the section exactly as every other
  section is shown today, with the page's existing sections all still there;
  an anonymous visitor keeps the page's standing refusal (the `401` envelope
  for an API-shaped request, the `303 → /signin?next=/reports` for a browser
  navigation) verbatim.

The markup contract these tests parse (the GREEN task must grow exactly these
hooks, meaning-identical, the way the `contracts/pages.md §4` hooks are kept):
`section.sales-summary` holding `strong.sales-total`, `strong.sales-count`,
`strong.sales-comp`, `tr.payment-method-row[data-method]`,
`tr.channel-row[data-channel]` and `tr.sales-dish-row[data-dish]` rows whose
money cells print `"<figure> EUR"`. Cell labels and the section heading are
free wording; the data attributes and the figures are the contract.

RED by design (Principle II): the section lands in task 4.2, so the three
section tests currently fail — that is the gap these tests pin. The anonymous
test is the exception: it pins the access that must NOT change, so it passes
against current code and must stay green through 4.2 (a green regression pin,
not a RED test).

Isolation (Principle III): every test gets its own database in `tmp_path`.
The ledger is built the way its user builds it: settled orders over the order
endpoints (intake → forward path → settle), the legacy counter sale straight
in the database (no HTTP path writes one — `POST /api/sales` is gone, change
6.2), every `created_at` pinned to an exact instant, the same moves
`tests/contract/test_sales_summary_contract.py` makes.
"""

import re
from datetime import datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from helpers import DEMO_LOGIN, ORIGIN
from sqlalchemy import select

from app.db import build_engine, session_factory
from app.models import utc_now
from app.models.recipe import Recipe
from app.models.sale import PaymentMethod, Sale, SaleLine
from app.models.user import User

HTML = {"Accept": "text/html"}  # a browser navigation's Accept (contracts/pages.md §1/R2)
CURRENCY = "EUR"  # the env `make_client` configures the app with

CREPE_NAME = "Crêpe Classique"  # the seeded dish: 3.00/plate
TACO_NAME = "Taco"  # written over the recipe endpoint at 5.50/plate

# The forward path to settlement, in order; `handed_off` is the one state that settles.
FORWARD = ["received", "accepted", "fired", "ready", "handed_off", "paid", "closed"]

# The section's markup contract (see the module docstring).
SECTION_RE = re.compile(r'<section class="sales-summary"[^>]*>(.*?)</section>', re.DOTALL)
SALES_TOTAL_RE = re.compile(r'<strong class="sales-total">([^<]+)</strong>')
SALES_COUNT_RE = re.compile(r'<strong class="sales-count">([^<]+)</strong>')
SALES_COMP_RE = re.compile(r'<strong class="sales-comp">([^<]+)</strong>')
METHOD_ROW_RE = re.compile(r'<tr class="payment-method-row" data-method="(\w+)">(.*?)</tr>', re.DOTALL)
CHANNEL_ROW_RE = re.compile(r'<tr class="channel-row" data-channel="(\w+)">(.*?)</tr>', re.DOTALL)
DISH_ROW_RE = re.compile(r'<tr class="sales-dish-row" data-dish="([^"]+)">(.*?)</tr>', re.DOTALL)
# The page's own pre-existing hooks, re-used to pin "exactly as before".
PRESET_RE = re.compile(r'<a href="/reports\?from=([^"&]*)(&amp;to=([^"&]*))?">([^<]+)</a>')
DISH_TABLE_ROW_RE = re.compile(r'<tr class="dish-row" data-recipe-id="\d+">')
MONEY_RE = re.compile(r"-?\d+\.\d{2} EUR")


def _report(session: TestClient, *, from_date: str | None = None, to_date: str | None = None) -> str:
    params: dict[str, str] = {}
    if from_date is not None:
        params["from"] = from_date
    if to_date is not None:
        params["to"] = to_date
    response = session.get("/reports", params=params)
    assert response.status_code == 200, response.text
    return response.text


def _cells(body: str) -> list[str]:
    """Each `<td>`'s text, whitespace collapsed (attribute-order agnostic)."""
    return [re.sub(r"\s+", " ", cell).strip() for cell in re.findall(r"<td[^>]*>(.*?)</td>", body, re.DOTALL)]


def _money(body: str) -> list[str]:
    """The row's money cells: `"<figure> EUR"` fullmatches only."""
    return [cell for cell in _cells(body) if MONEY_RE.fullmatch(cell)]


def _sales_section(page: str) -> str:
    """The one sales-and-revenue section on the page, or the RED's failure."""
    sections = SECTION_RE.findall(page)
    assert len(sections) == 1, (
        'the reports page must show exactly one sales-and-revenue section '
        '(`<section class="sales-summary">`), found '
        f"{len(sections)}: the section does not exist yet (task 4.2 grows it)"
    )
    return sections[0]


def _sales_payload(session: TestClient, params: dict[str, str]) -> dict:
    """`GET /api/summaries/sales?from&to` over HTTP: a 200 and the payload object."""
    response = session.get("/api/summaries/sales", params=params)
    assert response.status_code == 200, (
        f"GET /api/summaries/sales {params!r} -> {response.status_code}: {response.text}"
    )
    return response.json()


def _assert_section_equals_payload(page: str, payload: dict) -> None:
    """The section's figures are the endpoint's figures, every one of them."""
    section = _sales_section(page)

    assert SALES_TOTAL_RE.findall(section) == [f"{payload['total_revenue']} {CURRENCY}"], (
        f"the page's total revenue is not the endpoint's {payload['total_revenue']!r}"
    )
    assert SALES_COUNT_RE.findall(section) == [str(payload["sale_count"])], (
        f"the page's sale count is not the endpoint's {payload['sale_count']!r}"
    )
    assert SALES_COMP_RE.findall(section) == [f"{payload['order_level_comp']} {CURRENCY}"], (
        f"the page's whole-order comp deduction is not the endpoint's {payload['order_level_comp']!r}"
    )

    methods = {method: _money(body) for method, body in METHOD_ROW_RE.findall(section)}
    assert methods == {key: [f"{value} {CURRENCY}"] for key, value in payload["by_payment_method"].items()}, (
        f"the page's payment-method breakdown is not the endpoint's {payload['by_payment_method']!r}"
    )
    channels = {channel: _money(body) for channel, body in CHANNEL_ROW_RE.findall(section)}
    assert channels == {key: [f"{value} {CURRENCY}"] for key, value in payload["by_channel"].items()}, (
        f"the page's channel breakdown is not the endpoint's {payload['by_channel']!r}"
    )

    dish_rows = [(dish, _cells(body)) for dish, body in DISH_ROW_RE.findall(section)]
    assert [dish for dish, _ in dish_rows] == [row["dish"] for row in payload["by_dish"]], (
        f"the page's dish rows are not the endpoint's order: {[row['dish'] for row in payload['by_dish']]!r}"
    )
    for (dish, cells), row in zip(dish_rows, payload["by_dish"], strict=True):
        assert [cell for cell in cells if MONEY_RE.fullmatch(cell)] == [f"{row['revenue']} {CURRENCY}"], (
            f"dish {dish!r} prints {cells!r}, not the endpoint's revenue {row['revenue']!r}"
        )
        assert str(row["plates"]) in cells, f"dish {dish!r} does not print the endpoint's {row['plates']!r} plates: {cells!r}"


# --- ledger builders: the same HTTP-first moves the contract tests make ------------


def _recipe_id(session: TestClient, name: str) -> int:
    rows = session.get("/api/recipes")
    assert rows.status_code == 200, rows.text
    matches = [row for row in rows.json() if row["name"] == name]
    assert matches, f"the dish {name!r} is missing from the catalog: {rows.json()!r}"
    return matches[0]["id"]


def _write_taco(session: TestClient) -> None:
    """The second dish over the recipe endpoint, at 5.50/plate, so per-dish figures differ."""
    stock = session.get("/api/ingredients?low_stock=all")
    assert stock.status_code == 200, stock.text
    flour = [item for item in stock.json() if item["name"] == "Flour"]
    assert flour, "the seeded Flour ingredient is missing"
    response = session.post(
        "/api/recipes",
        json={
            "name": TACO_NAME,
            "plates_per_batch": 3,
            "selling_price": "5.50",
            "lines": [{"ingredient_id": flour[0]["id"], "quantity_per_batch": "0.100"}],
        },
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text


def _pin_sale_created_at(db_path: Path, sale_id: int, created_at: datetime) -> None:
    """Pin a settled sale's `created_at`: settlement writes `utc_now`, and a window
    test names exact instants, so the instant is overwritten straight in the
    database — the same move the unit and contract tests make."""
    engine = build_engine(db_path)
    try:
        with session_factory(engine)() as db:
            sale = db.get(Sale, sale_id)
            assert sale is not None, f"sale {sale_id} was not written"
            sale.created_at = created_at
            db.commit()
    finally:
        engine.dispose()


def _settled_sale(
    session: TestClient, db_path: Path, *, channel: str, dishes: list[tuple[str, int]], method: str | None, created_at: datetime
) -> dict:
    """One settled order over HTTP — intake, the forward path to `handed_off`, settle —
    with the sale's `created_at` pinned to `created_at`. `method` is `None` only for
    `uber_eats`, which settles as PLATFORM without one."""
    order = session.post(
        "/api/orders",
        json={"channel": channel, "lines": [{"recipe_id": _recipe_id(session, name), "plates": plates} for name, plates in dishes]},
        headers=ORIGIN,
    )
    assert order.status_code == 201, order.text
    order_id = order.json()["id"]
    status = order.json()["status"]
    while status != "handed_off":
        nxt = FORWARD[FORWARD.index(status) + 1]
        moved = session.post(f"/api/orders/{order_id}/transition", json={"to_status": nxt}, headers=ORIGIN)
        assert moved.status_code == 200, moved.text
        status = moved.json()["status"]
    sale = session.post(
        f"/api/orders/{order_id}/settle", json={} if method is None else {"payment_method": method}, headers=ORIGIN
    )
    assert sale.status_code == 201, sale.text
    _pin_sale_created_at(db_path, sale.json()["id"], created_at)
    return sale.json()


def _write_legacy_sale(db_path: Path, *, lines: list[tuple[str, int]], payment_method: str, created_at: datetime) -> None:
    """A legacy counter sale written straight to the database: `SaleLine`s and no
    order — no HTTP path produces one, and the legacy path predates orders, so
    the schema is the only way in, exactly as the unit and contract tests write
    it. Each line snapshots the version's selling price; the total sums the lines."""
    engine = build_engine(db_path)
    try:
        with session_factory(engine)() as db:
            chef = db.scalar(select(User).where(User.login_name == DEMO_LOGIN))
            assert chef is not None, f"the seeded demo account {DEMO_LOGIN!r} is missing"
            sale = Sale(user_id=chef.id, payment_method=PaymentMethod[payment_method], total_cents=0, created_at=created_at)
            db.add(sale)
            db.flush()
            total = 0
            for name, plates in lines:
                recipe = db.scalar(select(Recipe).where(Recipe.name == name))
                assert recipe is not None, f"the dish {name!r} must exist before its sale"
                version = recipe.current_version
                line_total = version.selling_price_cents * plates
                total += line_total
                db.add(
                    SaleLine(
                        sale_id=sale.id,
                        recipe_version_id=version.id,
                        plates=plates,
                        unit_price_cents=version.selling_price_cents,
                        line_total_cents=line_total,
                    )
                )
            sale.total_cents = total
            db.commit()
    finally:
        engine.dispose()


def _shape_ledger(session: TestClient, db_path: Path) -> None:
    """Five sales over two days plus today: a legacy CASH sale (crêpe 2 + taco 1 =
    11.50, orderless → `unattributed`) at 2026-01-15 10:00, a counter CARD order
    (taco 2 = 11.00) at 12:00, a whatsapp CASH order (crêpe 1 = 3.00) at 14:00,
    an uber_eats PLATFORM order (taco 1 = 5.50) at 2026-01-16 09:00, and a
    counter CARD order (crêpe 1 = 3.00) settled now. The 2026-01-15 window holds
    the first three (25.50 over 3 sales); the quick presets see only the `now`
    sale, the whole ledger sees all five — which is what makes the re-render
    test's two windows differ."""
    _write_taco(session)
    _write_legacy_sale(
        db_path, lines=[(CREPE_NAME, 2), (TACO_NAME, 1)], payment_method="CASH", created_at=datetime(2026, 1, 15, 10, 0)
    )
    _settled_sale(
        session, db_path, channel="counter", method="CARD", dishes=[(TACO_NAME, 2)], created_at=datetime(2026, 1, 15, 12, 0)
    )
    _settled_sale(
        session, db_path, channel="whatsapp", method="CASH", dishes=[(CREPE_NAME, 1)], created_at=datetime(2026, 1, 15, 14, 0)
    )
    _settled_sale(
        session, db_path, channel="uber_eats", method=None, dishes=[(TACO_NAME, 1)], created_at=datetime(2026, 1, 16, 9, 0)
    )
    _settled_sale(session, db_path, channel="counter", method="CARD", dishes=[(CREPE_NAME, 1)], created_at=utc_now())


# --- the section: page = API --------------------------------------------------------


def test_the_sales_section_prints_what_the_sales_endpoint_answers(session: TestClient, db_path: Path):
    """The page's figures are the endpoint's figures, for the same window (SC-002):
    total, count, both fixed-key breakdowns — the legacy sale under `unattributed`
    — the per-dish rows in order, and the whole-order comp as its own figure."""
    _shape_ledger(session, db_path)
    params = {"from": "2026-01-15", "to": "2026-01-15"}
    page = _report(session, from_date=params["from"], to_date=params["to"])
    payload = _sales_payload(session, params)

    _assert_section_equals_payload(page, payload)

    # Absolute anchors, so a shared bug cannot pass both sides: the window holds
    # 11.50 + 11.00 + 3.00 over three sales, and the orderless legacy sale is
    # the channel's unattributed figure.
    assert payload["total_revenue"] == "25.50" and payload["sale_count"] == 3, payload
    assert payload["by_channel"]["unattributed"] == "11.50", payload["by_channel"]
    assert f"25.50 {CURRENCY}" in page, "the window's total is not on the page at all"

    # Design D5: the section sits between the period summary and the stock value.
    assert (
        page.index('class="period-summary"') < page.index('class="sales-summary"') < page.index("Current stock value")
    ), "the sales section is not between the period summary and the stock value"


# --- the picker: the window reaches the section -------------------------------------


def test_the_quick_window_picker_rerenders_the_sales_section(session: TestClient, db_path: Path):
    """SC-005 at the section boundary: every quick window re-renders the section for
    the bounds it sends — equal to the endpoint for those bounds — and the windows
    print different figures when the ledger holds different sales; an empty window
    still renders the section at zero, never drops it."""
    _shape_ledger(session, db_path)
    page = _report(session)
    links = {label: (from_date, to_date or "") for from_date, _group, to_date, label in PRESET_RE.findall(page)}
    assert set(links) == {"Last 7 days", "Last 30 days", "Whole ledger"}, links

    figures: dict[str, dict] = {}
    for label, (from_date, to_date) in links.items():
        rendered = _report(session, from_date=from_date, to_date=to_date)
        params = {"from": from_date, "to": to_date}
        payload = _sales_payload(session, params)
        _assert_section_equals_payload(rendered, payload)
        figures[label] = payload

    assert figures["Last 7 days"]["sale_count"] == 1, figures["Last 7 days"]
    assert figures["Whole ledger"]["sale_count"] == 5, figures["Whole ledger"]
    assert figures["Last 7 days"]["total_revenue"] != figures["Whole ledger"]["total_revenue"], (
        "the picker's windows print the same figures — the section did not re-render"
    )

    # An empty window: the section answers zeros, it does not vanish.
    empty_params = {"to": (utc_now() - timedelta(days=3650)).date().isoformat()}
    empty_page = _report(session, to_date=empty_params["to"])
    empty_payload = _sales_payload(session, empty_params)
    assert empty_payload["sale_count"] == 0 and empty_payload["total_revenue"] == "0.00", empty_payload
    _assert_section_equals_payload(empty_page, empty_payload)


# --- access: no new gate -------------------------------------------------------------


def test_a_signed_in_clerk_sees_the_sales_section_with_no_new_gate(clerk: TestClient, db_path: Path):
    """The delta spec's "No new gate appears": the clerk — the seeded demo role,
    not a manager — opens the page and the section is shown exactly as every
    other section is today, the page's existing sections all still there, and the
    clerk's page equals the endpoint's answer for the clerk too."""
    _shape_ledger(clerk, db_path)
    page = _report(clerk)

    # The page is the page it always was: dish costs, period summary, stock value.
    assert DISH_TABLE_ROW_RE.findall(page), "the dish cost table vanished"
    assert 'class="period-summary"' in page and "Current stock value" in page, "an existing section vanished"
    # ...and the new section rides along, ungated, for the clerk like for anyone.
    _assert_section_equals_payload(page, _sales_payload(clerk, {}))


def test_an_anonymous_visitor_gets_the_page_exactly_as_before(client: TestClient):
    """The standing refusal, verbatim: an API-shaped request keeps the `401`
    `UNAUTHORIZED` envelope, a browser navigation keeps the
    `303 → /signin?next=/reports` — this change adds no gate, in either
    direction. (A green pin against current code: it must stay green through 4.2.)"""
    response = client.get("/reports")
    assert response.status_code == 401, response.text
    assert response.json()["error"]["code"] == "UNAUTHORIZED", response.text

    navigation = client.get("/reports", headers=HTML, follow_redirects=False)
    assert navigation.status_code == 303, navigation.text
    assert navigation.headers["location"] == "/signin?next=%2Freports", navigation.headers["location"]