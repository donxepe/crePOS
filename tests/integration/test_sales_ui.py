"""Integration coverage for the sales pages (feature 005; tests first — Principle II).

The two pages a cook uses — `GET /sales` (record an order) and
`GET /sales/{id}/ticket` (print the kitchen ticket) — are pinned at the HTTP
boundary against `contracts/pages.md` conventions this app already follows:

* an HTML navigation without a session gets `303 → /signin?next=<path>` with the
  path percent-encoded, exactly like every other auth-gated page;
* an API-shaped request (no `Accept: text/html`) to the same paths keeps the
  `401 UNAUTHORIZED` envelope, so the negotiation switch is shared, not forked;
* the sales page offers every costed dish as a tap target carrying its id and
  its server-rendered price, states a dish with no saved version instead of
  offering it, and shows the empty state pointing at the recipe page when there
  are no dishes;
* the ticket page prints the sale's dishes, plate counts, ticket number and
  timestamp, and refuses an unknown sale with the `NOT_FOUND` envelope;
* the nav marks Sales as the current page and the ticket page carries the
  print hook the shared script acts on.
"""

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


def add_versionless_recipe(db_path: Path, name: str) -> int:
    """A dish with no saved version, written straight to the database: no API path
    creates this state, but the row shape exists and the page must state it."""
    from app.db import build_engine, session_factory
    from app.models import create_schema
    from app.models.recipe import Recipe

    engine = build_engine(db_path)
    create_schema(engine)
    try:
        with session_factory(engine)() as session:
            recipe = Recipe(name=name)
            session.add(recipe)
            session.commit()
            return recipe.id
    finally:
        engine.dispose()


class TestSignInNegotiation:
    def test_sales_page_redirects_anonymous_html_to_signin(self, client):
        response = client.get("/sales", headers={"Accept": "text/html"}, follow_redirects=False)
        assert response.status_code == 303, response.text
        assert response.headers["location"] == "/signin?next=%2Fsales"

    def test_sales_page_answers_api_shaped_anonymous_with_the_envelope(self, client):
        response = client.get("/sales")
        assert response.status_code == 401, response.text
        assert response.json()["error"]["code"] == "UNAUTHORIZED"

    def test_ticket_redirects_anonymous_html_to_signin(self, client):
        response = client.get("/sales/1/ticket", headers={"Accept": "text/html"}, follow_redirects=False)
        assert response.status_code == 303, response.text
        assert response.headers["location"] == "/signin?next=%2Fsales%2F1%2Fticket"

    def test_ticket_answers_api_shaped_anonymous_with_the_envelope(self, client):
        response = client.get("/sales/1/ticket")
        assert response.status_code == 401, response.text
        assert response.json()["error"]["code"] == "UNAUTHORIZED"


class TestSalesPage:
    def test_marks_sales_as_the_current_nav_page(self, session):
        response = session.get("/sales", headers={"Accept": "text/html"})
        assert response.status_code == 200, response.text
        assert 'href="/sales" aria-current="page"' in response.text

    def test_offers_each_costed_dish_as_a_tap_with_its_price(self, session):
        crepe = recipe_id(session, CREPE_NAME)
        response = session.get("/sales", headers={"Accept": "text/html"})
        assert response.status_code == 200, response.text
        page = response.text
        assert f'data-recipe-id="{crepe}"' in page
        assert 'data-price="3.00"' in page  # the seeded selling price, server-rendered

    def test_states_a_dish_with_no_saved_version_instead_of_offering_it(self, session, db_path):
        unknown_id = add_versionless_recipe(db_path, "Not costed yet")
        response = session.get("/sales", headers={"Accept": "text/html"})
        assert response.status_code == 200, response.text
        page = response.text
        assert "Not costed yet" in page
        assert f'data-recipe-id="{unknown_id}"' not in page  # not offered as a tap
        assert "no saved version" in page

    def test_empty_state_points_at_the_recipe_page(self, client, db_path):
        """A fresh kitchen has no dishes: the page says so and links to recipes."""
        from app.cli import init_database

        init_database(db_path, login_name=DEMO_LOGIN, display_name="Chef", password=DEMO_PASSWORD)
        login = client.post(
            "/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN
        )
        assert login.status_code == 200, login.text
        response = client.get("/sales", headers={"Accept": "text/html"})
        assert response.status_code == 200, response.text
        assert 'href="/recipes"' in response.text
        assert "No dishes yet" in response.text


class TestTicketPage:
    def test_prints_the_ordered_dishes_and_the_print_hook(self, session):
        crepe = recipe_id(session, CREPE_NAME)
        sale = session.post(
            "/api/sales",
            json={"lines": [{"recipe_id": crepe, "plates": 2}], "payment_method": "CASH"},
            headers=ORIGIN,
        ).json()
        response = session.get(f"/sales/{sale['id']}/ticket", headers={"Accept": "text/html"})
        assert response.status_code == 200, response.text
        page = response.text
        assert CREPE_NAME in page
        assert "2 plate" in page.lower()
        assert "data-print" in page  # the shared script's print hook
        assert sale["created_at"][:10] in page  # the ticket is dated

    def test_unknown_sale_is_a_not_found_envelope(self, session):
        response = session.get("/sales/4242/ticket", headers={"Accept": "text/html"})
        assert response.status_code == 404, response.text
        assert response.json()["error"]["code"] == "NOT_FOUND"
