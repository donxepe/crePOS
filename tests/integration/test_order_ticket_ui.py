"""Integration coverage for the kitchen ticket page (change 5.3;
order-modifiers spec: "Kitchen tickets show modifiers" — "when an order
with a modified line is fired to the kitchen, the ticket shows the dish
name and its selected modifiers").

`GET /orders/{order_id}/ticket` is the ticket the kitchen works from: a
plain read of the order's recorded selections, rendered with no money on
it. Everything here is asserted at the HTTP boundary over a throwaway
database:

* a fired modified order's ticket shows the dish name, its plate count, and
  the selected modifier options — and no price or delta (a ticket is a work
  order, not a bill); an unmodified line on the same order prints its dish
  alone;
* an anonymous HTML navigation is sent to sign in and an API-shaped one
  keeps the `401` envelope — the page contract's negotiation;
* an unknown order is the `NOT_FOUND` envelope.

The dish is created over the API and its modifier option rows are written
straight to the database (the recipe save carries group references now, 3.1);
the option ids the intake selects are read from those rows — the read shapes
do not render modifiers yet, the precedent the recipe contract tests set — and
every assertion stays on the wire.
"""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.cli import seed_demo
from app.db import build_engine, session_factory
from app.main import create_app
from app.models.modifier import ModifierGroup, ModifierOption
from app.models.recipe import Recipe, RecipeModifierGroup, RecipeVersion

BASE_URL = "http://testserver"
ORIGIN = {"Origin": BASE_URL}
DISH = "Kitchen Ticket Crêpe"


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "kitchen.db"
    monkeypatch.setenv("CREPOS_DB", str(path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", "ticket-test-secret-key")
    return path


@pytest.fixture()
def client(db_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app()) as client:
        yield client


@pytest.fixture()
def session(client: TestClient, db_path: Path) -> TestClient:
    """A logged-in client: seed, sign in, and hand back the session."""
    seed_demo(db_path, login_name="chef", password="kitchen-demo-password")
    response = client.post(
        "/auth/login", json={"login_name": "chef", "password": "kitchen-demo-password"}, headers=ORIGIN
    )
    assert response.status_code == 200, response.text
    return client


def _seeded_ingredient_id(client: TestClient) -> int:
    """An ingredient the catalog already serves, for the ticket dish's line."""
    rows = client.get("/api/recipes").json()
    crepe = next((row for row in rows if row["name"] == "Crêpe Classique"), None)
    assert crepe is not None, "the seeded catalog lost its dish"
    return crepe["lines"][0]["ingredient_id"]


def _dish_with_modifiers(client: TestClient, db_path: Path) -> tuple[int, dict[str, int]]:
    """Create the ticket dish over the API with two modifier options, and return
    its recipe id with the option ids by name — the options are catalog rows the
    dish references through the join (the recipe save carries group references,
    not inline definitions, 3.1); the read shapes do not render modifiers yet,
    the precedent the recipe contract tests set."""
    response = client.post(
        "/api/recipes",
        json={
            "name": DISH,
            "plates_per_batch": 10,
            "selling_price": "4.50",
            "lines": [{"ingredient_id": _seeded_ingredient_id(client), "quantity_per_batch": "0.200"}],
        },
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text
    with session_factory(build_engine(db_path))() as db:
        recipe = db.scalar(select(Recipe).where(Recipe.name == DISH))
        assert recipe is not None, "the save did not create the dish"
        version = db.scalar(select(RecipeVersion).where(RecipeVersion.recipe_id == recipe.id))
        assert version is not None, "the save did not create the version"
        group = ModifierGroup(name="Toppings")
        db.add(group)
        db.flush()
        for option_name, delta_cents in (("Extra cheese", 50), ("No onions", 0)):
            db.add(ModifierOption(modifier_group_id=group.id, name=option_name, price_delta_cents=delta_cents))
        db.add(RecipeModifierGroup(recipe_id=recipe.id, modifier_group_id=group.id))
        db.commit()
        rows = db.execute(
            select(ModifierOption.name, ModifierOption.id).where(ModifierOption.modifier_group_id == group.id)
        ).all()
        return recipe.id, {name: option_id for name, option_id in rows}


def _fire_modified_order(client: TestClient, dish_id: int, option_ids: dict[str, int]) -> dict:
    """Intake one modified line and one plain line of the dish, then move the
    order received → accepted → fired — the spec's scenario."""
    response = client.post(
        "/api/orders",
        json={
            "channel": "whatsapp",
            "lines": [
                {
                    "recipe_id": dish_id,
                    "plates": 2,
                    "modifiers": [option_ids["Extra cheese"], option_ids["No onions"]],
                },
                {"recipe_id": dish_id, "plates": 1},
            ],
        },
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text
    order = response.json()
    for to_status in ("accepted", "fired"):
        transition = client.post(
            f"/api/orders/{order['id']}/transition", json={"to_status": to_status}, headers=ORIGIN
        )
        assert transition.status_code == 200, transition.text
    return order


def test_a_fired_modified_order_tickets_the_dish_and_its_modifiers(session, client, db_path):
    dish_id, option_ids = _dish_with_modifiers(client, db_path)
    order = _fire_modified_order(client, dish_id, option_ids)

    response = session.get(f"/orders/{order['id']}/ticket", headers={"Accept": "text/html"})
    assert response.status_code == 200, response.text
    page = response.text
    assert DISH in page
    assert "2 plate" in page.lower(), "the modified line prints its plate count"
    assert "Extra cheese" in page, "the line's selections print"
    assert "No onions" in page
    assert f"Ticket #{order['id']}" in page
    assert order["created_at"][:10] in page, "the ticket is dated"
    assert not re.search(r"\d+\.\d{2}(?!\d)", page), "a ticket is a work order, not a bill"


def test_an_unmodified_line_on_the_same_order_tickets_its_dish_alone(session, client, db_path):
    dish_id, option_ids = _dish_with_modifiers(client, db_path)
    order = _fire_modified_order(client, dish_id, option_ids)

    page = session.get(f"/orders/{order['id']}/ticket", headers={"Accept": "text/html"}).text
    assert page.count(DISH) == 2, "both lines print the dish"
    assert page.count("Extra cheese") == 1, "only the modified line carries the selection"
    assert page.count("No onions") == 1


def test_anonymous_html_ticket_redirects_to_signin(client):
    response = client.get("/orders/1/ticket", headers={"Accept": "text/html"}, follow_redirects=False)
    assert response.status_code == 303, response.text
    assert response.headers["location"] == "/signin?next=%2Forders%2F1%2Fticket"


def test_api_shaped_anonymous_ticket_keeps_the_envelope(client):
    response = client.get("/orders/1/ticket")
    assert response.status_code == 401, response.text
    assert response.json()["error"]["code"] == "UNAUTHORIZED"


def test_unknown_order_ticket_is_a_not_found_envelope(session):
    response = session.get("/orders/4242/ticket", headers={"Accept": "text/html"})
    assert response.status_code == 404, response.text
    assert response.json()["error"]["code"] == "NOT_FOUND"