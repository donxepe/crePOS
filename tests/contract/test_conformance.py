"""Contract conformance harness (T006; contracts/http-api.md, Principle III).

Pins the externally observable shape every endpoint must keep, independent of
which story is being implemented:

* every non-2xx body is exactly `{"error": {"code", "message", "details"}}`;
* the five contract codes map to their statuses: `VALIDATION_ERROR` 400,
  `MISSING_PRICE` 400, `UNAUTHORIZED` 401, `NOT_FOUND` 404,
  `INSUFFICIENT_STOCK` 409;
* quantities render as 3 dp decimal strings, money as 2 dp decimal strings,
  times as ISO-8601 with an offset — the stored minor-unit integer is the
  authority, the string is presentation only;
* a state-changing request whose `Origin` does not match the configured base
  URL is `UNAUTHORIZED` (research R7).

RED until the app factory (T013), auth (T012) and the resource routers (T020+)
exist — that is the point of a test-first harness: it fixes the shape the
per-story contract tests (T017, T026, T032, T039) then assert against.

Fixture contract those tasks must satisfy:
* config from `CREPOS_DB`, `CREPOS_BASE_URL`, `CREPOS_CURRENCY`, `CREPOS_SECRET_KEY`
  (the session cookie is signed, so startup refuses to run without a key);
* app startup validates that config and creates the schema (fail fast,
  constitution Quality Standards);
* `app.cli.seed_demo(db_path, login_name=..., password=...)` loads the
  quickstart fixture (Flour 10.000 kg, Milk 4.000 L, Butter 2.000 kg,
  Sugar 1.000 kg and the Crêpe Classique recipe, 20 plates/batch, 3.00/plate)
  and creates the staff account used here.
"""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

BASE_URL = "http://testserver"  # matches CREPOS_BASE_URL in the fixture
ORIGIN = {"Origin": BASE_URL}
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"

CONTRACT_STATUS = {
    "VALIDATION_ERROR": 400,
    "MISSING_PRICE": 400,
    "UNAUTHORIZED": 401,
    "NOT_FOUND": 404,
    "INSUFFICIENT_STOCK": 409,
}

QUANTITY_RE = re.compile(r"^\d+\.\d{3}$")
MONEY_RE = re.compile(r"^-?\d+\.\d{2}$")
TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")
SHORTFALL_KEYS = {"ingredient_id", "name", "available", "required"}


def assert_error_envelope(response, code: str) -> dict:
    """Every non-2xx body is `{"error": {"code", "message", "details"}}`."""
    assert response.status_code == CONTRACT_STATUS[code], (
        f"{response.request.method} {response.request.url} returned {response.status_code}, "
        f"contract expects {CONTRACT_STATUS[code]} for {code}"
    )
    body = response.json()
    assert isinstance(body, dict) and set(body) == {"error"}, f"body must contain only 'error': {body!r}"
    error = body["error"]
    assert set(error) == {"code", "message", "details"}, f"error envelope keys: {error!r}"
    assert error["code"] == code, f"expected code {code}, got {error['code']!r}"
    assert isinstance(error["message"], str) and error["message"], "message must be a non-empty string"
    assert isinstance(error["details"], list), f"details must be a list, got {error['details']!r}"
    return error


@pytest.fixture()
def db_path(tmp_path) -> Path:
    return tmp_path / "kitchen.db"


