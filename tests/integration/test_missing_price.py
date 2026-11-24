"""Regression coverage for FR-014 / spec edge case "Ingredient without a price" (T050).

Every assertion is at the HTTP boundary — no service call, no SQL — so the file keeps
being a contract-level regression test rather than a mirror of the implementation:

* an ingredient created with `POST /api/ingredients` starts at `"0.000"` and has no
  price row, which is the precondition FR-014 protects against;
* `POST /api/recipes` naming that ingredient answers **400** `MISSING_PRICE`, and the
  message names the ingredient by name (spec: "rejected when the recipe is saved, by
  ingredient name"; contracts/http-api.md §Recipes);
* the refused save leaves nothing behind: no recipe row appears in `GET /api/recipes`,
  and `GET /api/ingredients` shows every balance exactly as it was, with the unpriced
  ingredient still at `"0.000"` and no movements (conformance #3, INV-1);
* an edit that adds an unpriced line to an existing dish is refused the same way and
  does **not** append a version — `GET /api/recipes/{id}/versions` still ends at
  version 1, so a rejected save cannot silently rewrite a dish (INV-3);
* recording a price makes the identical body save, which pins the refusal to the
  missing price and not to the ingredient being new, unknown or out of stock.

Boundary decisions pinned here:
* two unpriced lines are refused in one message naming both, so one request tells the
  cook every price that has to be recorded (`save_version` collects them rather than
  stopping at the first);
* `details`' shape is not enumerated by the contract for `MISSING_PRICE`, so the name
  is checked in the message and the whole body flattened to text, not at a fixed key.

The behaviour already exists (T025/T029); this file is the guard against losing it.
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

UNPRICED = "Vanilla pod"  # created by these tests, never seeded: no price row exists
ALSO_UNPRICED = "Cardamom"
RECORDED_PRICE = "2.00"  # the vanilla price the fix-path test records
CREPE_NAME = "Crêpe Classique"  # the seeded dish, 20 plates per batch, 3.00 per plate
CREPE_PLATES = 20
CREPE_SELLING = "3.00"

# The body that fails while vanilla has no price, and succeeds once it does: flour
# 1.000 kg at the seeded 0.60 plus vanilla 0.500 kg at 2.00 = 160 cents per batch,
# plate round_half_up(160 ÷ 20) = 8 cents, margin 300 − 8 = 292.
BATCH_WITH_VANILLA = "1.60"
PLATE_WITH_VANILLA = "0.08"
MARGIN_WITH_VANILLA = "2.92"


@pytest.fixture()
def db_path(tmp_path) -> Path:
    return tmp_path / "kitchen.db"


@pytest.fixture()
def client(db_path, monkeypatch) -> Iterator[TestClient]:
    """An app over a throwaway database; no state is shared between tests."""
    monkeypatch.setenv("CREPOS_DB", str(db_path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", "missing-price-only-secret")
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


def _balances(session: TestClient) -> dict[str, str]:
    response = session.get("/api/ingredients?low_stock=all")
    assert response.status_code == 200, response.text
    return {item["name"]: item["quantity"] for item in response.json()}


def _ingredient(session: TestClient, name: str) -> dict:
    response = session.post(
        "/api/ingredients",
        json={"name": name, "unit_of_measure": "kg"},
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["quantity"] == "0.000", f"a new ingredient must start at 0.000, got {created['quantity']}"
    return created


def _lines(session: TestClient, extra_names: list[str]) -> list[dict[str, object]]:
    """flour 1.000 kg plus one line per named ingredient, 0.500 kg each."""
    lines = [{"ingredient_id": _id(session, "Flour"), "quantity_per_batch": "1.000"}]
    lines.extend(
        {"ingredient_id": _id(session, name), "quantity_per_batch": "0.500"} for name in extra_names
    )
    return lines


def _id(session: TestClient, name: str) -> int:
    response = session.get("/api/ingredients?low_stock=all")
    assert response.status_code == 200, response.text
    matches = [item for item in response.json() if item["name"] == name]
    assert matches, f"no ingredient named {name!r}"
    return matches[0]["id"]


def _missing_price(response) -> dict:
    """The 400 `MISSING_PRICE` envelope, shape-checked against contracts §Error format."""
    assert response.status_code == 400, f"expected 400, got {response.status_code}: {response.text}"
    body = response.json()
    assert set(body) == {"error"}, f"non-2xx body must be exactly {{'error': ...}}, got {body}"
    error = body["error"]
    assert set(error) == {"code", "message", "details"}, f"error envelope keys: {sorted(error)}"
    assert error["code"] == "MISSING_PRICE", f"expected MISSING_PRICE, got {error['code']}"
    return error


def _body_text(error: dict) -> str:
    """The whole envelope as text, so the name check does not depend on `details`' shape."""
    details = error["details"]
    if isinstance(details, list):
        return error["message"] + " " + " ".join(
            detail if isinstance(detail, str) else " ".join(str(value) for value in detail.values())
            for detail in details
        )
    return str(details)


