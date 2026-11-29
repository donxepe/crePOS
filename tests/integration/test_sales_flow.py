"""Integration coverage for the sales flow (feature 005; tests first — Principle II).

One request-driven run of the sale story end to end at the HTTP boundary — no
service call, no SQL — in the order the story happens:

* tap two dishes into an order and record it with a payment method: the sale is
  written, the amount charged is the sum of the snapshot line prices, and the
  payment method is stored (US1);
* the kitchen ticket for that sale lists exactly the dishes and plate counts
  ordered, and carries no prices — it is what the kitchen works from (US2);
* a price change after the sale cannot rewrite what was charged: the old sale
  still reports its total, a new sale charges the new price (INV-5, INV-3);
* sales do not touch stock: recording a sale leaves every balance and the whole
  movement ledger exactly as it was — plates are deducted when they are made
  (production logging), not when they are sold;
* the sale list on the sales page is newest-first and every recorded sale is
  reachable from it (US3).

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
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"
CREPE_NAME = "Crêpe Classique"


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


class TestSaleStory:
    def test_recording_an_order_charges_the_sum_and_stores_the_payment_method(self, session):
        crepe = recipe_id(session, CREPE_NAME)
        response = session.post(
            "/api/sales",
            json={
                "lines": [{"recipe_id": crepe, "plates": 2}, {"recipe_id": crepe, "plates": 1}],
                "payment_method": "CARD",
            },
            headers=ORIGIN,
        )
        assert response.status_code == 201, response.text
        sale = response.json()
        assert sale["total"] == "9.00"  # 3 plates x 3.00, the snapshot price
        assert sale["payment_method"] == "CARD"
        assert sale["user"]["display_name"] == "Chef"

    def test_a_sale_touches_no_stock_and_no_ledger(self, session):
        crepe = recipe_id(session, CREPE_NAME)
        before_balances = balances(session)
        before_movements = movements(session)
        response = session.post(
            "/api/sales",
            json={"lines": [{"recipe_id": crepe, "plates": 5}], "payment_method": "CASH"},
            headers=ORIGIN,
        )
        assert response.status_code == 201, response.text
        assert balances(session) == before_balances
        assert movements(session) == before_movements

    def test_a_price_change_after_the_sale_cannot_rewrite_the_charge(self, session):
        crepe = recipe_id(session, CREPE_NAME)
        first = session.post(
            "/api/sales",
            json={"lines": [{"recipe_id": crepe, "plates": 2}], "payment_method": "CASH"},
            headers=ORIGIN,
        ).json()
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
        second = session.post(
            "/api/sales",
            json={"lines": [{"recipe_id": crepe, "plates": 1}], "payment_method": "CASH"},
            headers=ORIGIN,
        ).json()
        assert second["total"] == "4.50"

    def test_the_ticket_lists_exactly_the_ordered_dishes_without_prices(self, session):
        crepe = recipe_id(session, CREPE_NAME)
        sale = session.post(
            "/api/sales",
            json={"lines": [{"recipe_id": crepe, "plates": 3}], "payment_method": "CASH"},
            headers=ORIGIN,
        ).json()
        response = session.get(f"/sales/{sale['id']}/ticket", headers={"Accept": "text/html"})
        assert response.status_code == 200, response.text
        ticket = response.text
        assert CREPE_NAME in ticket
        assert "3 plate" in ticket.lower()
        assert f"Ticket #{sale['id']}" in ticket or f"#{sale['id']}" in ticket
        # A kitchen ticket is not a bill: no money figure is printed on it
        # (the negative lookahead keeps a timestamp's microseconds from matching).
        assert not re.search(r"\d+\.\d{2}(?!\d)", ticket)

    def test_the_sales_page_offers_dishes_as_taps_and_lists_recorded_sales(self, session):
        crepe = recipe_id(session, CREPE_NAME)
        sale = session.post(
            "/api/sales",
            json={"lines": [{"recipe_id": crepe, "plates": 2}], "payment_method": "CASH"},
            headers=ORIGIN,
        ).json()
        response = session.get("/sales", headers={"Accept": "text/html"})
        assert response.status_code == 200, response.text
        page = response.text
        assert CREPE_NAME in page
        assert f'data-recipe-id="{crepe}"' in page
        assert 'name="payment_method"' in page
        assert "CASH" in page and "CARD" in page and "TRANSFER" in page
        assert f'data-sale-id="{sale["id"]}"' in page
        assert f'href="/sales/{sale["id"]}/ticket"' in page

    def test_recorded_sales_appear_newest_first_in_the_api_list(self, session):
        crepe = recipe_id(session, CREPE_NAME)
        ids = [
            session.post(
                "/api/sales",
                json={"lines": [{"recipe_id": crepe, "plates": n}], "payment_method": "CASH"},
                headers=ORIGIN,
            ).json()["id"]
            for n in (1, 2, 3)
        ]
        rows = session.get("/api/sales").json()
        assert [row["id"] for row in rows] == sorted(ids, reverse=True)
