"""Contract coverage for the sales summary endpoint (sales-reports change, task 3.1).

Pinned at the HTTP boundary for `GET /api/summaries/sales?from&to`, against the
change's delta spec and design D2–D6:

* the payload shape — exactly `{total_revenue, sale_count, by_payment_method,
  by_channel, by_dish, order_level_comp}`, every money figure a 2 dp string, the
  breakdowns fixed-key and zero-filled (D4), the per-dish rows ordered by revenue
  desc with the dish name as tie-break (D3), and a whole-order comp reported as
  its own deduction so `total_revenue = Σ dish revenue − order_level_comp` holds
  on the wire;
* the window grammar through the shared bound parser (`parsing.parse_window_bound`,
  the same one `/period` uses): both bounds inclusive — a bare date is the whole
  UTC day, an offset bound converts to UTC, a sale exactly on a bound is inside —
  and an omitted (or empty) bound leaving that side open;
* an unreadable bound refused with the 400 envelope naming the field, never a
  partial report;
* an anonymous caller refused with the standard unauthorized envelope;
* the same window answering exactly what `sales_summary` returns for the same
  instants — the endpoint is a thin adapter over the service (D5), so the figures
  cannot diverge (the page-and-endpoint-agreement requirement, SC-002).

The ledger is built the way its user builds it: settled orders over the order
endpoints (intake → forward path → comp → settle), the legacy counter sale
straight in the database (no HTTP path writes one — `POST /api/sales` is gone,
change 6.2 — and the legacy path predates orders, migration 1.3), and every
`created_at` pinned to an exact instant, since a window test names instants and
settlement writes `utc_now`.

RED by design (Principle II): `GET /api/summaries/sales` lands in task 3.2, so
every request here currently answers 404. That is the gap these tests pin; they
turn green when the endpoint exists, not by being weakened.
"""

import re
from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from helpers import DEMO_LOGIN, ORIGIN, add_manager, login, make_client
from sqlalchemy import select

from app.api.parsing import parse_window_bound
from app.db import build_engine, session_factory
from app.models.recipe import Recipe
from app.models.sale import PaymentMethod, Sale, SaleLine
from app.models.user import User
from app.services.sales import sales_summary

MANAGER_LOGIN = "manager"
MANAGER_PASSWORD = "manager-demo-password"

CREPE_NAME = "Crêpe Classique"  # the seeded dish: 3.00/plate
TACO_NAME = "Taco"  # written over the recipe endpoint at 5.50/plate

# The forward path to settlement, in order; `handed_off` is the one state that settles.
FORWARD = ["received", "accepted", "fired", "ready", "handed_off", "paid", "closed"]

SUMMARY_KEYS = {"total_revenue", "sale_count", "by_payment_method", "by_channel", "by_dish", "order_level_comp"}
DISH_KEYS = {"dish", "plates", "revenue"}
PAYMENT_METHODS = {"CASH", "CARD", "TRANSFER", "PLATFORM"}
CHANNELS = {"whatsapp", "uber_eats", "counter", "unattributed"}
MONEY_RE = re.compile(r"^\d+\.\d{2}$")


