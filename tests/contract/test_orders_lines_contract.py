"""Contract coverage for the order line endpoints (change 6.1; spec "Open
orders editable until fired", design D7).

The intake screen edits an open order through these three endpoints —
`POST /api/orders/{order_id}/lines`, `PATCH /api/orders/{order_id}/lines/{line_id}`,
`DELETE /api/orders/{order_id}/lines/{line_id}` — so the screen's steppers,
add-line form and remove control each have one write path (INV-1). They are
thin adapters over the 3.2 service operations (`add_order_line`,
`adjust_order_line`, `remove_order_line`): every refusal is the service's own
`DomainError` rendered by the shared envelope handler, and every success
answers the order row — the same renderer `GET /api/orders/{order_id}` uses,
so the screen's reload and the API's read cannot disagree (FR-012, INV-5).
"""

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
MANAGER_LOGIN = "boss"
MANAGER_PASSWORD = "manager-demo-password"


@pytest.fixture()
def db_path(tmp_path) -> Path:
    return tmp_path / "kitchen.db"


@pytest.fixture()
def client(db_path, monkeypatch) -> Iterator[TestClient]:
    """An app over a throwaway database; no state is shared between tests."""
    monkeypatch.setenv("CREPOS_DB", str(db_path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", "orders-lines-contract-only-secret")
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture()
def session(db_path, client) -> TestClient:
    """A logged-in client over the quickstart fixture (Crêpe Classique at 3.00/plate).

    The seeded account carries the model's default role — a clerk (D3) — and
    the line endpoints carry no role gate of their own: the edit window (D7)
    and the comp freeze are the gates, and both roles exercise them alike.
    """
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    login = client.post(
        "/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN
    )
    assert login.status_code == 200, f"seed-demo account login failed: {login.status_code} {login.text}"
    return client


@pytest.fixture()
def manager_session(db_path, client) -> TestClient:
    """A logged-in client with the manager role: the gate for comping, which
    the comped-line refusals below need. Never mixed with `session` in one
    test — the login overwrites the cookie of the same client."""
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    add_manager(db_path, MANAGER_LOGIN, MANAGER_PASSWORD)
    login = client.post(
        "/auth/login", json={"login_name": MANAGER_LOGIN, "password": MANAGER_PASSWORD}, headers=ORIGIN
    )
    assert login.status_code == 200, f"manager account login failed: {login.status_code} {login.text}"
    return client


def add_manager(db_path: Path, login_name: str, password: str) -> None:
    """A staff account with the manager role (D3), written straight to the database."""
    from app.db import build_engine, session_factory
    from app.models import create_schema
    from app.models.user import User, UserRole, hash_password

    engine = build_engine(db_path)
    create_schema(engine)
    try:
        with session_factory(engine)() as session:
            session.add(
                User(
                    login_name=login_name,
                    display_name="Manager",
                    password_hash=hash_password(password),
                    role=UserRole.MANAGER,
                )
            )
            session.commit()
    finally:
        engine.dispose()


def envelope(response, code: str) -> dict:
    """Every refused request is `{"error": {"code", "message", "details"}}` at its status."""
    status = {"VALIDATION_ERROR": 400, "NOT_FOUND": 404, "UNAUTHORIZED": 401}[code]
    assert response.status_code == status, f"expected {status} for {code}, got {response.status_code}: {response.text}"
    body = response.json()
    assert set(body) == {"error"}, f"refusal is not the envelope: {body}"
    assert body["error"]["code"] == code, f"expected {code}: {body}"
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]
    assert isinstance(body["error"]["details"], list)
    return body


def recipe_id(client: TestClient, name: str) -> int:
    """The seeded dish's id, read from the recipe catalog the API already serves."""
    rows = client.get("/api/recipes").json()
    by_name = {row["name"]: row for row in rows}
    assert name in by_name, f"seeded dish {name!r} missing from the catalog"
    return by_name[name]["id"]


def add_versionless_recipe(db_path: Path, name: str) -> int:
    """A dish with no saved version, written straight to the database."""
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


def add_modifier_option(db_path: Path, recipe_name: str, name: str, price_delta_cents: int) -> int:
    """One modifier option in a catalog group the dish references, written straight
    to the database: the group is global and the recipe-level join carries the
    reference — the shape the catalog endpoints create (the recipe save carries
    group references, not inline definitions, 3.1).

    The modifier picker is not on the intake screen (6.1's scope), but the
    add-line endpoint carries `modifiers` for API fidelity with 5.1 — so the
    endpoint's passthrough is tested here against a real option row.
    """
    from sqlalchemy import select

    from app.db import build_engine, session_factory
    from app.models import create_schema
    from app.models.modifier import ModifierGroup, ModifierOption
    from app.models.recipe import Recipe, RecipeModifierGroup

    engine = build_engine(db_path)
    create_schema(engine)
    try:
        with session_factory(engine)() as session:
            recipe = session.scalar(select(Recipe).where(Recipe.name == recipe_name))
            assert recipe is not None and recipe.current_version is not None
            group = ModifierGroup(name="Extras")
            session.add(group)
            session.flush()
            option = ModifierOption(modifier_group_id=group.id, name=name, price_delta_cents=price_delta_cents)
            session.add(option)
            session.add(RecipeModifierGroup(recipe_id=recipe.id, modifier_group_id=group.id))
            session.commit()
            return option.id
    finally:
        engine.dispose()


def intake(client: TestClient, channel: str = "whatsapp", *, plates: int = 1) -> dict:
    """One intake over the seeded dish (Crêpe Classique at 3.00/plate)."""
    crepe = recipe_id(client, "Crêpe Classique")
    response = client.post(
        "/api/orders",
        json={"channel": channel, "lines": [{"recipe_id": crepe, "plates": plates}]},
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text
    return response.json()


def transition(client: TestClient, order_id: int, to_status: str) -> dict:
    """One allowed step along the forward path; asserts the 200 and returns the order row."""
    response = client.post(f"/api/orders/{order_id}/transition", json={"to_status": to_status}, headers=ORIGIN)
    assert response.status_code == 200, response.text
    return response.json()


def walk_to_handed_off(client: TestClient, order: dict) -> dict:
    """Move an order one step at a time to `handed_off`."""
    for target in ("accepted", "fired", "ready", "handed_off"):
        order = transition(client, order["id"], target)
    return order


class TestAddOrderLine:
    def test_adds_a_line_and_the_charged_total_grows(self, session):
        order = intake(session, plates=1)
        crepe = recipe_id(session, "Crêpe Classique")
        response = session.post(
            f"/api/orders/{order['id']}/lines",
            json={"recipe_id": crepe, "plates": 2},
            headers=ORIGIN,
        )
        assert response.status_code == 201, response.text
        row = response.json()
        assert row["id"] == order["id"]
        assert len(row["lines"]) == 2
        assert row["lines"][1]["plates"] == 2
        assert row["lines"][1]["line_total"] == "6.00"
        assert row["charged_total"] == "9.00"

    def test_answers_the_same_order_row_the_read_endpoint_gives(self, session):
        order = intake(session, plates=1)
        crepe = recipe_id(session, "Crêpe Classique")
        added = session.post(
            f"/api/orders/{order['id']}/lines",
            json={"recipe_id": crepe, "plates": 1},
            headers=ORIGIN,
        ).json()
        read = session.get(f"/api/orders/{order['id']}", headers=ORIGIN).json()
        assert added == read, "the line answer and the read must be the same order row"

    def test_records_the_modifier_selections_on_the_line(self, session, db_path):
        order = intake(session, plates=1)
        crepe = recipe_id(session, "Crêpe Classique")
        option_id = add_modifier_option(db_path, "Crêpe Classique", "Extra cheese", 50)
        response = session.post(
            f"/api/orders/{order['id']}/lines",
            json={"recipe_id": crepe, "plates": 1, "modifiers": [option_id]},
            headers=ORIGIN,
        )
        assert response.status_code == 201, response.text
        row = response.json()
        line = row["lines"][1]
        assert line["modifiers"] == [
            {
                "modifier_option_id": option_id,
                "name": "Extra cheese",
                "group": "Extras",
                "price_delta": "0.50",
                "is_substitution": False,
            }
        ]
        assert line["line_total"] == "3.50"
        assert row["charged_total"] == "6.50"

    def test_refuses_an_unknown_order(self, session):
        crepe = recipe_id(session, "Crêpe Classique")
        response = session.post(
            "/api/orders/999/lines", json={"recipe_id": crepe, "plates": 1}, headers=ORIGIN
        )
        envelope(response, "NOT_FOUND")

    def test_refuses_an_order_that_left_the_edit_window(self, session):
        order = intake(session, plates=1)
        transition(session, order["id"], "accepted")
        transition(session, order["id"], "fired")
        crepe = recipe_id(session, "Crêpe Classique")
        response = session.post(
            f"/api/orders/{order['id']}/lines",
            json={"recipe_id": crepe, "plates": 1},
            headers=ORIGIN,
        )
        body = envelope(response, "VALIDATION_ERROR")
        assert "fired" in body["error"]["message"]

    @pytest.mark.parametrize("plates", [0, -1, 1.5, True, "2", None])
    def test_refuses_a_plate_count_that_is_not_a_whole_number_at_least_one(self, session, plates):
        order = intake(session, plates=1)
        crepe = recipe_id(session, "Crêpe Classique")
        response = session.post(
            f"/api/orders/{order['id']}/lines",
            json={"recipe_id": crepe, "plates": plates},
            headers=ORIGIN,
        )
        envelope(response, "VALIDATION_ERROR")

    def test_refuses_an_unknown_recipe(self, session):
        order = intake(session, plates=1)
        response = session.post(
            f"/api/orders/{order['id']}/lines", json={"recipe_id": 999, "plates": 1}, headers=ORIGIN
        )
        body = envelope(response, "NOT_FOUND")
        assert "999" in body["error"]["message"]

    def test_refuses_a_dish_with_no_saved_version(self, session, db_path):
        order = intake(session, plates=1)
        orphan = add_versionless_recipe(db_path, "Mystery special")
        response = session.post(
            f"/api/orders/{order['id']}/lines", json={"recipe_id": orphan, "plates": 1}, headers=ORIGIN
        )
        body = envelope(response, "NOT_FOUND")
        assert "no saved version" in body["error"]["message"]

    def test_refuses_unknown_payload_fields_naming_them(self, session):
        order = intake(session, plates=1)
        crepe = recipe_id(session, "Crêpe Classique")
        response = session.post(
            f"/api/orders/{order['id']}/lines",
            json={"recipe_id": crepe, "plates": 1, "tip": 5},
            headers=ORIGIN,
        )
        body = envelope(response, "VALIDATION_ERROR")
        assert "tip" in body["error"]["message"]

    def test_requires_a_session(self, client):
        response = client.post(
            "/api/orders/1/lines", json={"recipe_id": 1, "plates": 1}, headers=ORIGIN
        )
        envelope(response, "UNAUTHORIZED")


class TestAdjustOrderLine:
    def test_recomputes_the_line_total_from_the_new_plate_count(self, session):
        order = intake(session, plates=2)
        line_id = order["lines"][0]["id"]
        response = session.patch(
            f"/api/orders/{order['id']}/lines/{line_id}", json={"plates": 5}, headers=ORIGIN
        )
        assert response.status_code == 200, response.text
        row = response.json()
        line = row["lines"][0]
        assert line["plates"] == 5
        assert line["line_total"] == "15.00"
        assert row["charged_total"] == "15.00"

    @pytest.mark.parametrize("plates", [0, -3, 2.5, True, "4", None])
    def test_refuses_a_plate_count_that_is_not_a_whole_number_at_least_one(self, session, plates):
        order = intake(session, plates=1)
        line_id = order["lines"][0]["id"]
        response = session.patch(
            f"/api/orders/{order['id']}/lines/{line_id}", json={"plates": plates}, headers=ORIGIN
        )
        envelope(response, "VALIDATION_ERROR")

    def test_refuses_a_line_of_another_order(self, session):
        first = intake(session, plates=1)
        second = intake(session, plates=1)
        response = session.patch(
            f"/api/orders/{first['id']}/lines/{second['lines'][0]['id']}",
            json={"plates": 3},
            headers=ORIGIN,
        )
        body = envelope(response, "NOT_FOUND")
        assert "not a line of order" in body["error"]["message"]

    def test_refuses_an_unknown_line(self, session):
        order = intake(session, plates=1)
        response = session.patch(
            f"/api/orders/{order['id']}/lines/999", json={"plates": 2}, headers=ORIGIN
        )
        envelope(response, "NOT_FOUND")

    def test_refuses_an_order_that_left_the_edit_window(self, session):
        order = intake(session, plates=1)
        transition(session, order["id"], "accepted")
        transition(session, order["id"], "fired")
        line_id = order["lines"][0]["id"]
        response = session.patch(
            f"/api/orders/{order['id']}/lines/{line_id}", json={"plates": 3}, headers=ORIGIN
        )
        envelope(response, "VALIDATION_ERROR")

    def test_refuses_a_comped_line(self, manager_session):
        order = intake(manager_session, plates=2)
        line_id = order["lines"][0]["id"]
        comp = manager_session.post(
            f"/api/orders/{order['id']}/comp",
            json={"reason": "customer loyalty", "order_line_id": line_id},
            headers=ORIGIN,
        )
        assert comp.status_code == 200, comp.text
        response = manager_session.patch(
            f"/api/orders/{order['id']}/lines/{line_id}", json={"plates": 3}, headers=ORIGIN
        )
        body = envelope(response, "VALIDATION_ERROR")
        assert "comped" in body["error"]["message"]

    def test_refuses_unknown_payload_fields_naming_them(self, session):
        order = intake(session, plates=1)
        line_id = order["lines"][0]["id"]
        response = session.patch(
            f"/api/orders/{order['id']}/lines/{line_id}",
            json={"plates": 2, "unit_price": "3.00"},
            headers=ORIGIN,
        )
        body = envelope(response, "VALIDATION_ERROR")
        assert "unit_price" in body["error"]["message"]

    def test_requires_a_session(self, client):
        response = client.patch("/api/orders/1/lines/1", json={"plates": 2}, headers=ORIGIN)
        envelope(response, "UNAUTHORIZED")


class TestRemoveOrderLine:
    def test_removes_the_line_and_the_charged_total_drops(self, session):
        order = intake(session, plates=1)
        crepe = recipe_id(session, "Crêpe Classique")
        added = session.post(
            f"/api/orders/{order['id']}/lines",
            json={"recipe_id": crepe, "plates": 2},
            headers=ORIGIN,
        ).json()
        line_id = added["lines"][1]["id"]
        response = session.delete(f"/api/orders/{order['id']}/lines/{line_id}", headers=ORIGIN)
        assert response.status_code == 200, response.text
        row = response.json()
        assert len(row["lines"]) == 1
        assert row["charged_total"] == "3.00"

    def test_removing_the_last_line_is_allowed(self, session):
        order = intake(session, plates=1)
        line_id = order["lines"][0]["id"]
        response = session.delete(f"/api/orders/{order['id']}/lines/{line_id}", headers=ORIGIN)
        assert response.status_code == 200, response.text
        row = response.json()
        assert row["lines"] == []
        assert row["charged_total"] == "0.00"

    def test_refuses_a_line_of_another_order(self, session):
        first = intake(session, plates=1)
        second = intake(session, plates=1)
        response = session.delete(
            f"/api/orders/{first['id']}/lines/{second['lines'][0]['id']}", headers=ORIGIN
        )
        envelope(response, "NOT_FOUND")

    def test_refuses_an_unknown_line(self, session):
        order = intake(session, plates=1)
        response = session.delete(f"/api/orders/{order['id']}/lines/999", headers=ORIGIN)
        envelope(response, "NOT_FOUND")

    def test_refuses_an_order_that_left_the_edit_window(self, session):
        order = intake(session, plates=1)
        transition(session, order["id"], "accepted")
        transition(session, order["id"], "fired")
        line_id = order["lines"][0]["id"]
        response = session.delete(f"/api/orders/{order['id']}/lines/{line_id}", headers=ORIGIN)
        envelope(response, "VALIDATION_ERROR")

    def test_refuses_a_comped_line(self, manager_session):
        order = intake(manager_session, plates=1)
        line_id = order["lines"][0]["id"]
        comp = manager_session.post(
            f"/api/orders/{order['id']}/comp",
            json={"reason": "customer loyalty", "order_line_id": line_id},
            headers=ORIGIN,
        )
        assert comp.status_code == 200, comp.text
        response = manager_session.delete(f"/api/orders/{order['id']}/lines/{line_id}", headers=ORIGIN)
        body = envelope(response, "VALIDATION_ERROR")
        assert "comped" in body["error"]["message"]

    def test_requires_a_session(self, client):
        response = client.delete("/api/orders/1/lines/1", headers=ORIGIN)
        envelope(response, "UNAUTHORIZED")
