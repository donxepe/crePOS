"""Contract coverage for ingredients and stock (T017; tests first — Principle II).

Pinned at the HTTP boundary against `contracts/http-api.md` §Ingredients & stock,
independent of which story is implemented (Principle III):

* `GET /api/ingredients?low_stock=all` answers exactly
  `{id, name, unit_of_measure, quantity, min_stock_quantity, is_low_stock}` —
  no extra key, no missing one (FR-004);
* conformance #2 / FR-005: the displayed balance reconciles exactly with the
  movement history, `quantity == initial + Σ quantity_signed`, for the seeded
  fixture (whose opening stock is itself a `RECEIPT` row) and for an ingredient
  built up receipt by receipt through every mutation type;
* `PATCH /api/ingredients/{id}` accepts only a subset of
  `{name, min_stock_quantity}`; `unit_of_measure` is "rejected with
  `VALIDATION_ERROR` (immutable by design)" — so is any other field, and a
  rejection must change nothing (data-model.md: "changing it would break
  movement history — no edit path exists in v1");
* `POST /api/ingredients/{id}/receipts` validates "quantity > 0, unit_cost >= 0"
  (FR-002), and a rejected receipt leaves no trace.

RED by design until T019–T021 land: the ingredient router does not exist yet, so
every request here currently answers 404 inside the contract envelope. That is
the gap these tests pin; they turn green when the endpoints exist, not by being
weakened. Quantities are compared as the 3 dp decimal strings the contract
defines, never as floats (research R3).

Boundary note: FR-004 says low-stock is flagged when the quantity "falls below"
the minimum, while T018 expects Butter at exactly its 1.500 minimum to be
flagged. Every assertion here uses quantities strictly above or strictly below
the threshold, so the tests hold under either reading and do not pre-fix the
`<` vs `<=` decision.
"""

import re
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.cli import seed_demo
from app.main import create_app

BASE_URL = "http://testserver"  # matches CREPOS_BASE_URL in the fixture
ORIGIN = {"Origin": BASE_URL}
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"

INGREDIENT_KEYS = {
    "id",
    "name",
    "unit_of_measure",
    "quantity",
    "min_stock_quantity",
    "is_low_stock",
    "display_unit",
    "display_quantity",
    "display_min_stock_quantity",
}
SUPPORTED_UNITS = {"kg", "L", "pieces"}
QUANTITY_RE = re.compile(r"^\d+\.\d{3}$")
MOVEMENT_KEYS = {"id", "type", "quantity_signed", "unit_cost", "user", "created_at", "source_ref"}


@pytest.fixture()
def db_path(tmp_path) -> Path:
    return tmp_path / "kitchen.db"