@pytest.fixture()
def manager_client(db_path: Path, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """A second client over the same database, logged in as a manager: comps are a
    manager operation (`comp_order` refuses any other role), and the clerk's cookie
    on `client` must not change — a login overwrites that client's session."""
    add_manager(db_path, MANAGER_LOGIN, MANAGER_PASSWORD)
    with make_client(db_path, monkeypatch) as manager:
        login(manager, MANAGER_LOGIN, MANAGER_PASSWORD)
        yield manager


def assert_error_envelope(response, code: str) -> dict:
    """Every non-2xx body is `{"error": {"code", "message", "details"}}` at its status."""
    status = {"VALIDATION_ERROR": 400, "UNAUTHORIZED": 401}[code]
    assert response.status_code == status, (
        f"{response.request.method} {response.request.url} returned {response.status_code}, "
        f"contract expects {status} for {code}: {response.text}"
    )
    body = response.json()
    assert isinstance(body, dict) and set(body) == {"error"}, f"body must contain only 'error': {body!r}"
    error = body["error"]
    assert set(error) == {"code", "message", "details"}, f"error envelope keys: {error!r}"
    assert error["code"] == code, f"expected code {code}, got {error['code']!r}"
    assert isinstance(error["message"], str) and error["message"]
    assert isinstance(error["details"], list)
    return error


def _recipe_id(session: TestClient, name: str) -> int:
    """The dish's id, read from the recipe catalog the API already serves."""
    rows = session.get("/api/recipes")
    assert rows.status_code == 200, rows.text
    matches = [row for row in rows.json() if row["name"] == name]
    assert matches, f"the dish {name!r} is missing from the catalog: {rows.json()!r}"
    return matches[0]["id"]


def _write_taco(session: TestClient) -> None:
    """The second dish, over the recipe endpoint: 5.50/plate on a flour line, so the
    per-dish figures differ from the crêpe's and the merge is checkable."""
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


def _write_legacy_sale(db_path: Path, *, lines: list[tuple[str, int]], payment_method: str, created_at: datetime) -> None:
    """A legacy counter sale written straight to the database: `SaleLine`s and no
    order. No HTTP path produces one — `POST /api/sales` is gone (change 6.2) — and
    the legacy path predates orders (migration 1.3), so the schema is the only way
    in, exactly as the unit tests write it. Each line snapshots the version's
    selling price, the total sums the lines (INV-5)."""
    engine = build_engine(db_path)
    try:
        with session_factory(engine)() as db:
            chef = db.scalar(select(User).where(User.login_name == DEMO_LOGIN))
            assert chef is not None, f"the seeded demo account {DEMO_LOGIN!r} is missing"
            sale = Sale(
                user_id=chef.id, payment_method=PaymentMethod[payment_method], total_cents=0, created_at=created_at
            )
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


def _pin_sale_created_at(db_path: Path, sale_id: int, created_at: datetime) -> None:
    """Pin a settled sale's `created_at`: settlement writes `utc_now`, and a window
    test names exact instants, so the instant is overwritten straight in the
    database — the same move the unit tests make."""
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
    session: TestClient,
    db_path: Path,
    *,
    channel: str,
    dishes: list[tuple[str, int]],
    method: str | None,
    created_at: datetime,
    comp_whole: bool = False,
    manager_client: TestClient | None = None,
) -> dict:
    """One settled order over HTTP — intake, the forward path to `handed_off`, an
    optional whole-order comp by the manager, settle — with the sale's `created_at`
    pinned to `created_at`. `method` is `None` only for `uber_eats`, which settles
    as PLATFORM without one. Returns the sale row the settle answered."""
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
    if comp_whole:
        comped = manager_client.post(
            f"/api/orders/{order_id}/comp", json={"reason": "the whole order is on the house"}, headers=ORIGIN
        )
        assert comped.status_code == 200, comped.text
    sale = session.post(
        f"/api/orders/{order_id}/settle", json={} if method is None else {"payment_method": method}, headers=ORIGIN
    )
    assert sale.status_code == 201, sale.text
    _pin_sale_created_at(db_path, sale.json()["id"], created_at)
    return sale.json()


def _shape_ledger(session: TestClient, db_path: Path) -> None:
    """Four sales across methods and channels, every instant pinned: a legacy CASH
    sale (crêpe 2 + taco 1 = 11.50, orderless → `unattributed`) at 10:00, a counter
    CARD order (taco 2 = 11.00) at 12:00, a whatsapp CASH order (crêpe 1 = 3.00) at
    14:00 — the three inside `2026-01-15` — and an uber_eats PLATFORM order (taco 1
    = 5.50) at 2026-01-16 09:00, outside it. Window total: 25.50 over 3 sales."""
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


def _sales_report(session: TestClient, params: dict[str, str]) -> dict:
    """`GET /api/summaries/sales?from&to` over HTTP: a 200 and the payload object."""
    query = "&".join(f"{key}={value}" for key, value in params.items())
    response = session.get("/api/summaries/sales", params=params)
    assert response.status_code == 200, (
        f"GET /api/summaries/sales{'?' + query if query else ''} -> {response.status_code}: {response.text}"
    )
    body = response.json()
    assert isinstance(body, dict), f"the sales summary must be an object, got {body!r}"
    return body


