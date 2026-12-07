"""Integration coverage for the sales pages (feature 005; migrated by change 6.2).

The sales pages are the sales record, not a write path. `GET /sales` prints the
recent sales — what was charged, by whom, when, and each sale's kitchen ticket —
and links the API's full list for the older ones; it records nothing, because an
order is built, edited, fired and settled on the order intake screen
(`GET /orders`) and the settlement is what writes the sale
(order-intake-lifecycle D9). `GET /sales/{sale_id}/ticket` prints the kitchen
ticket: the dishes and plate counts, dated, with no money on it.

Both routes are plain reads that go through the shell's session negotiation, so
the anonymous cases are the contract's §1 pair: a browser navigation gets
`303 → /signin?next=…`, an API-shaped request gets the `401` envelope.

The 008 client-side cart this file used to cover is gone with `POST /api/sales`:
the dish grid, the pending-order store, the plate steppers, the line removal and
the clear control all belonged to that write path. What replaces them is asserted
here — the page carries no form and no write hook, and a settled sale is listed
with its total, its payment method and its ticket.

Every order in these fixtures takes the real path: posted to `POST /api/orders`,
walked along the forward path (design D2) to `handed_off`, then settled — the
same sequence the intake screen drives.
"""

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
    monkeypatch.setenv("CREPOS_SECRET_KEY", "sales-ui-only-secret")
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
    return next(row["id"] for row in rows if row["name"] == name)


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


class TestSignInNegotiation:
    def test_sales_page_redirects_anonymous_html_to_signin(self, client):
        response = client.get("/sales", headers=HTML_ACCEPT, follow_redirects=False)
        assert response.status_code == 303, response.text
        assert response.headers["location"] == "/signin?next=%2Fsales"

    def test_sales_page_answers_api_shaped_anonymous_with_the_envelope(self, client):
        response = client.get("/sales")
        assert response.status_code == 401, response.text
        assert response.json()["error"]["code"] == "UNAUTHORIZED"

    def test_ticket_redirects_anonymous_html_to_signin(self, client):
        response = client.get("/sales/1/ticket", headers=HTML_ACCEPT, follow_redirects=False)
        assert response.status_code == 303, response.text
        assert response.headers["location"] == "/signin?next=%2Fsales%2F1%2Fticket"

    def test_ticket_answers_api_shaped_anonymous_with_the_envelope(self, client):
        response = client.get("/sales/1/ticket")
        assert response.status_code == 401, response.text
        assert response.json()["error"]["code"] == "UNAUTHORIZED"


class TestSalesPage:
    def test_marks_sales_as_the_current_nav_page(self, session):
        response = session.get("/sales", headers=HTML_ACCEPT)
        assert response.status_code == 200, response.text
        assert 'href="/sales" aria-current="page"' in response.text

    def test_records_nothing_and_names_the_intake_screen(self, session):
        """The page is the record: no form, no write hook, the intake screen named.

        Change 6.2 removed the tap-to-order cart and `POST /api/sales` with it,
        so nothing on the page can write: an order is built and settled on
        `/orders` (D9), and the settlement is what records the sale.
        """
        response = session.get("/sales", headers=HTML_ACCEPT)
        assert response.status_code == 200, response.text
        page = response.text
        assert 'action="/api/' not in page, "the page posts to no endpoint: it writes nothing"
        assert 'class="sales"' not in page, "the removed write form is gone"
        assert 'href="/orders"' in page, "the page names where an order is built"

    def test_lists_a_settled_sale_with_its_total_method_and_ticket(self, session):
        sale = settled_sale(session)
        response = session.get("/sales", headers=HTML_ACCEPT)
        assert response.status_code == 200, response.text
        page = response.text
        assert f'data-sale-id="{sale["id"]}"' in page
        assert sale["total"] in page  # the charged total, as the API renders it
        assert sale["payment_method"] in page
        assert f'href="/sales/{sale["id"]}/ticket"' in page

    def test_empty_state_names_the_intake_screen(self, client, db_path):
        """A fresh kitchen has no sales: the page says so and names the one action."""
        from app.cli import init_database

        init_database(db_path, login_name=DEMO_LOGIN, display_name="Chef", password=DEMO_PASSWORD)
        login = client.post(
            "/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN
        )
        assert login.status_code == 200, login.text
        response = client.get("/sales", headers=HTML_ACCEPT)
        assert response.status_code == 200, response.text
        assert "No sales recorded yet" in response.text
        assert 'href="/orders"' in response.text


class TestTicketPage:
    def test_prints_the_settled_orders_dishes_and_the_print_hook(self, session):
        """A settlement records no lines of its own (D1): the ticket prints the
        order's recorded dishes, so the kitchen ticket is never blank."""
        sale = settled_sale(session, plates=2)
        response = session.get(f"/sales/{sale['id']}/ticket", headers=HTML_ACCEPT)
        assert response.status_code == 200, response.text
        page = response.text
        assert CREPE_NAME in page
        assert "2 plate" in page.lower()
        assert "data-print" in page  # the shared script's print hook
        assert sale["created_at"][:10] in page  # the ticket is dated

    def test_unknown_sale_is_a_not_found_envelope(self, session):
        response = session.get("/sales/4242/ticket", headers=HTML_ACCEPT)
        assert response.status_code == 404, response.text
        assert response.json()["error"]["code"] == "NOT_FOUND"


def test_the_client_cart_is_gone_from_the_shipped_assets(session):
    """Change 6.2's cutover guard (Principle IV): no client-side cart survives.

    The 008 cart kept its pending order in `sessionStorage` under
    `crepos-cart:/sales` and rendered it with `renderCart()`; the order screen
    holds no state of its own, so neither the store nor its renderer may remain
    anywhere the browser loads.
    """
    script = session.get("/static/app.js").text
    page = session.get("/sales", headers=HTML_ACCEPT).text
    assert "crepos-cart" not in script, "the pending-order store is gone with the cart"
    assert "renderCart" not in script and "persistCart" not in script, "the cart renderer is gone"
    assert "dish-grid" not in page and "cart-clear" not in page, "the tap-to-order markup is gone"