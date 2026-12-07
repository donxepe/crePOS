"""Contract coverage for the sales record (feature 005; change 6.2 cutover).

Pinned at the HTTP boundary against `specs/005-sales-recording/contracts/http-api.md`,
as narrowed by the order-intake-lifecycle change:

* `GET /api/sales` answers newest-first, each row the sale's `total` money
  string, its payment method, and the user who recorded it;
* `GET /api/sales/{id}` answers that sale, and an unknown id is 404 `NOT_FOUND`;
* no session is 401 `UNAUTHORIZED` on both;
* a sale is written by order settlement (`POST /api/orders/{id}/settle`), so a
  settlement sale carries the order's charged total and **no lines of its own**
  (D1) — the order's lines and event log are the record of the dishes;
* `POST /api/sales` is gone: the write path moved to the order endpoints, and
  the prefix refuses the method rather than offering a second write path
  (Principle IV — a clean cutover leaves no compatibility shim).

Every assertion is made over HTTP only (Principle III).
"""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.cli import seed_demo
from app.main import create_app

BASE_URL = "http://testserver"  # TestClient's own host: the Origin the guard accepts
ORIGIN = {"Origin": BASE_URL}
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"

MONEY_RE = re.compile(r"^\d+\.\d{2}$")
PAYMENT_METHODS = {"CASH", "CARD", "TRANSFER"}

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
    monkeypatch.setenv("CREPOS_SECRET_KEY", "sales-contract-only-secret")
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture()
def session(db_path, client) -> TestClient:
    """A logged-in client over the quickstart fixture (Crêpe Classique at 3.00/plate)."""
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    login = client.post(
        "/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN
    )
    assert login.status_code == 200, f"seed-demo account login failed: {login.status_code} {login.text}"
    return client


def envelope(response, code: str) -> dict:
    """Every refused request is `{"error": {"code", "message", "details"}}` at its status."""
    body = response.json()
    assert set(body) == {"error"}, body
    assert body["error"]["code"] == code, body
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]
    assert isinstance(body["error"]["details"], list)
    return body


def recipe_id(client: TestClient, name: str) -> int:
    """The seeded dish's id, read from the recipe catalog the API already serves."""
    rows = client.get("/api/recipes").json()
    by_name = {row["name"]: row for row in rows}
    assert name in by_name, f"seeded dish {name!r} missing from the catalog"
    return by_name[name]["id"]


def settled_sale(client: TestClient, *, plates: int = 2, method: str = "CASH") -> dict:
    """One counter order taken all the way to a sale: intake, forward path, settle."""
    order = client.post(
        "/api/orders",
        json={"channel": "counter", "lines": [{"recipe_id": recipe_id(client, "Crêpe Classique"), "plates": plates}]},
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


class TestGetSales:
    def test_list_is_newest_first(self, session):
        first = settled_sale(session, plates=1)
        second = settled_sale(session, plates=2, method="CARD")
        rows = session.get("/api/sales").json()
        assert [row["id"] for row in rows] == [second["id"], first["id"]]
        assert all(MONEY_RE.match(row["total"]) for row in rows)
        assert all(row["payment_method"] in PAYMENT_METHODS for row in rows)

    def test_reads_one_sale_by_id(self, session):
        sale = settled_sale(session, plates=2, method="TRANSFER")
        response = session.get(f"/api/sales/{sale['id']}")
        assert response.status_code == 200
        assert response.json() == sale
        # A settlement records no lines of its own (D1): the order's lines and
        # event log are the record of the dishes.
        assert sale["lines"] == []
        assert sale["total"] == "6.00"  # 2 plates of Crêpe Classique at 3.00

    def test_unknown_sale_is_404(self, session):
        envelope(session.get("/api/sales/4242"), "NOT_FOUND")

    def test_requires_a_session(self, client):
        envelope(client.get("/api/sales"), "UNAUTHORIZED")
        envelope(client.get("/api/sales/1"), "UNAUTHORIZED")


class TestPostSalesIsGone:
    """Change 6.2's cutover guard: the write path moved, it did not widen.

    `POST /api/sales` was the counter write path (feature 005); the order
    endpoints own recording now (order-intake-lifecycle D9). The prefix still
    answers its two reads, so the method is refused rather than the path being
    removed — and nothing is left that would accept a sale body.
    """

    def test_the_method_is_refused(self, session):
        response = session.post(
            "/api/sales",
            json={"lines": [{"recipe_id": recipe_id(session, "Crêpe Classique"), "plates": 1}], "payment_method": "CASH"},
            headers=ORIGIN,
        )
        assert response.status_code == 405, response.text

    def test_nothing_was_recorded(self, session):
        """The refusal left the record untouched (conformance #3)."""
        before = session.get("/api/sales").json()
        session.post("/api/sales", json={"lines": [], "payment_method": "CASH"}, headers=ORIGIN)
        assert session.get("/api/sales").json() == before