def _service_summary(db_path: Path, from_at: datetime | None, to_at: datetime | None) -> dict:
    """What `sales_summary` answers for the same instants, read straight from the
    database — the endpoint is a thin adapter over it (D5), so its figures must
    equal these exactly."""
    engine = build_engine(db_path)
    try:
        with session_factory(engine)() as db:
            return sales_summary(db, from_at=from_at, to_at=to_at)
    finally:
        engine.dispose()


# --- the payload shape: exactly the keys the report names ------------------------


def test_the_payload_shape_is_the_pinned_one(session: TestClient, db_path: Path):
    """The report's shape at the boundary: the six top-level keys and nothing else,
    every money figure a 2 dp string, the breakdowns fixed-key and zero-filled (D4),
    the per-dish rows `{dish, plates, revenue}` ordered by revenue desc with the
    dish name as tie-break (D3), both breakdowns summing to the total, and a
    comp-free ledger reporting no whole-order deduction."""
    _shape_ledger(session, db_path)
    report = _sales_report(session, {"from": "2026-01-15", "to": "2026-01-15"})

    assert set(report) == SUMMARY_KEYS, f"the payload must carry exactly the report keys, got {set(report)!r}"
    assert MONEY_RE.match(report["total_revenue"]), f"total_revenue must be a 2 dp string: {report['total_revenue']!r}"
    assert report["total_revenue"] == "25.50", (
        f"11.50 + 11.00 + 3.00 inside 2026-01-15 is 25.50, got {report['total_revenue']!r}"
    )
    assert isinstance(report["sale_count"], int) and not isinstance(report["sale_count"], bool), (
        f"sale_count must be a whole number of sales: {report['sale_count']!r}"
    )
    assert report["sale_count"] == 3, f"the window holds the 10:00, 12:00 and 14:00 sales: {report['sale_count']!r}"
    assert MONEY_RE.match(report["order_level_comp"]), f"order_level_comp must be a 2 dp string: {report['order_level_comp']!r}"
    assert report["order_level_comp"] == "0.00", f"no comp was recorded on this ledger: {report['order_level_comp']!r}"

    methods = report["by_payment_method"]
    assert set(methods) == PAYMENT_METHODS, f"every method is listed, zero-filled: {sorted(methods)!r}"
    assert methods == {"CASH": "14.50", "CARD": "11.00", "TRANSFER": "0.00", "PLATFORM": "0.00"}, (
        f"the window's methods are 11.50 + 3.00 CASH and 11.00 CARD: {methods!r}"
    )
    channels = report["by_channel"]
    assert set(channels) == CHANNELS, f"the three channels plus unattributed: {sorted(channels)!r}"
    assert channels == {"whatsapp": "3.00", "uber_eats": "0.00", "counter": "11.00", "unattributed": "11.50"}, (
        f"the orderless legacy sale is unattributed, the uber_eats sale is outside the window: {channels!r}"
    )
    total = Decimal(report["total_revenue"])
    assert sum(Decimal(value) for value in methods.values()) == total, "the method figures sum to the total"
    assert sum(Decimal(value) for value in channels.values()) == total, "the channel figures sum to the total"

    rows = report["by_dish"]
    assert isinstance(rows, list), f"by_dish must be a list of rows: {rows!r}"
    for row in rows:
        assert isinstance(row, dict) and set(row) == DISH_KEYS, f"dish rows must be exactly {DISH_KEYS}: {row!r}"
        assert isinstance(row["dish"], str) and row["dish"], f"dish must be the dish name: {row!r}"
        assert isinstance(row["plates"], int) and not isinstance(row["plates"], bool), (
            f"plates must be a whole number of plates: {row['plates']!r}"
        )
        assert row["plates"] > 0, f"a listed dish carries real plates: {row!r}"
        assert MONEY_RE.match(row["revenue"]), f"revenue must be a 2 dp string: {row['revenue']!r}"
    assert [row["dish"] for row in rows] == [TACO_NAME, CREPE_NAME], (
        f"revenue desc, name as tie-break: 16.50 before 9.00, got {[row['dish'] for row in rows]!r}"
    )
    by_dish = {row["dish"]: row for row in rows}
    assert by_dish[TACO_NAME] == {"dish": TACO_NAME, "plates": 3, "revenue": "16.50"}, (
        f"taco merges 1 legacy plate with 2 counter plates: {by_dish[TACO_NAME]!r}"
    )
    assert by_dish[CREPE_NAME] == {"dish": CREPE_NAME, "plates": 3, "revenue": "9.00"}, (
        f"crêpe merges 2 legacy plates with 1 whatsapp plate: {by_dish[CREPE_NAME]!r}"
    )


