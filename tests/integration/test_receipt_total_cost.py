"""The receipt's `total_cost`: a cook books what they paid for the delivery.

The kitchen still stores a *unit* cost — it is what becomes the ingredient's
`IngredientPrice` and drives recipe costing (FR-014, INV-2) — but the cook thinks in
the whole delivery's price, so `POST /api/ingredients/{id}/receipts` now accepts
`total_cost` and derives `unit_cost = total_cost ÷ quantity` (rounded half-up to a
whole cent, INV-6). `unit_cost` remains accepted for API clients that already price
per unit; exactly one of the two is required.

Every assertion is at the HTTP boundary, so this is a contract-level guard rather
than a mirror of the route's arithmetic.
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


@pytest.fixture()
def db_path(tmp_path) -> Path:
    return tmp_path / "kitchen.db"


@pytest.fixture()
def client(db_path, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setenv("CREPOS_DB", str(db_path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", "receipt-total-cost-secret")
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture()
def session(db_path, client) -> TestClient:
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    login = client.post(
        "/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN
    )
    assert login.status_code == 200, f"seed-demo account login failed: {login.status_code} {login.text}"
    return client


def _ingredient(session: TestClient, name: str, unit: str = "kg") -> dict:
    response = session.post(
        "/api/ingredients",
        json={"name": name, "unit_of_measure": unit},
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _receipt(session: TestClient, ingredient_id: int, body: dict):
    return session.post(
        f"/api/ingredients/{ingredient_id}/receipts", json=body, headers=ORIGIN
    )


# --- the derivation -----------------------------------------------------------


def test_total_cost_divides_to_the_unit_cost(session: TestClient):
    """6.00 paid for 10.000 kg is 0.60/kg — the figure the kitchen stores."""
    flour = _ingredient(session, "Wheat")
    movement = _receipt(session, flour["id"], {"quantity": "10.000", "total_cost": "6.00"})

    assert movement.status_code == 201, movement.text
    assert movement.json()["unit_cost"] == "0.60"
    assert movement.json()["quantity_signed"] == "10.000"


def test_total_cost_rounds_half_up_to_a_whole_cent(session: TestClient):
    """A cost that does not divide evenly is rounded half-up, never truncated (INV-6).

    1.00 for 2.000 kg is exactly 0.005/kg, which rounds up to 0.01 — the cent the
    kitchen can actually record.
    """
    flour = _ingredient(session, "Wheat")
    movement = _receipt(session, flour["id"], {"quantity": "2.000", "total_cost": "0.01"})

    assert movement.status_code == 201, movement.text
    assert movement.json()["unit_cost"] == "0.01"


def test_total_cost_over_a_non_dividing_quantity(session: TestClient):
    """10.00 for 3.000 kg is 3.333…/kg, stored as 3.33 (half-up to a whole cent)."""
    flour = _ingredient(session, "Wheat")
    movement = _receipt(session, flour["id"], {"quantity": "3.000", "total_cost": "10.00"})

    assert movement.status_code == 201, movement.text
    assert movement.json()["unit_cost"] == "3.33"


def test_total_cost_works_for_pieces(session: TestClient):
    """10.00 for 4 pieces is 2.50/piece — the derivation is unit-independent."""
    eggs = _ingredient(session, "Egg", unit="pieces")
    movement = _receipt(session, eggs["id"], {"quantity": "4", "total_cost": "10.00"})

    assert movement.status_code == 201, movement.text
    assert movement.json()["unit_cost"] == "2.50"


def test_the_derived_cost_becomes_the_first_price(session: TestClient):
    """FR-014: the derived unit cost is what the ingredient is priced at, so a recipe
    can cost it immediately."""
    vanilla = _ingredient(session, "Vanilla pod")
    _receipt(session, vanilla["id"], {"quantity": "1.000", "total_cost": "2.00"})

    prices = session.get(f"/api/ingredients/{vanilla['id']}/prices", headers=ORIGIN)
    assert prices.status_code == 200, prices.text
    assert prices.json()[0]["unit_cost"] == "2.00"


# --- the two-cost rule --------------------------------------------------------


def test_unit_cost_is_still_accepted(session: TestClient):
    """API clients that already price per unit keep working unchanged."""
    flour = _ingredient(session, "Wheat")
    movement = _receipt(session, flour["id"], {"quantity": "5.000", "unit_cost": "0.60"})

    assert movement.status_code == 201, movement.text
    assert movement.json()["unit_cost"] == "0.60"


def test_sending_both_costs_is_refused(session: TestClient):
    """Ambiguous: two costs for one delivery cannot both be honoured."""
    flour = _ingredient(session, "Wheat")
    refusal = _receipt(session, flour["id"], {"quantity": "1.000", "unit_cost": "0.60", "total_cost": "6.00"})

    assert refusal.status_code == 400, refusal.text
    assert "both" in refusal.json()["error"]["message"]
    assert session.get(f"/api/ingredients/{flour['id']}/movements", headers=ORIGIN).json() == [], "a refusal writes nothing"


def test_sending_neither_cost_is_refused(session: TestClient):
    """A receipt must carry a cost."""
    flour = _ingredient(session, "Wheat")
    refusal = _receipt(session, flour["id"], {"quantity": "1.000"})

    assert refusal.status_code == 400, refusal.text
    assert "needs a cost" in refusal.json()["error"]["message"]


def test_unknown_fields_are_still_refused(session: TestClient):
    """The endpoint keeps naming fields it does not accept."""
    flour = _ingredient(session, "Wheat")
    refusal = _receipt(session, flour["id"], {"quantity": "1.000", "total_cost": "6.00", "price": "6.00"})

    assert refusal.status_code == 400, refusal.text
    assert "price" in refusal.json()["error"]["message"]
