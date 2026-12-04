"""Integration coverage for the sales flow (feature 005; tests first — Principle II).

One request-driven run of the sale story end to end at the HTTP boundary — no
service call, no SQL — in the order the story happens:

* tap two dishes into an order and record it with a payment method: the sale is
  written, the amount charged is the sum of the snapshot line prices, and the
  payment method is stored (US1);
* an edited order records exactly as the order list showed it: the stored
  lines, plate counts, and total are the server's arithmetic over the edited
  payload, and a price change while the order waits is charged at the
  snapshot in force at recording — the tapped price never dictates it
  (feature 008 US1, FR-005/FR-009);
* an order edited down by removing a line records only the remaining dish, at
  its tapped count, and an order edited down to nothing is still refused
  (feature 008 US2, FR-002/FR-005/FR-006);
* the order restored from the persisted snapshot records exactly the snapshot's
  order — the payload read back from the store carries `{recipe_id, plates}`,
  never the display-only fields, and the stored sale is the server's arithmetic
  over it (feature 008 US3, FR-005/FR-009/FR-011 scenario 3);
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


class TestEditedOrderRecordedVerbatim:
    """FR-005/FR-009 (feature 008 US1): the recorded sale is exactly the edited
    order — the stored lines, plate counts, and total are the server's
    arithmetic over the edited payload, and no client value dictates the
    charged amount."""

    def test_an_edited_order_records_exactly_the_edited_lines_and_total(self, session):
        """US1's independent test at the API boundary: the order list showed the
        dish at 2 plates (tapped 3, corrected with the stepper), and the posted
        payload is exactly that edited order — `{recipe_id, plates}`, nothing
        else (FR-009: the client never dictates the amount)."""
        crepe = recipe_id(session, CREPE_NAME)
        response = session.post(
            "/api/sales",
            json={"lines": [{"recipe_id": crepe, "plates": 2}], "payment_method": "CASH"},
            headers=ORIGIN,
        )
        assert response.status_code == 201, response.text
        sale = response.json()
        assert sale["total"] == "6.00"  # 2 plates x 3.00 — the server's arithmetic over the edit
        assert len(sale["lines"]) == 1, "the edited order records exactly its lines"
        line = sale["lines"][0]
        assert line["recipe_id"] == crepe
        assert line["recipe_name"] == CREPE_NAME
        assert line["plates"] == 2
        assert line["unit_price"] == "3.00"
        assert line["line_total"] == "6.00"
        # The stored sale reads back exactly as the edited order showed it (FR-005).
        stored = session.get(f"/api/sales/{sale['id']}").json()
        assert stored["total"] == "6.00"
        assert [(row["recipe_id"], row["plates"], row["line_total"]) for row in stored["lines"]] == [
            (crepe, 2, "6.00")
        ]

    def test_the_charge_is_the_snapshot_at_recording_not_the_tapped_price(self, session):
        """FR-009 + the spec edge case: a dish whose price changes while the
        edited order waits is charged at the server's snapshot at the moment of
        recording — the price the line showed when the dish was tapped never
        dictates the amount."""
        crepe = recipe_id(session, CREPE_NAME)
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
        # The line showed 3.00 when the dish was tapped; the order is edited to
        # 2 plates; recording charges the snapshot in force now: 2 x 4.50.
        sale = session.post(
            "/api/sales",
            json={"lines": [{"recipe_id": crepe, "plates": 2}], "payment_method": "CARD"},
            headers=ORIGIN,
        ).json()
        assert sale["total"] == "9.00"
        assert sale["lines"][0]["plates"] == 2
        assert sale["lines"][0]["unit_price"] == "4.50"
        assert sale["lines"][0]["line_total"] == "9.00"


class TestRemovedLineRecordedVerbatim:
    """FR-002/FR-005/FR-006 (feature 008 US2): the recorded sale is exactly the
    edited order after a line removal — the removed dish is gone, the remaining
    dish keeps its tapped count — and an order edited down to nothing is still
    refused."""

    def test_an_order_with_one_of_two_lines_removed_records_only_the_remaining_dish(self, session):
        """US2's independent test at the API boundary: the order was tapped with
        two dishes; the clerk removed the galette line, so the posted payload is
        exactly the edited order — the crepe at its tapped count, nothing else
        (FR-009: the client never dictates the amount)."""
        crepe = recipe_id(session, CREPE_NAME)
        flour = next(row["id"] for row in session.get("/api/ingredients").json() if row["name"] == "Flour")
        galette = session.post(
            "/api/recipes",
            json={
                "name": "Lemon galette",
                "plates_per_batch": "8",
                "selling_price": "4.50",
                "lines": [{"ingredient_id": flour, "quantity_per_batch": "0.250"}],
            },
            headers=ORIGIN,
        )
        assert galette.status_code == 201, galette.text
        # The tapped order was {crepe x2, galette x1}; the removal leaves the
        # crepe at its tapped count, and that one line is the whole payload.
        response = session.post(
            "/api/sales",
            json={"lines": [{"recipe_id": crepe, "plates": 2}], "payment_method": "CASH"},
            headers=ORIGIN,
        )
        assert response.status_code == 201, response.text
        sale = response.json()
        assert len(sale["lines"]) == 1, "the removed line is gone from the recorded sale"
        line = sale["lines"][0]
        assert line["recipe_id"] == crepe
        assert line["recipe_name"] == CREPE_NAME
        assert line["plates"] == 2  # the remaining dish at its tapped count
        assert line["unit_price"] == "3.00"
        assert line["line_total"] == "6.00"
        assert sale["total"] == "6.00"
        # The stored sale reads back exactly as the edited order showed it (FR-005).
        stored = session.get(f"/api/sales/{sale['id']}").json()
        assert [(row["recipe_id"], row["plates"]) for row in stored["lines"]] == [(crepe, 2)]

    def test_an_order_edited_down_to_nothing_is_still_refused(self, session):
        """FR-006 + US2 scenario 3 at the API boundary: removing the last line
        leaves an empty order, and recording it is refused — the unchanged
        server-side half of the on-screen refusal, storing nothing."""
        response = session.post(
            "/api/sales",
            json={"lines": [], "payment_method": "CASH"},
            headers=ORIGIN,
        )
        assert response.status_code == 400, response.text
        assert response.json()["error"]["code"] == "VALIDATION_ERROR"
        assert session.get("/api/sales").json() == [], "the refused order stores nothing"


class TestRestoredOrderRecordsVerbatim:
    """FR-005/FR-009/FR-011 (feature 008 US3): the order restored from the
    persisted snapshot records exactly as the snapshot described it — the
    payload read back from the store carries `{recipe_id, plates}` per line,
    never the display-only `name`/`price_cents`, and the stored sale is the
    server's arithmetic over it."""

    def test_an_order_read_back_from_the_persisted_shape_records_exactly_it(self, session):
        """US3's independent test at the API boundary: the order was edited (the
        crepe corrected 3 → 2 with the stepper) and the reload restored it from
        the §7 snapshot; recording reads the order back from that persisted
        shape and posts exactly it — the display-only fields never leave the
        device (FR-009) — and the stored sale matches the snapshot's order."""
        crepe = recipe_id(session, CREPE_NAME)
        # The §7 snapshot as written after every change: the edited order in the
        # persisted shape, display-only `name`/`price_cents` included.
        snapshot = {
            "lines": [
                {"recipe_id": crepe, "name": CREPE_NAME, "price_cents": 300, "plates": 2},
            ],
            "payment_method": "CARD",
        }
        # Recording reads the order back from the persisted shape: the payload
        # carries {recipe_id, plates} per line — the display-only fields never
        # leave the device (FR-009) — plus the payment method as chosen.
        payload = {
            "lines": [
                {"recipe_id": line["recipe_id"], "plates": line["plates"]} for line in snapshot["lines"]
            ],
            "payment_method": snapshot["payment_method"],
        }
        response = session.post("/api/sales", json=payload, headers=ORIGIN)
        assert response.status_code == 201, response.text
        sale = response.json()
        assert sale["payment_method"] == "CARD", "the restored payment method records as chosen"
        assert len(sale["lines"]) == 1, "the restored order records exactly its lines"
        line = sale["lines"][0]
        assert line["recipe_id"] == crepe
        assert line["recipe_name"] == CREPE_NAME
        assert line["plates"] == 2, "the edited count the snapshot carried — not the original taps"
        assert line["unit_price"] == "3.00"
        assert line["line_total"] == "6.00"
        assert sale["total"] == "6.00", "the server's arithmetic over the edited order (FR-005)"
        # The stored sale reads back exactly as the restored order showed it (FR-005).
        stored = session.get(f"/api/sales/{sale['id']}").json()
        assert [(row["recipe_id"], row["plates"], row["line_total"]) for row in stored["lines"]] == [
            (crepe, 2, "6.00")
        ]