def test_a_whole_order_comp_is_its_own_deduction_and_the_figures_reconcile(
    session: TestClient, db_path: Path, manager_client: TestClient
):
    """The deduction at the boundary: a fully comped order charges zero and its comp
    is reported as its own figure, never absorbed into a dish row (D3) — the dishes
    keep their gross lines, and
    `total_revenue = Σ dish revenue − order_level_comp` holds on the wire."""
    _write_taco(session)
    comped = _settled_sale(
        session, db_path, channel="counter", method="CASH",
        dishes=[(CREPE_NAME, 1), (TACO_NAME, 1)], created_at=datetime(2026, 1, 15, 10, 0),
        comp_whole=True, manager_client=manager_client,
    )
    assert comped["total"] == "0.00", f"the fully comped order charged zero at settlement: {comped!r}"
    _write_legacy_sale(
        db_path, lines=[(CREPE_NAME, 1)], payment_method="CASH", created_at=datetime(2026, 1, 15, 11, 0)
    )  # 3.00

    report = _sales_report(session, {"from": "2026-01-15", "to": "2026-01-15"})
    assert report["order_level_comp"] == "8.50", (
        f"the whole-order comp (3.00 + 5.50) is its own deduction: {report['order_level_comp']!r}"
    )
    assert report["total_revenue"] == "3.00", f"the window charged the legacy sale only: {report['total_revenue']!r}"
    assert report["sale_count"] == 2
    by_dish = {row["dish"]: row for row in report["by_dish"]}
    assert by_dish[CREPE_NAME] == {"dish": CREPE_NAME, "plates": 2, "revenue": "6.00"}, (
        f"the comped dish keeps its gross: 3.00 comped + 3.00 legacy: {by_dish[CREPE_NAME]!r}"
    )
    assert by_dish[TACO_NAME] == {"dish": TACO_NAME, "plates": 1, "revenue": "5.50"}, (
        f"the comped dish keeps its gross: {by_dish[TACO_NAME]!r}"
    )
    dishes = sum(Decimal(row["revenue"]) for row in report["by_dish"])
    deduction = Decimal(report["order_level_comp"])
    assert dishes - deduction == Decimal(report["total_revenue"]), (
        f"the identity 6.00 + 5.50 − 8.50 = 3.00 must hold on the wire: {report!r}"
    )


# --- the window grammar: inclusive bounds and open bounds through the shared parser


def test_inclusive_bounds_include_the_exact_instants_the_parser_names(session: TestClient, db_path: Path):
    """`parse_window_bound` at the boundary, on one ledger of three legacy sales —
    at the day's first instant, at 10:00 UTC, and at the day's last microsecond:
    both ends inclusive, a bare date the whole UTC day, an offset bound converted to
    UTC, a sale exactly on a bound inside, and a whole day excluding it."""
    _write_taco(session)
    for instant in (datetime(2026, 1, 15, 0, 0, 0), datetime(2026, 1, 15, 10, 0), datetime(2026, 1, 15, 23, 59, 59, 999999)):
        _write_legacy_sale(db_path, lines=[(CREPE_NAME, 1)], payment_method="CASH", created_at=instant)

    windows = (
        ({"from": "2026-01-15", "to": "2026-01-15"}, 3, "a bare date is the whole UTC day, both ends inclusive"),
        ({"from": "2026-01-15T00:00:00"}, 3, "the first instant of the day is inside `from`"),
        ({"from": "2026-01-15T10:00:00"}, 2, "10:00 is inside, 00:00 is before it"),
        ({"to": "2026-01-15T10:00:00"}, 2, "a sale exactly on `to` is inside, 23:59:59 is after it"),
        ({"to": "2026-01-15T23:59:59.999999"}, 3, "the last microsecond of the day is inside `to`"),
        ({"to": "2026-01-14"}, 0, "the whole day before excludes every sale"),
        ({"from": "2026-01-15T12:00:00+02:00"}, 2, "12:00+02:00 is 10:00 UTC: 10:00 and 23:59:59 are inside"),
        ({"from": "2026-01-15T12:00:01+02:00"}, 1, "12:00:01+02:00 is 10:00:01 UTC: the 10:00 sale is before it"),
        ({"to": "2026-01-15T11:59:59+02:00"}, 1, "11:59:59+02:00 is 09:59:59 UTC: only 00:00 is inside"),
        ({"to": "2026-01-15T12:00:00+02:00"}, 2, "12:00+02:00 is 10:00 UTC: 00:00 and 10:00 are inside"),
    )
    for params, expected, why in windows:
        report = _sales_report(session, params)
        assert report["sale_count"] == expected, (
            f"{params} should give {expected} sales ({why}), got {report['sale_count']}: {report!r}"
        )


