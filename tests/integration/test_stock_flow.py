"""Integration coverage for the stock lifecycle (T018; tests first — Principle II).

One request-driven run of User Story 1 end to end, at the HTTP boundary only — no
service internals, no direct SQL — so the assertions stay valid for as long as the
contract holds (constitution Principle II):

* a receipt raises the balance to the exact quantity recorded and shows up in the
  ingredient's history as one `RECEIPT` movement attributed to the logged-in cook
  with a timestamp (FR-002, FR-003, acceptance scenario 1);
* the seeded flour's whole balance *is* that seeded 10.000 kg receipt, so
  `quantity == initial + Σ quantity_signed` from the first run (FR-005, INV-1);
* waste of 0.500 kg of butter with reason `"expired"` is its own movement type,
  lowers the balance, and — as in quickstart Scenario D — ends with butter below
  its 1.500 minimum flagged `is_low_stock: true` without the caller filtering or
  computing anything (FR-004);
* the period summary reports that loss as waste, separate from the production
  deduction that took butter off the same shelf the same day (FR-012, edge case
  "Waste vs usage").

RED by design (Principle II): `apply_movement` (T019), the ingredient router (T020–T022),
production logging (T035) and the summary endpoint (T028) do not exist yet, so every
request here currently answers 404 inside the contract envelope. These tests pin the
gap; they turn green when the routes do, not by being weakened.

Two deliberate non-assertions, to avoid pre-fixing decisions other tasks own:
* FR-004 says the quantity "falls below" the minimum, while the task line's
  `0.500 against min 1.5` lands on the boundary (2.000 − 0.500 = 1.500). The flag is
  tested strictly below the threshold — butter 1.200 against 1.500, the state
  quickstart Scenario D describes — so both the `<` and the `<=` reading pass;
* `movement_totals`' unit is not fixed by contracts/http-api.md (quantities cannot
  be summed across kg and L), so the total is accepted as either the quantity or the
  entry-time value, and only the separation of waste from production is pinned.

Isolation (Principle III): every test gets its own database in `tmp_path`.
"""

import re
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.cli import seed_demo
from app.main import create_app

BASE_URL = "http://testserver"  # TestClient's own host: the Origin the guard accepts
ORIGIN = {"Origin": BASE_URL}
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"

QUANTITY_RE = re.compile(r"^-?\d+\.\d{3}$")  # signed 3 dp, as stored in minor units
MONEY_RE = re.compile(r"^\d+\.\d{2}$")  # 2 dp cents
MOVEMENT_KEYS = {"id", "type", "quantity_signed", "unit_cost", "user", "created_at", "source_ref"}
SUMMARY_KEYS = {"production_cost_by_dish", "waste", "movement_totals", "ending_stock_value"}
TOTAL_KEYS = {"received", "produced", "wasted", "corrected"}


@pytest.fixture()
def db_path(tmp_path) -> Path:
    return tmp_path / "kitchen.db"