@pytest.fixture()
def client(db_path, monkeypatch) -> Iterator[TestClient]:
    """An app over a throwaway database; no state is shared between tests."""
    monkeypatch.setenv("CREPOS_DB", str(db_path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", "conformance-only-secret")
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture()
def session(db_path, client) -> TestClient:
    """A logged-in client over the quickstart fixture.

    `app.cli.seed_demo` is imported here, not at module level: it lands in T014,
    and a module-level import would break collection for the whole suite before
    it exists (Principle III — every test must be runnable in the full suite).
    """
    from app.cli import seed_demo

    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    login = client.post("/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN)
    assert login.status_code == 200, f"seed-demo account login failed: {login.status_code} {login.text}"
    return client


def _ingredient(session: TestClient, name: str) -> dict:
    items = session.get("/api/ingredients?low_stock=all").json()
    matches = [item for item in items if item["name"] == name]
    assert matches, f"the quickstart fixture must contain {name!r}"
    return matches[0]


def _recipe(session: TestClient, name: str) -> dict:
    recipes = session.get("/api/recipes").json()
    matches = [recipe for recipe in recipes if recipe["name"] == name]
    assert matches, f"the quickstart fixture must contain the recipe {name!r}"
    return matches[0]


# --- the error envelope, for every contract code ------------------------------


def test_unauthenticated_request_is_unauthorized(client: TestClient):
    assert_error_envelope(client.get("/api/ingredients"), "UNAUTHORIZED")


def test_unknown_ingredient_is_not_found(session: TestClient):
    assert_error_envelope(session.get("/api/ingredients/99999/movements"), "NOT_FOUND")


def test_a_receipt_with_zero_quantity_is_a_validation_error(session: TestClient):
    flour = _ingredient(session, "Flour")
    response = session.post(
        f"/api/ingredients/{flour['id']}/receipts",
        json={"quantity": "0", "unit_cost": "0.60"},
        headers=ORIGIN,
    )
    assert_error_envelope(response, "VALIDATION_ERROR")


def test_a_waste_without_a_reason_is_a_validation_error(session: TestClient):
    butter = _ingredient(session, "Butter")
    response = session.post(f"/api/ingredients/{butter['id']}/waste", json={"quantity": "0.5"}, headers=ORIGIN)
    assert_error_envelope(response, "VALIDATION_ERROR")


def test_malformed_input_is_mapped_to_validation_error_not_422(session: TestClient):
    # FastAPI answers 422 by default; the contract admits only the envelope.
    response = session.post("/api/ingredients", json={"name": 12.5, "unit_of_measure": "kg"}, headers=ORIGIN)
    assert_error_envelope(response, "VALIDATION_ERROR")


def test_a_recipe_line_with_no_recorded_price_is_missing_price(session: TestClient):
    vanilla = session.post(
        "/api/ingredients",
        json={"name": "Vanilla pod", "unit_of_measure": "pieces"},
        headers=ORIGIN,
    )
    assert vanilla.status_code == 201, vanilla.text
    response = session.post(
        "/api/recipes",
        json={
            "name": "Unpriced dish",
            "plates_per_batch": 4,
            "selling_price": "2.00",
            "lines": [{"ingredient_id": vanilla.json()["id"], "quantity_per_batch": "1"}],
        },
        headers=ORIGIN,
    )
    error = assert_error_envelope(response, "MISSING_PRICE")
    assert "Vanilla pod" in error["message"], "MISSING_PRICE must name the ingredient (FR-014)"


def test_insufficient_stock_is_409_with_one_shortfall_row_per_ingredient(session: TestClient):
    # 200 plates of a 20-plate batch is exactly the seeded stock (10.000 kg flour,
    # 4.000 L milk, 2.000 kg butter, 1.000 kg sugar), so the run must exceed it:
    # 201 plates needs 10.050 kg of flour against the 10.000 in stock.
    recipe = _recipe(session, "Crêpe Classique")
    response = session.post("/api/production", json={"recipe_id": recipe["id"], "plates": 201}, headers=ORIGIN)
    error = assert_error_envelope(response, "INSUFFICIENT_STOCK")
    assert len(error["details"]) >= 1, "a shortfall must name every ingredient that is short"
    for row in error["details"]:
        assert set(row) == SHORTFALL_KEYS, f"shortfall rows are {{ingredient_id, name, available, required}}: {row!r}"
        assert QUANTITY_RE.match(row["available"]), f"available must render at 3 dp: {row['available']!r}"
        assert QUANTITY_RE.match(row["required"]), f"required must render at 3 dp: {row['required']!r}"


def test_a_foreign_origin_on_a_state_changing_request_is_unauthorized(session: TestClient):
    butter = _ingredient(session, "Butter")
    response = session.post(
        f"/api/ingredients/{butter['id']}/waste",
        json={"quantity": "0.5", "reason": "spilled"},
        headers={"Origin": "http://not-the-kitchen.example"},
    )
    assert_error_envelope(response, "UNAUTHORIZED")
    # the rejected request must not have touched stock (conformance #3)
    assert _ingredient(session, "Butter")["quantity"] == "2.000"


def test_a_rejected_production_entry_changes_nothing(session: TestClient):
    before = session.get("/api/ingredients?low_stock=all").json()
    recipe = _recipe(session, "Crêpe Classique")
    response = session.post("/api/production", json={"recipe_id": recipe["id"], "plates": 201}, headers=ORIGIN)
    assert_error_envelope(response, "INSUFFICIENT_STOCK")
    assert session.get("/api/ingredients?low_stock=all").json() == before, "a rejected POST must leave zero state change"


# --- rendering precision --------------------------------------------------------


def test_quantities_render_as_three_decimal_place_strings(session: TestClient):
    for item in session.get("/api/ingredients?low_stock=all").json():
        assert isinstance(item["quantity"], str), f"quantity must be a string, not a JSON number: {item['quantity']!r}"
        assert QUANTITY_RE.match(item["quantity"]), f"{item['name']}: {item['quantity']!r} is not 3 dp"
        assert QUANTITY_RE.match(item["min_stock_quantity"]), f"{item['name']}: min {item['min_stock_quantity']!r}"


def test_movement_history_renders_money_and_timestamps(session: TestClient):
    flour = _ingredient(session, "Flour")
    receipt = session.post(
        f"/api/ingredients/{flour['id']}/receipts",
        json={"quantity": "2.500", "unit_cost": "0.65", "supplier": "Moulin"},
        headers=ORIGIN,
    )
    assert receipt.status_code == 201, receipt.text
    history = session.get(f"/api/ingredients/{flour['id']}/movements").json()
    assert len(history) == 2, "seed receipt + the new receipt"
    for movement in history:
        assert MONEY_RE.match(movement["unit_cost"]), f"unit_cost must be 2 dp cents: {movement['unit_cost']!r}"
        assert TIMESTAMP_RE.match(movement["created_at"]), f"created_at must be ISO-8601 with offset: {movement['created_at']!r}"