def test_an_omitted_bound_leaves_that_side_open(session: TestClient, db_path: Path):
    """An omitted bound — or an empty one, what the reports form submits for an
    untouched field — leaves that side open, exactly as `GET /api/summaries/period`
    already reads it: no bound at all means everything on the ledger."""
    _write_taco(session)
    _write_legacy_sale(
        db_path, lines=[(CREPE_NAME, 1)], payment_method="CASH", created_at=datetime(2026, 1, 14, 23, 0)
    )  # before
    _write_legacy_sale(
        db_path, lines=[(CREPE_NAME, 1)], payment_method="CASH", created_at=datetime(2026, 1, 15, 12, 0)
    )  # inside
    _write_legacy_sale(
        db_path, lines=[(CREPE_NAME, 1)], payment_method="CASH", created_at=datetime(2026, 1, 16, 9, 0)
    )  # after

    windows = (
        ({"from": "2026-01-15"}, 2, "an open upper bound keeps the 15th and the 16th"),
        ({"to": "2026-01-15"}, 2, "an open lower bound keeps the 14th and the 15th"),
        ({}, 3, "no bound at all means everything on the ledger"),
        ({"from": "2026-01-15", "to": ""}, 2, "an empty `to` is an omitted `to`"),
        ({"from": "", "to": "2026-01-15"}, 2, "an empty `from` is an omitted `from`"),
    )
    for params, expected, why in windows:
        report = _sales_report(session, params)
        assert report["sale_count"] == expected, (
            f"{params} should give {expected} sales ({why}), got {report['sale_count']}: {report!r}"
        )


# --- refusals at the boundary ---------------------------------------------------


def test_an_unreadable_bound_is_refused_naming_the_field(session: TestClient):
    """A mistyped bound is a 400 envelope naming the field, not a 500 and not a
    silently open window — the same rule `/period` runs on."""
    for field in ("from", "to"):
        for bound in ("not-a-date", "2026-13-01", "Nov 2026"):
            error = assert_error_envelope(
                session.get("/api/summaries/sales", params={field: bound}), "VALIDATION_ERROR"
            )
            assert any(bound in str(detail) or field in str(detail) for detail in error["details"]), (
                f"the refusal must name what is wrong with the window: {error!r}"
            )


def test_the_endpoint_requires_a_session(client: TestClient):
    """contracts §Auth: every endpoint but login requires a valid session — the
    bare `client` is the anonymous caller: the configured app, nobody signed in."""
    assert_error_envelope(client.get("/api/summaries/sales?from=2026-01-01&to=2026-12-31"), "UNAUTHORIZED")


# --- the endpoint is the service: same window, same figures ---------------------


def test_the_endpoint_answers_what_the_service_returns_for_the_same_window(session: TestClient, db_path: Path):
    """The endpoint is a thin adapter over `sales_summary` (D5): for the same
    window — closed, open-ended, and through an offset bound — it answers exactly
    what the service returns for the instants the shared parser reads, so the page
    and the API cannot disagree (SC-002)."""
    _shape_ledger(session, db_path)
    for params in (
        {"from": "2026-01-15", "to": "2026-01-15"},
        {"from": "2026-01-15"},
        {"from": "2026-01-15T12:00:00+02:00", "to": "2026-01-16"},
    ):
        over_http = _sales_report(session, params)
        from_at = parse_window_bound(params["from"], "from", is_upper=False) if "from" in params else None
        to_at = parse_window_bound(params["to"], "to", is_upper=True) if "to" in params else None
        assert over_http == _service_summary(db_path, from_at, to_at), (
            f"the endpoint must answer exactly what `sales_summary` returns for {params!r}"
        )