def test_an_unpriced_ingredient_in_a_new_recipe_is_refused_by_name(session: TestClient):
    vanilla = _ingredient(session, UNPRICED)
    assert session.get(f"/api/ingredients/{vanilla['id']}/prices").json() == [], (
        "the test premise: no unit cost has ever been recorded for this ingredient"
    )
    before = _balances(session)

    error = _missing_price(
        session.post(
            "/api/recipes",
            json={
                "name": "Vanilla crêpe",
                "plates_per_batch": CREPE_PLATES,
                "selling_price": CREPE_SELLING,
                "lines": _lines(session, [UNPRICED]),
            },
            headers=ORIGIN,
        )
    )
    assert UNPRICED in error["message"], f"FR-014 requires the refusal to name the ingredient: {error['message']}"

    # Conformance #3: a refused save changes nothing observable.
    assert "Vanilla crêpe" not in [dish["name"] for dish in session.get("/api/recipes").json()], (
        "the rejected recipe left a row behind"
    )
    after = _balances(session)
    assert after == before, f"the rejected save moved stock: {before} -> {after}"
    assert after[UNPRICED] == "0.000", f"the unpriced ingredient's balance must stay 0.000, got {after[UNPRICED]}"
    history = session.get(f"/api/ingredients/{vanilla['id']}/movements")
    assert history.status_code == 200, history.text
    assert history.json() == [], f"INV-1: a balance of 0.000 must have no movements, got {history.json()}"


def test_every_unpriced_line_is_named_in_one_refusal(session: TestClient):
    _ingredient(session, UNPRICED)
    _ingredient(session, ALSO_UNPRICED)

    error = _missing_price(
        session.post(
            "/api/recipes",
            json={
                "name": "Spiced crêpe",
                "plates_per_batch": CREPE_PLATES,
                "selling_price": CREPE_SELLING,
                "lines": _lines(session, [UNPRICED, ALSO_UNPRICED]),
            },
            headers=ORIGIN,
        )
    )
    text = _body_text(error)
    assert UNPRICED in text and ALSO_UNPRICED in text, f"both unpriced lines must be named: {text}"
    assert "Spiced crêpe" not in [dish["name"] for dish in session.get("/api/recipes").json()]


def test_an_edit_adding_an_unpriced_line_appends_no_version(session: TestClient):
    crepe_id = next(dish["id"] for dish in session.get("/api/recipes").json() if dish["name"] == CREPE_NAME)
    versions_before = session.get(f"/api/recipes/{crepe_id}/versions").json()
    assert versions_before[0]["version"] == 1, versions_before
    _ingredient(session, UNPRICED)

    error = _missing_price(
        session.put(
            f"/api/recipes/{crepe_id}",
            json={
                "plates_per_batch": CREPE_PLATES,
                "selling_price": CREPE_SELLING,
                "lines": _lines(session, [UNPRICED]),
            },
            headers=ORIGIN,
        )
    )
    assert UNPRICED in error["message"], f"INV-3/FR-014: {error['message']}"

    versions_after = session.get(f"/api/recipes/{crepe_id}/versions").json()
    assert [version["version"] for version in versions_after] == [1], (
        f"a refused save appended a version: {[v['version'] for v in versions_after]}"
    )
    header = session.get("/api/recipes").json()
    current = next(dish for dish in header if dish["name"] == CREPE_NAME)
    assert current["version"] == 1, f"the current version must not move: {current['version']}"


def test_recording_a_price_makes_the_identical_save_succeed(session: TestClient):
    """The guard is about the missing price: nothing else about the ingredient changes."""
    vanilla = _ingredient(session, UNPRICED)
    body = {
        "name": "Vanilla crêpe",
        "plates_per_batch": CREPE_PLATES,
        "selling_price": CREPE_SELLING,
        "lines": _lines(session, [UNPRICED]),
    }
    assert _missing_price(session.post("/api/recipes", json=body, headers=ORIGIN))["code"] == "MISSING_PRICE"

    receipt = session.post(
        f"/api/ingredients/{vanilla['id']}/receipts",
        json={"quantity": "1.000", "unit_cost": RECORDED_PRICE, "supplier": "Spice merchant"},
        headers=ORIGIN,
    )
    assert receipt.status_code == 201, receipt.text

    created = session.post("/api/recipes", json=body, headers=ORIGIN)
    assert created.status_code == 201, created.text
    dish = created.json()
    assert dish["cost_per_batch"] == BATCH_WITH_VANILLA, dish
    assert dish["cost_per_plate"] == PLATE_WITH_VANILLA, dish
    assert dish["margin"] == MARGIN_WITH_VANILLA, dish
    assert _balances(session)[UNPRICED] == "1.000", "the receipt is what lifted the balance"
