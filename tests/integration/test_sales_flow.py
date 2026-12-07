"""Integration coverage for the sales flow (feature 005; migrated by change 6.2).

One request-driven run of the sale story end to end at the HTTP boundary — no
service call, no SQL — in the order the story happens. A sale is now written by
order settlement (order-intake-lifecycle D9), so every sale here is an order
taken all the way to `paid`:

* settling an order writes the sale: the amount charged is the order's charged
  total, the payment method is stored, and the sale carries no lines of its own
  — the order's lines and event log are the record of the dishes (D1);
* a price change after the sale cannot rewrite what was charged: the old sale
  still reports its total, a new order charges the new price (INV-5, INV-3);
* the kitchen ticket for that sale lists exactly the dishes and plate counts
  ordered, and carries no prices — it is what the kitchen works from (US2);
* a settlement touches no stock: it leaves every balance and the whole movement
  ledger exactly as it was — plates are deducted when they are made (production
  logging), not when they are sold;
* the sales page lists the recorded sales newest-first with their tickets, and
  holds no write path of its own;
* every recorded sale is reachable from the API's list (US3).

The 008 client-side cart this file used to cover is gone with `POST /api/sales`:
the stories about an edited or partially-removed tapped order posting
`{recipe_id, plates}` from a browser store pinned that write path's payload, and
the order endpoints now own editing — covered by the order tests.

Isolation (Principle III): every test gets its own database in `tmp_path`.
"""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.cli import seed_demo
from app.main import create_app

BASE_URL = "http://testserver"
ORIGIN = {"Origin": BASE_URL}
HTML_ACCEPT = {"Accept": "text/html"}
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"
CREPE_NAME = "Crêpe Classique"

# The forward path (design D2), in order; settlement is the move to `paid`.
FORWARD = ["received", "accepted", "fired", "ready", "handed_off", "paid", "closed"]


@pytest.fixture()
def db_path(tmp_path) -> Path:
    return tmp_path / "kitchen.db"


@pytest.fixture()
def client(db_path, monkeypatch) -> Iterator[TestClient]:
    """An app over a throwaway database; no state is shared between tests."""
    monkeypatch.setenv("CREPOS_DB", str(db_path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", "sales-flow-only-secret")
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture()
def session(db_path, client) -> TestClient:
    """A logged-in client over the quickstart fixture."""
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    login = client.post(
        "/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN
    )
    assert login.status_code == 200, f"seed-demo account login failed: {login.status_code} {login.text}"
    return client


def recipe_id(client: TestClient, name: str) -> int:
    rows = client.get("/api/recipes").json()
    by_name = {row["name"]: row for row in rows}
    assert name in by_name, f"seeded dish {name!r} missing from the catalog"
    return by_name[name]["id"]


def balances(client: TestClient) -> dict:
    return {row["name"]: row["quantity"] for row in client.get("/api/ingredients").json()}


def movements(client: TestClient) -> list:
    """The whole movement ledger, read through the per-ingredient history endpoint."""
    ledger = []
    for row in client.get("/api/ingredients").json():
        ledger.extend(client.get(f"/api/ingredients/{row['id']}/movements").json())
    return ledger


def settled_sale(client: TestClient, *, plates: int = 2, method: str = "CASH") -> dict:
    """One counter order taken all the way to a sale: intake, forward path, settle."""
    order = client.post(
        "/api/orders",
        json={"channel": "counter", "lines": [{"recipe_id": recipe_id(client, CREPE_NAME), "plates": plates}]},
        headers=ORIGIN,
    )
    assert order.status_code == 201, order.text
    order_id = order.json()["id"]
    status = order.json()["status"]
    while status != "handed_off":
        nxt = FORWARD[FORWARD.index(status) + 1]
        moved = client.post(f"/api/orders/{order_id}/transition", json={"to_status": nxt}, headers=ORIGIN)
        assert moved.status_code == 200, moved.text
        status = moved.json()["status"]
    sale = client.post(f"/api/orders/{order_id}/settle", json={"payment_method": method}, headers=ORIGIN)
    assert sale.status_code == 201, sale.text
    return sale.json()


class TestSaleStory:
    def test_settling_an_order_charges_its_total_and_stores_the_payment_method(self, session):
        sale = settled_sale(session, plates=3, method="CARD")
        assert sale["total"] == "9.00"  # 3 plates x 3.00, the order's charged total
        assert sale["payment_method"] == "CARD"
        assert sale["user"]["display_name"] == "Chef"
        # The settlement records no lines of its own (D1): the order's lines and
        # event log are the record of the dishes.
        assert sale["lines"] == []

    def test_a_settlement_touches_no_stock_and_no_ledger(self, session):
        before_balances = balances(session)
        before_movements = movements(session)
        settled_sale(session, plates=5)
        assert balances(session) == before_balances
        assert movements(session) == before_movements

    def test_a_price_change_after_the_sale_cannot_rewrite_the_charge(self, session):
        crepe = recipe_id(session, CREPE_NAME)
        first = settled_sale(session, plates=2)
        catalog = session.get("/api/recipes").json()
        header = next(row for row in catalog if row["id"] == crepe)
        lines = [
            {"ingredient_id": line["ingredient_id"], "quantity_per_batch": line["quantity_per_batch"]}
            for line in header["lines"]
        ]
        saved = session.put(
            f"/api/recipes/{crepe}",
            json={"plates_per_batch": header["plates_per_batch"], "selling_price": "4.50", "lines": lines},
            headers=ORIGIN,
        )
        assert saved.status_code == 201, saved.text
        assert session.get(f"/api/sales/{first['id']}").json()["total"] == "6.00"
        second = settled_sale(session, plates=1)
        assert second["total"] == "4.50"

    def test_the_ticket_lists_exactly_the_ordered_dishes_without_prices(self, session):
        sale = settled_sale(session, plates=3)
        response = session.get(f"/sales/{sale['id']}/ticket", headers=HTML_ACCEPT)
        assert response.status_code == 200, response.text
        ticket = response.text
        assert CREPE_NAME in ticket
        assert "3 plate" in ticket.lower()
        assert f"#{sale['id']}" in ticket
        # A kitchen ticket is not a bill: no money figure is printed on it
        # (the negative lookahead keeps a timestamp's microseconds from matching).
        assert not re.search(r"\d+\.\d{2}(?!\d)", ticket)

    def test_the_sales_page_lists_recorded_sales_without_a_write_path(self, session):
        sale = settled_sale(session, plates=2)
        response = session.get("/sales", headers=HTML_ACCEPT)
        assert response.status_code == 200, response.text
        page = response.text
        assert f'data-sale-id="{sale["id"]}"' in page
        assert f'href="/sales/{sale["id"]}/ticket"' in page
        assert sale["total"] in page
        assert sale["payment_method"] in page
        # The page records nothing: an order is built and settled on /orders (D9).
        assert 'action="/api/' not in page
        assert 'href="/orders"' in page

    def test_recorded_sales_appear_newest_first_in_the_api_list(self, session):
        ids = [settled_sale(session, plates=n)["id"] for n in (1, 2, 3)]
        rows = session.get("/api/sales").json()
        assert [row["id"] for row in rows] == sorted(ids, reverse=True)