@pytest.fixture()
def client(db_path, monkeypatch) -> Iterator[TestClient]:
    """An app over a throwaway database; no state is shared between tests."""
    monkeypatch.setenv("CREPOS_DB", str(db_path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", "contract-only-secret")
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture()
def session(db_path, client) -> TestClient:
    """A logged-in client over the quickstart fixture (Flour/Milk/Butter/Sugar)."""
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    login = client.post("/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN)
    assert login.status_code == 200, f"seed-demo account login failed: {login.status_code} {login.text}"
    return client


def assert_error_envelope(response, code: str) -> dict:
    """Every non-2xx body is `{"error": {"code", "message", "details"}}`."""
    status = {"VALIDATION_ERROR": 400, "NOT_FOUND": 404, "UNAUTHORIZED": 401}[code]
    assert response.status_code == status, (
        f"{response.request.method} {response.request.url} returned {response.status_code}, "
        f"contract expects {status} for {code}"
    )
    body = response.json()
    assert isinstance(body, dict) and set(body) == {"error"}, f"body must contain only 'error': {body!r}"
    error = body["error"]
    assert set(error) == {"code", "message", "details"}, f"error envelope keys: {error!r}"
    assert error["code"] == code, f"expected code {code}, got {error['code']!r}"
    assert isinstance(error["message"], str) and error["message"]
    assert isinstance(error["details"], list)
    return error


def _items(session: TestClient, low_stock: str = "all") -> list[dict]:
    response = session.get(f"/api/ingredients?low_stock={low_stock}")
    assert response.status_code == 200, response.text
    return response.json()


def _ingredient(session: TestClient, name: str) -> dict:
    matches = [item for item in _items(session) if item["name"] == name]
    assert matches, f"no ingredient named {name!r} in {matches!r}"
    return matches[0]


def _movements(session: TestClient, ingredient_id: int) -> list[dict]:
    response = session.get(f"/api/ingredients/{ingredient_id}/movements")
    assert response.status_code == 200, response.text
    return response.json()


def _balance(session: TestClient, name: str) -> Decimal:
    """The displayed quantity, as an exact decimal — never a float."""
    quantity = _ingredient(session, name)["quantity"]
    assert isinstance(quantity, str), f"quantity must be a decimal string, got {quantity!r}"
    return Decimal(quantity)


def _movement_total(session: TestClient, ingredient_id: int) -> Decimal:
    """Σ quantity_signed over the movement history (FR-005, conformance #2)."""
    total = Decimal(0)
    for movement in _movements(session, ingredient_id):
        signed = movement["quantity_signed"]
        assert isinstance(signed, str), f"quantity_signed must be a decimal string, got {signed!r}"
        total += Decimal(signed)
    return total


def _create(session: TestClient, name: str, unit: str, min_stock: str) -> dict:
    response = session.post(
        "/api/ingredients",
        json={"name": name, "unit_of_measure": unit, "min_stock_quantity": min_stock},
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text
    return response.json()


# --- the shape of the ingredient list -----------------------------------------


def test_the_ingredient_list_returns_exactly_the_contract_fields(session: TestClient):
    """FR-001: every ingredient's current quantity and its one unit are exposed on demand."""
    items = _items(session, "all")
    assert items, "the quickstart fixture must list ingredients"
    for item in items:
        assert set(item) == INGREDIENT_KEYS, f"{item['name']!r} has keys {set(item)!r}, contract wants {INGREDIENT_KEYS!r}"
        assert isinstance(item["id"], int), f"id must be an integer: {item['id']!r}"
        assert isinstance(item["name"], str) and item["name"]
        assert item["unit_of_measure"] in SUPPORTED_UNITS, f"unknown unit {item['unit_of_measure']!r}"
        assert QUANTITY_RE.match(item["quantity"]), f"quantity must render at 3 dp: {item['quantity']!r}"
        assert QUANTITY_RE.match(item["min_stock_quantity"]), f"min must render at 3 dp: {item['min_stock_quantity']!r}"
        assert isinstance(item["is_low_stock"], bool), f"is_low_stock must be a JSON boolean: {item['is_low_stock']!r}"
        # The display fields render the same stored balance in the ingredient's
        # preferred unit; with no preference set they equal the registered unit.
        assert item["display_unit"] in SUPPORTED_UNITS, f"unknown display unit {item['display_unit']!r}"
        assert item["display_quantity"] == item["quantity"], (
            f"{item['name']}: with no display preference the display quantity must equal the registered one"
        )
        assert item["display_min_stock_quantity"] == item["min_stock_quantity"]


def test_a_balance_equals_zero_plus_the_sum_of_its_movements(session: TestClient):
    """Conformance #2 on the fixture: opening stock is a RECEIPT row, so initial is 0."""
    for item in _items(session, "all"):
        total = _movement_total(session, item["id"])
        assert Decimal(item["quantity"]) == total, (
            f"{item['name']}: balance {item['quantity']} does not reconcile with movements {total}"
        )


def test_every_mutation_type_keeps_the_balance_reconciled(session: TestClient):
    """Receipt, waste and correction all show up in the history that sums to the balance."""
    ingredient = _create(session, "Vanilla pods", "pieces", "4.000")
    assert ingredient["quantity"] == "0.000", "a new ingredient starts at zero (contract: balance row at 0)"
    ingredient_id = ingredient["id"]

    for path, body in (
        ("receipts", {"quantity": "10.000", "unit_cost": "1.20", "supplier": "Spice house"}),
        ("waste", {"quantity": "3.000", "reason": "spilled"}),
        ("corrections", {"delta": "-2.000", "reason": "counted twice at opening"}),
        ("corrections", {"delta": "1.000", "reason": "found a spare tin"}),
    ):
        response = session.post(f"/api/ingredients/{ingredient_id}/{path}", json=body, headers=ORIGIN)
        assert response.status_code == 201, f"{path} rejected: {response.status_code} {response.text}"

    history = _movements(session, ingredient_id)
    assert len(history) == 4, f"four movements expected, got {len(history)}"
    assert {movement["type"] for movement in history} == {"RECEIPT", "WASTE", "CORRECTION"}
    for movement in history:
        assert MOVEMENT_KEYS <= set(movement), f"movement missing contract keys: {set(movement)!r}"
    assert _balance(session, "Vanilla pods") == _movement_total(session, ingredient_id) == Decimal("6.000")


# --- the low-stock flag and filter --------------------------------------------


def test_the_low_stock_flag_agrees_with_the_threshold(session: TestClient):
    """Strictly above the minimum is never low; strictly below it always is."""
    yeast = _create(session, "Yeast", "kg", "2.000")
    salt = _create(session, "Salt", "kg", "0.500")
    for ingredient, quantity in ((yeast, "1.000"), (salt, "3.000")):
        response = session.post(
            f"/api/ingredients/{ingredient['id']}/receipts",
            json={"quantity": quantity, "unit_cost": "1.00"},
            headers=ORIGIN,
        )
        assert response.status_code == 201, response.text
    assert _ingredient(session, "Yeast")["is_low_stock"] is True, "1.000 kg against a 2.000 minimum is low stock"
    assert _ingredient(session, "Salt")["is_low_stock"] is False, "3.000 kg against a 0.500 minimum is not low stock"


def test_the_low_stock_filter_returns_only_matching_ingredients(session: TestClient):
    butter = _ingredient(session, "Butter")
    response = session.post(
        f"/api/ingredients/{butter['id']}/waste",
        json={"quantity": "1.000", "reason": "expired"},
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text

    low = {item["name"] for item in _items(session, "true")}
    not_low = {item["name"] for item in _items(session, "false")}
    everything = {item["name"] for item in _items(session, "all")}
    assert "Butter" in low, "Butter at 1.000 kg against a 1.500 minimum must be flagged"
    assert not (low & not_low), f"an ingredient cannot be in both filters: {low & not_low!r}"
    assert low | not_low == everything, "low_stock=true and low_stock=false must partition the list"
    assert "Flour" in not_low, "Flour at 10.000 kg is not low stock"


# --- PATCH: only name and min_stock_quantity are editable ---------------------


def test_patch_updates_name_and_minimum_without_touching_the_balance(session: TestClient):
    ingredient = _ingredient(session, "Sugar")
    response = session.patch(
        f"/api/ingredients/{ingredient['id']}",
        json={"name": "Caster sugar", "min_stock_quantity": "2.000"},
        headers=ORIGIN,
    )
    assert response.status_code == 200, response.text
    updated = response.json()
    assert set(updated) == INGREDIENT_KEYS, f"PATCH must answer with the ingredient shape: {set(updated)!r}"
    assert updated["name"] == "Caster sugar"
    assert updated["min_stock_quantity"] == "2.000"
    assert updated["unit_of_measure"] == "kg", "unit_of_measure is immutable"
    assert updated["quantity"] == "1.000", "PATCH must not move stock"
    assert _balance(session, "Caster sugar") == Decimal("1.000")


def test_patch_rejects_a_change_to_unit_of_measure(session: TestClient):
    ingredient = _ingredient(session, "Milk")
    error = assert_error_envelope(
        session.patch(f"/api/ingredients/{ingredient['id']}", json={"unit_of_measure": "L"}, headers=ORIGIN),
        "VALIDATION_ERROR",
    )
    assert "unit_of_measure" in error["message"], "the rejection must name the immutable field"
    assert _ingredient(session, "Milk")["unit_of_measure"] == "L", "the rejected PATCH must change nothing"


def test_patch_rejects_fields_that_are_not_stock_edits(session: TestClient):
    """The balance is movable only through a movement, never through PATCH."""
    ingredient = _ingredient(session, "Flour")
    for payload in ({"quantity": "99.000"}, {"id": 7}, {"unit_of_measure": "g", "name": "Flour 2"}):
        response = session.patch(f"/api/ingredients/{ingredient['id']}", json=payload, headers=ORIGIN)
        assert_error_envelope(response, "VALIDATION_ERROR")
    assert _balance(session, "Flour") == Decimal("10.000"), "rejected PATCHes must leave stock untouched"
    assert _ingredient(session, "Flour")["name"] == "Flour"


def test_patch_with_nothing_to_change_is_rejected(session: TestClient):
    ingredient = _ingredient(session, "Butter")
    assert_error_envelope(session.patch(f"/api/ingredients/{ingredient['id']}", json={}, headers=ORIGIN), "VALIDATION_ERROR")
    assert _ingredient(session, "Butter") == ingredient, "an empty PATCH must not alter the ingredient"


def test_patch_on_an_unknown_ingredient_is_not_found(session: TestClient):
    assert_error_envelope(session.patch("/api/ingredients/99999", json={"name": "Ghost"}, headers=ORIGIN), "NOT_FOUND")


# --- receipts: quantity > 0, unit_cost >= 0 -----------------------------------


def test_a_receipt_must_have_a_positive_quantity(session: TestClient):
    flour = _ingredient(session, "Flour")
    for payload in (
        {"quantity": "0", "unit_cost": "0.60"},
        {"quantity": "-1.000", "unit_cost": "0.60"},
        {"unit_cost": "0.60"},
        {"quantity": "abc", "unit_cost": "0.60"},
    ):
        response = session.post(f"/api/ingredients/{flour['id']}/receipts", json=payload, headers=ORIGIN)
        assert_error_envelope(response, "VALIDATION_ERROR")
    assert _balance(session, "Flour") == Decimal("10.000"), "a rejected receipt must not change the balance"
    assert len(_movements(session, flour["id"])) == 1, "a rejected receipt must not write a movement row"


def test_a_receipt_must_have_a_non_negative_unit_cost(session: TestClient):
    flour = _ingredient(session, "Flour")
    assert_error_envelope(
        session.post(f"/api/ingredients/{flour['id']}/receipts", json={"quantity": "1.000", "unit_cost": "-0.60"}, headers=ORIGIN),
        "VALIDATION_ERROR",
    )
    assert _balance(session, "Flour") == Decimal("10.000")
    # unit_cost == 0 is allowed by the contract ("unit_cost >= 0")
    response = session.post(
        f"/api/ingredients/{flour['id']}/receipts",
        json={"quantity": "1.000", "unit_cost": "0.00"},
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text
    movement = response.json()
    assert movement["type"] == "RECEIPT"
    assert movement["quantity_signed"] == "1.000"
    assert movement["unit_cost"] == "0.00"
    assert _balance(session, "Flour") == Decimal("11.000")


def test_a_receipt_without_the_origin_header_is_unauthorized(session: TestClient):
    flour = _ingredient(session, "Flour")
    assert_error_envelope(
        session.post(
            f"/api/ingredients/{flour['id']}/receipts",
            json={"quantity": "1.000", "unit_cost": "0.60"},
            headers={"Origin": "http://not-the-kitchen.example"},
        ),
        "UNAUTHORIZED",
    )
    assert _balance(session, "Flour") == Decimal("10.000"), "a rejected receipt must change nothing"