@pytest.fixture()
def client(db_path, monkeypatch) -> Iterator[TestClient]:
    """An app over a throwaway database, configured for `BASE_URL`."""
    monkeypatch.setenv("CREPOS_DB", str(db_path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", "stock-flow-only-secret")
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture()
def session(db_path, client) -> TestClient:
    """A logged-in client over the quickstart fixture (Flour/Milk/Butter/Sugar, Crêpe Classique)."""
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    login = client.post(
        "/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN
    )
    assert login.status_code == 200, f"seed-demo account login failed: {login.status_code} {login.text}"
    return client


def _error_envelope(response, code: str) -> dict:
    """Every refused request is `{"error": {"code", "message", "details"}}` at its status."""
    status = {"VALIDATION_ERROR": 400, "NOT_FOUND": 404, "UNAUTHORIZED": 401, "INSUFFICIENT_STOCK": 409}[code]
    assert response.status_code == status, f"{response.request.url} -> {response.status_code}: {response.text}"
    body = response.json()
    assert isinstance(body, dict) and set(body) == {"error"}, f"body must be only the error envelope: {body!r}"
    error = body["error"]
    assert error["code"] == code, f"expected {code}, got {error['code']!r}"
    return error


def _items(session: TestClient, low_stock: str = "all") -> list[dict]:
    response = session.get(f"/api/ingredients?low_stock={low_stock}")
    assert response.status_code == 200, response.text
    return response.json()


def _ingredient(session: TestClient, name: str) -> dict:
    matches = [item for item in _items(session) if item["name"] == name]
    assert matches, f"no ingredient named {name!r} in {matches!r}"
    return matches[0]


def _balance(session: TestClient, name: str) -> Decimal:
    quantity = _ingredient(session, name)["quantity"]
    assert isinstance(quantity, str), f"quantity must be a decimal string, got {quantity!r}"
    return Decimal(quantity)


def _movements(session: TestClient, ingredient_id: int) -> list[dict]:
    response = session.get(f"/api/ingredients/{ingredient_id}/movements")
    assert response.status_code == 200, response.text
    return response.json()


def _movement_total(session: TestClient, ingredient_id: int) -> Decimal:
    """Σ quantity_signed over the history (FR-005, conformance #2)."""
    total = Decimal(0)
    for movement in _movements(session, ingredient_id):
        signed = movement["quantity_signed"]
        assert QUANTITY_RE.match(signed), f"quantity_signed must be a 3 dp decimal string: {signed!r}"
        total += Decimal(signed)
    return total


def _creator(movement: dict) -> str:
    """Who the history credits; the contract names the field `user`, not its shape."""
    user = movement["user"]
    if isinstance(user, dict):
        return user.get("login_name") or user.get("display_name") or ""
    return str(user)


def _recorded_at(movement: dict) -> datetime:
    """`created_at` is ISO-8601 with an offset (contracts/http-api.md header) and is the write time."""
    stamp = movement["created_at"]
    assert isinstance(stamp, str), f"created_at must be an ISO-8601 string, got {stamp!r}"
    try:
        parsed = datetime.fromisoformat(stamp)
    except ValueError:
        raise AssertionError(f"created_at {stamp!r} is not ISO-8601") from None
    assert parsed.tzinfo is not None, f"created_at {stamp!r} carries no offset"
    age = abs(datetime.now(UTC) - parsed.astimezone(UTC))
    assert age < timedelta(minutes=5), f"created_at {stamp!r} is not the time the movement was recorded"
    return parsed


def _reason(movement: dict) -> str | None:
    """data-model.md: the waste reason rides in `source_ref`; an explicit `reason` key is accepted too."""
    return movement.get("reason") or movement.get("source_ref")


def _receipt(session: TestClient, ingredient_id: int, quantity: str, unit_cost: str, supplier: str | None = None):
    body = {"quantity": quantity, "unit_cost": unit_cost}
    if supplier:
        body["supplier"] = supplier
    return session.post(f"/api/ingredients/{ingredient_id}/receipts", json=body, headers=ORIGIN)


def _waste(session: TestClient, ingredient_id: int, quantity: str, reason: str | None):
    body = {"quantity": quantity}
    if reason is not None:
        body["reason"] = reason
    return session.post(f"/api/ingredients/{ingredient_id}/waste", json=body, headers=ORIGIN)


def _create(session: TestClient, name: str, unit: str, min_stock: str) -> dict:
    response = session.post(
        "/api/ingredients",
        json={"name": name, "unit_of_measure": unit, "min_stock_quantity": min_stock},
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _recipe_id(session: TestClient, name: str = "Crêpe Classique") -> int:
    response = session.get("/api/recipes")
    assert response.status_code == 200, response.text
    matches = [recipe for recipe in response.json() if recipe["name"] == name]
    assert matches, f"seed-demo recipe {name!r} missing from {matches!r}"
    return matches[0]["id"]


def _scenario_d(session: TestClient) -> dict:
    """Quickstart Scenarios B + D: 30 plates of Crêpe Classique, then 0.500 kg of butter wasted.

    Butter: 2.000 − 0.300 (production) − 0.500 (waste) = 1.200, strictly under the 1.500 minimum.
    """
    butter = _ingredient(session, "Butter")
    production = session.post(
        "/api/production", json={"recipe_id": _recipe_id(session), "plates": 30}, headers=ORIGIN
    )
    assert production.status_code == 201, production.text
    waste = _waste(session, butter["id"], "0.500", "expired")
    assert waste.status_code == 201, waste.text
    return butter


def _summary(session: TestClient) -> dict:
    """A window that brackets the whole run, so an inclusive or exclusive bound gives the same answer."""
    today = date.today()
    response = session.get(
        f"/api/summaries/period?from={(today - timedelta(days=1)).isoformat()}&to={(today + timedelta(days=1)).isoformat()}"
    )
    assert response.status_code == 200, response.text
    return response.json()


# --- receipts: the balance is the movement that created it --------------------


def test_the_seeded_flour_balance_is_exactly_the_receipt_that_opened_it(session: TestClient):
    """Scenario A: `seed-demo` books the opening stock as a RECEIPT, not as a bare balance write (INV-1)."""
    flour = _ingredient(session, "Flour")
    assert flour["quantity"] == "10.000", "the quickstart fixture opens Flour at 10.000 kg"

    history = _movements(session, flour["id"])
    assert len(history) == 1, f"one seeded receipt expected, got {history!r}"
    movement = history[0]
    assert MOVEMENT_KEYS <= set(movement), f"movement missing contract keys: {set(movement)!r}"
    assert movement["type"] == "RECEIPT"
    assert Decimal(movement["quantity_signed"]) == Decimal("10.000")
    assert _creator(movement) == DEMO_LOGIN, f"the receipt must be attributed to the logged-in user, got {_creator(movement)!r}"
    _recorded_at(movement)
    assert _balance(session, "Flour") == _movement_total(session, flour["id"]) == Decimal("10.000")


def test_a_10_000_kg_receipt_on_a_fresh_ingredient_sets_its_balance_to_10_000(session: TestClient):
    """FR-002: a new ingredient starts at 0, so the receipt quantity *is* the balance (conformance #2)."""
    rye = _create(session, "Rye flour", "kg", "3.000")
    assert rye["quantity"] == "0.000", "a new ingredient starts with a zero balance row"

    response = _receipt(session, rye["id"], "10.000", "0.75", supplier="Moulin de Villers")
    assert response.status_code == 201, response.text
    movement = response.json()
    assert movement["type"] == "RECEIPT"
    assert Decimal(movement["quantity_signed"]) == Decimal("10.000")
    assert _creator(movement) == DEMO_LOGIN
    _recorded_at(movement)

    assert _balance(session, "Rye flour") == Decimal("10.000")
    history = _movements(session, rye["id"])
    assert len(history) == 1, f"the receipt must write exactly one movement row, got {history!r}"
    assert _movement_total(session, rye["id"]) == Decimal("10.000")


def test_a_second_receipt_keeps_balance_and_history_in_agreement(session: TestClient):
    """Two receipts on Flour: 10.000 + 10.000 = 20.000, newest movement first in the history."""
    flour = _ingredient(session, "Flour")
    assert _receipt(session, flour["id"], "10.000", "0.64").status_code == 201

    assert _balance(session, "Flour") == Decimal("20.000")
    history = _movements(session, flour["id"])
    assert len(history) == 2, f"both receipts must be in the history, got {history!r}"
    assert _movement_total(session, flour["id"]) == Decimal("20.000")
    # contracts/http-api.md: history is newest-first, so a cook sees the delivery they just made.
    assert Decimal(history[0]["quantity_signed"]) == Decimal("10.000")
    assert history[0]["id"] > history[1]["id"], "movements must be ordered newest-first"
    assert _recorded_at(history[0]) >= _recorded_at(history[1]), "the newest movement must have the newest timestamp"


# --- waste: a loss recorded with a reason, never silently absorbed ------------


def test_waste_lowers_the_balance_and_records_reason_user_and_time(session: TestClient):
    """FR-003: WASTE is its own movement type, negative, with the reason, the cook and the time."""
    butter = _ingredient(session, "Butter")
    response = _waste(session, butter["id"], "0.500", "expired")
    assert response.status_code == 201, response.text

    movement = response.json()
    assert movement["type"] == "WASTE"
    assert Decimal(movement["quantity_signed"]) == Decimal("-0.500"), "waste must be booked as a deduction"
    assert _reason(movement) == "expired", f"the reason must be stored, got {_reason(movement)!r}"
    assert _creator(movement) == DEMO_LOGIN
    _recorded_at(movement)
    # The price snapshot in force at entry time: 0.500 kg of butter is a 2.50 loss (INV-5).
    assert movement["unit_cost"] == "5.00", f"entry-time unit cost expected, got {movement['unit_cost']!r}"
    assert movement["price_unknown"] is False

    assert _balance(session, "Butter") == Decimal("1.500")
    assert _movement_total(session, butter["id"]) == Decimal("1.500"), "the balance must equal the sum of movements"


def test_waste_without_a_reason_is_refused_and_leaves_no_trace(session: TestClient):
    """data-model.md: `WASTE` is "(-, reason required: e.g. expired/spilled)" (FR-003)."""
    butter = _ingredient(session, "Butter")
    before = _movements(session, butter["id"])
    for reason in (None, "", "   "):
        _error_envelope(_waste(session, butter["id"], "0.500", reason), "VALIDATION_ERROR")
    assert _balance(session, "Butter") == Decimal("2.000"), "a refused waste must not move stock"
    assert _movements(session, butter["id"]) == before, "a refused waste must not write a movement row"


def test_waste_larger_than_the_balance_is_blocked(session: TestClient):
    """INV-4: "stock can never display negative quantities" — the deduction is refused, not clamped."""
    butter = _ingredient(session, "Butter")
    before = _movements(session, butter["id"])
    response = _waste(session, butter["id"], "99.000", "spilled the whole tub")
    assert response.status_code in (400, 409), f"a shortage must be refused, got {response.status_code}: {response.text}"
    error = response.json()["error"]
    assert error["code"] in {"INSUFFICIENT_STOCK", "VALIDATION_ERROR"}, f"got {error['code']!r}"
    assert _balance(session, "Butter") == Decimal("2.000")
    assert _movements(session, butter["id"]) == before, "a refused waste must change nothing"


# --- corrections: a signed adjustment, and a blank note is no note ------------


def test_a_blank_correction_reason_is_stored_as_none_like_the_other_movements(session: TestClient):
    """Consistency: receipts, waste and corrections all normalise a blank note to None.

    A whitespace-only `reason` must land as `source_ref: null`, not `""` — the same
    `_note()` rule the receipt's supplier and the waste's reason already follow.
    """
    flour = _ingredient(session, "Flour")
    for reason in ("   ", "", None):
        response = session.post(
            f"/api/ingredients/{flour['id']}/corrections",
            json={"delta": "0.001", "reason": reason},
            headers=ORIGIN,
        )
        assert response.status_code == 201, response.text
        assert response.json()["source_ref"] is None, (
            f"reason {reason!r} must be stored as None, got {response.json()['source_ref']!r}"
        )
    # A real reason still round-trips verbatim.
    response = session.post(
        f"/api/ingredients/{flour['id']}/corrections",
        json={"delta": "0.001", "reason": "counted wrong"},
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text
    assert response.json()["source_ref"] == "counted wrong"


# --- the low-stock flag, at a glance (FR-004) ---------------------------------


def test_spoilage_below_the_minimum_is_flagged_without_any_filtering(session: TestClient):
    """Scenario D: 30 plates then 0.500 kg of expired butter leaves 1.200 against a 1.500 minimum."""
    butter = _scenario_d(session)

    flagged = _ingredient(session, "Butter")
    assert flagged["quantity"] == "1.200"
    assert flagged["min_stock_quantity"] == "1.500"
    assert flagged["is_low_stock"] is True, "1.200 kg against a 1.500 minimum is low stock (FR-004)"

    # The flag comes from the app, not from the caller: asking for everything still flags it,
    # and low_stock=true is the same item without any arithmetic on the client side.
    low_only = {item["name"] for item in _items(session, "true")}
    assert "Butter" in low_only, f"the low-stock filter must include Butter, got {low_only!r}"
    assert "Flour" not in low_only, "Flour at 8.500 kg against a 2.000 minimum is not low"
    assert "Milk" not in low_only, "Milk at 3.400 L against a 1.000 minimum is not low"

    history = _movements(session, butter["id"])
    assert [movement["type"] for movement in history] == ["WASTE", "PRODUCTION_USAGE", "RECEIPT"]
    assert _movement_total(session, butter["id"]) == Decimal("1.200")


# --- summaries: waste is visible as waste, not as cost of the dish (FR-012) ---


def test_the_summary_lists_waste_as_its_own_section(session: TestClient):
    """FR-012 with the Scenario D state: 0.500 kg wasted butter, valued at its entry-time price."""
    butter = _scenario_d(session)
    summary = _summary(session)
    assert set(summary) == SUMMARY_KEYS, f"summary keys {set(summary)!r}, contract wants {SUMMARY_KEYS!r}"

    waste = summary["waste"]
    assert set(waste) == {"quantity_by_item", "total_value"}, f"waste shape: {waste!r}"
    assert MONEY_RE.match(waste["total_value"]), f"total_value must be a 2 dp money string: {waste['total_value']!r}"
    assert Decimal(waste["total_value"]) == Decimal("2.50"), "0.500 kg at 5.00/kg, at the price in force (INV-5)"

    by_item = waste["quantity_by_item"]
    if isinstance(by_item, dict):
        quantities = {key: value for key, value in by_item.items() if key in (butter["name"], butter["id"], str(butter["id"]))}
    else:
        quantities = {line["name"]: line["quantity"] for line in by_item if line.get("name") == butter["name"]}
    assert len(quantities) == 1, f"the butter loss must appear once in the waste section: {by_item!r}"
    assert Decimal(next(iter(quantities.values()))) == Decimal("0.500")
    assert "Flour" not in str(by_item), "nothing else was wasted in this run"


def test_the_waste_is_not_charged_to_the_dish_or_merged_into_production_totals(session: TestClient):
    """Edge case "Waste vs usage": the dish cost is the recipe's, and produced ≠ wasted."""
    _scenario_d(session)
    summary = _summary(session)

    dishes = {entry["dish"]: entry for entry in summary["production_cost_by_dish"]}
    crepe = dishes["Crêpe Classique"]
    assert Decimal(crepe["plates"]) == 30
    assert Decimal(crepe["cost"]) == Decimal("3.06"), (
        "30 plates = 1.5 batches at 2.04/batch; the 0.500 kg of expired butter is food loss, "
        "not a cost of the crepes"
    )

    totals = summary["movement_totals"]
    assert set(totals) == TOTAL_KEYS, f"movement_totals keys: {set(totals)!r}"
    for key in TOTAL_KEYS:
        assert isinstance(totals[key], (str, int)), f"{key} must be a number or decimal string: {totals[key]!r}"
    wasted, produced = Decimal(str(totals["wasted"])), Decimal(str(totals["produced"]))
    # The contract does not fix whether these totals are quantities or entry-time values;
    # either way the two butter deductions must land in different buckets — 0.500 kg / 2.50
    # wasted against 2.550 mixed quantities / 3.06 produced — never one 0.800 / 5.56 line.
    assert wasted in {Decimal("0.500"), Decimal("2.50")}, f"the period's waste is 0.500 kg or 2.50, got {wasted}"
    assert produced in {Decimal("2.550"), Decimal("3.06")}, f"the period's production is 2.550 or 3.06, got {produced}"
    assert Decimal(str(totals["corrected"])) == 0, "no corrections were recorded in this run"
    assert wasted != produced, "waste and production usage must never be the same figure"

    # Ending stock at current prices: flour 8.500×0.60 + milk 3.400×0.90 + butter 1.200×5.00 + sugar 0.850×0.80.
    ending = summary["ending_stock_value"]
    assert Decimal(str(ending)) == Decimal("14.84"), f"14.84 at the prices in force, got {ending!r}"

