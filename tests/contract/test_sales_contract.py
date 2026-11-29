"""Contract coverage for sales recording (feature 005; tests first — Principle II).

Pinned at the HTTP boundary against `specs/005-sales-recording/contracts/http-api.md`:

* `POST /api/sales` with `{lines: [{recipe_id, plates}], payment_method}` answers
  201 with the sale's `total` money string at the seeded prices (quickstart:
  2 plates of Crêpe Classique at 3.00 = "6.00") and echoes the payment method;
* the amount charged is the snapshot: a recipe save that changes the selling
  price afterwards cannot rewrite a recorded sale (INV-5, INV-3);
* refusals use the shared envelope: unknown dish 404 `NOT_FOUND`, plate count
  not a whole number >= 1 or payment method outside CASH/CARD/TRANSFER 400
  `VALIDATION_ERROR`, no session 401 `UNAUTHORIZED`, wrong Origin 401;
* `GET /api/sales` answers newest-first, `GET /api/sales/{id}` answers the sale,
  and an unknown id is 404;
* a refused sale leaves nothing observable behind: the sale list is identical
  before and after (conformance #3).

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
TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")
PAYMENT_METHODS = {"CASH", "CARD", "TRANSFER"}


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
    """A dish with no saved version, written straight to the database.

    No API path can produce this state (every `POST /api/recipes` writes version 1
    in the same transaction), but the row shape exists and the sale path must
    refuse it — the production page refuses it for the same reason.
    """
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


class TestPostSales:
    def test_records_a_sale_and_charges_the_snapshot_price(self, session):
        crepe = recipe_id(session, "Crêpe Classique")
        response = session.post(
            "/api/sales",
            json={"lines": [{"recipe_id": crepe, "plates": 2}], "payment_method": "CASH"},
            headers=ORIGIN,
        )
        assert response.status_code == 201, response.text
        sale = response.json()
        assert sale["id"] >= 1
        assert sale["payment_method"] == "CASH"
        assert sale["total"] == "6.00"
        assert MONEY_RE.match(sale["total"])
        assert TIMESTAMP_RE.match(sale["created_at"])
        assert sale["user"]["login_name"] == DEMO_LOGIN
        assert len(sale["lines"]) == 1
        line = sale["lines"][0]
        assert line["recipe_id"] == crepe
        assert line["recipe_name"] == "Crêpe Classique"
        assert line["plates"] == 2
        assert line["unit_price"] == "3.00"
        assert line["line_total"] == "6.00"
        assert line["version"] >= 1

    def test_total_is_the_sum_of_line_totals(self, session):
        crepe = recipe_id(session, "Crêpe Classique")
        response = session.post(
            "/api/sales",
            json={
                "lines": [{"recipe_id": crepe, "plates": 3}, {"recipe_id": crepe, "plates": 1}],
                "payment_method": "CARD",
            },
            headers=ORIGIN,
        )
        assert response.status_code == 201, response.text
        sale = response.json()
        # Duplicate dishes merge into one line of 4 plates; the total is 4 x 3.00.
        assert sale["total"] == "12.00"
        assert len(sale["lines"]) == 1
        assert sale["lines"][0]["plates"] == 4

    def test_a_later_price_change_cannot_rewrite_a_recorded_sale(self, session, db_path):
        crepe = recipe_id(session, "Crêpe Classique")
        first = session.post(
            "/api/sales",
            json={"lines": [{"recipe_id": crepe, "plates": 2}], "payment_method": "CASH"},
            headers=ORIGIN,
        ).json()
        # Raise the plate price by saving a new version (the only write path).
        catalog = session.get("/api/recipes").json()
        header = next(row for row in catalog if row["id"] == crepe)
        lines = [
            {"ingredient_id": line["ingredient_id"], "quantity_per_batch": line["quantity_per_batch"]}
            for line in header["lines"]
        ]
        saved = session.put(
            f"/api/recipes/{crepe}",
            json={"plates_per_batch": header["plates_per_batch"], "selling_price": "5.00", "lines": lines},
            headers=ORIGIN,
        )
        assert saved.status_code == 201, saved.text
        # The recorded sale still reports the price it was charged at.
        again = session.get(f"/api/sales/{first['id']}")
        assert again.status_code == 200
        assert again.json()["total"] == "6.00"
        # And a new sale charges the new price.
        second = session.post(
            "/api/sales",
            json={"lines": [{"recipe_id": crepe, "plates": 1}], "payment_method": "CASH"},
            headers=ORIGIN,
        ).json()
        assert second["total"] == "5.00"

    def test_refuses_an_unknown_dish_without_writing(self, session):
        before = session.get("/api/sales").json()
        response = session.post(
            "/api/sales",
            json={"lines": [{"recipe_id": 9999, "plates": 1}], "payment_method": "CASH"},
            headers=ORIGIN,
        )
        envelope(response, "NOT_FOUND")
        assert session.get("/api/sales").json() == before

    def test_refuses_a_dish_with_no_saved_version(self, session, db_path):
        recipe_id = add_versionless_recipe(db_path, "Not costed yet")
        response = session.post(
            "/api/sales",
            json={"lines": [{"recipe_id": recipe_id, "plates": 1}], "payment_method": "CASH"},
            headers=ORIGIN,
        )
        envelope(response, "NOT_FOUND")

    @pytest.mark.parametrize("plates", [0, -2, 1.5, True])
    def test_refuses_a_plate_count_that_is_not_a_whole_number_at_least_one(self, session, plates):
        crepe = recipe_id(session, "Crêpe Classique")
        response = session.post(
            "/api/sales",
            json={"lines": [{"recipe_id": crepe, "plates": plates}], "payment_method": "CASH"},
            headers=ORIGIN,
        )
        envelope(response, "VALIDATION_ERROR")

    @pytest.mark.parametrize("method", ["cash", "paypal", "", None, 7])
    def test_refuses_a_payment_method_outside_the_allowed_set(self, session, method):
        crepe = recipe_id(session, "Crêpe Classique")
        response = session.post(
            "/api/sales",
            json={"lines": [{"recipe_id": crepe, "plates": 1}], "payment_method": method},
            headers=ORIGIN,
        )
        body = envelope(response, "VALIDATION_ERROR")
        assert all(method_name in body["error"]["message"] for method_name in PAYMENT_METHODS)

    def test_refuses_an_empty_order(self, session):
        response = session.post("/api/sales", json={"lines": [], "payment_method": "CASH"}, headers=ORIGIN)
        envelope(response, "VALIDATION_ERROR")

    def test_refuses_a_malformed_line(self, session):
        response = session.post(
            "/api/sales", json={"lines": [{"recipe_id": 1}], "payment_method": "CASH"}, headers=ORIGIN
        )
        envelope(response, "VALIDATION_ERROR")

    def test_requires_a_session(self, client):
        response = client.post(
            "/api/sales", json={"lines": [{"recipe_id": 1, "plates": 1}], "payment_method": "CASH"}, headers=ORIGIN
        )
        envelope(response, "UNAUTHORIZED")

    def test_requires_the_matching_origin(self, session):
        crepe = recipe_id(session, "Crêpe Classique")
        response = session.post(
            "/api/sales",
            json={"lines": [{"recipe_id": crepe, "plates": 1}], "payment_method": "CASH"},
            headers={"Origin": "http://evil.example"},
        )
        envelope(response, "UNAUTHORIZED")


class TestGetSales:
    def test_list_is_newest_first(self, session):
        crepe = recipe_id(session, "Crêpe Classique")
        first = session.post(
            "/api/sales",
            json={"lines": [{"recipe_id": crepe, "plates": 1}], "payment_method": "CASH"},
            headers=ORIGIN,
        ).json()
        second = session.post(
            "/api/sales",
            json={"lines": [{"recipe_id": crepe, "plates": 2}], "payment_method": "CARD"},
            headers=ORIGIN,
        ).json()
        rows = session.get("/api/sales").json()
        assert [row["id"] for row in rows] == [second["id"], first["id"]]
        assert all(MONEY_RE.match(row["total"]) for row in rows)
        assert all(row["payment_method"] in PAYMENT_METHODS for row in rows)

    def test_reads_one_sale_by_id(self, session):
        crepe = recipe_id(session, "Crêpe Classique")
        sale = session.post(
            "/api/sales",
            json={"lines": [{"recipe_id": crepe, "plates": 2}], "payment_method": "TRANSFER"},
            headers=ORIGIN,
        ).json()
        response = session.get(f"/api/sales/{sale['id']}")
        assert response.status_code == 200
        assert response.json() == sale

    def test_unknown_sale_is_404(self, session):
        envelope(session.get("/api/sales/4242"), "NOT_FOUND")

    def test_requires_a_session(self, client):
        envelope(client.get("/api/sales"), "UNAUTHORIZED")
