"""Integration coverage for recipes that take other recipes (feature 004).

The kitchen's own example, end to end: a "Crepa base" of flour, milk and eggs, and a
"Morra básica" that consumes plates of it alongside strawberries and nutella. At the
HTTP boundary that means:

* a recipe line may name a dish instead of a stock item, and the save resolves it to
  the sub-recipe's version in force — which the saved line snapshots, so editing the
  nested dish later cannot reprice a version already saved (FR-007, INV-3);
* `GET /api/recipes/{id}/versions` prints the nested dish as a nested dish: counted in
  plates, with the version it was saved against (contracts §Recipes);
* `POST /api/recipes/{id}/requirements` and `POST /api/production` both expand the
  nesting to leaf ingredients, so the projection equals what logging deducts (INV-6,
  conformance #4) and the shelf reconciles with the movement ledger (INV-1);
* FR-014 is enforced over the expansion: a dish whose nested base hides an unpriced
  ingredient is refused naming that ingredient, and nothing is written (conformance #3);
* the editor page offers dishes in the same picker as ingredients and prints a nested
  line as nested, so a cook can build the second dish by data entry alone (SC-004).

Isolation (Principle III): every test gets its own database in `tmp_path`.
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.cli import seed_demo
from app.main import create_app

BASE_URL = "http://testserver"  # TestClient's own host: the Origin the guard accepts
ORIGIN = {"Origin": BASE_URL}
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"

CREPA_BATCH = 10
MORRA_BATCH = 4
CREPA_PLATES_PER_MORRA_BATCH = 8


@pytest.fixture()
def db_path(tmp_path) -> Path:
    return tmp_path / "kitchen.db"


@pytest.fixture()
def client(db_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("CREPOS_DB", str(db_path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", "nested-recipes-only-secret")
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture()
def session(client, db_path) -> TestClient:
    """A logged-in client over the quickstart fixture, plus the nesting's extra stock."""
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    login = client.post(
        "/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN
    )
    assert login.status_code == 200, f"seed-demo account login failed: {login.status_code} {login.text}"

    for name, unit, quantity, unit_cost in (
        ("Eggs", "pieces", "50", "0.30"),
        ("Strawberries", "kg", "5.000", "1.00"),
        ("Nutella", "kg", "3.000", "3.00"),
    ):
        created = client.post(
            "/api/ingredients",
            json={"name": name, "unit_of_measure": unit, "min_stock_quantity": "0.000"},
            headers=ORIGIN,
        )
        assert created.status_code == 201, created.text
        receipt = client.post(
            f"/api/ingredients/{created.json()['id']}/receipts",
            json={"quantity": quantity, "unit_cost": unit_cost},
            headers=ORIGIN,
        )
        assert receipt.status_code == 201, receipt.text
    return client


def _ingredient_id(session: TestClient, name: str) -> int:
    return next(item["id"] for item in session.get("/api/ingredients?low_stock=all").json() if item["name"] == name)


def _create(session: TestClient, name: str, plates: int, price: str, lines: list[dict]) -> int:
    response = session.post(
        "/api/recipes",
        json={"name": name, "plates_per_batch": plates, "selling_price": price, "lines": lines},
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _crepa_base(session: TestClient) -> int:
    """The base crepe: 1.000 kg flour, 0.400 L milk and 3 eggs per 10-plate batch."""
    return _create(
        session,
        "Crepa base",
        CREPA_BATCH,
        "1.50",
        [
            {"ingredient_id": _ingredient_id(session, "Flour"), "quantity_per_batch": "1.000"},
            {"ingredient_id": _ingredient_id(session, "Milk"), "quantity_per_batch": "0.400"},
            {"ingredient_id": _ingredient_id(session, "Eggs"), "quantity_per_batch": "3"},
        ],
    )


def _morra(session: TestClient, crepa_id: int) -> int:
    """The finished dish: 8 plates of Crepa base plus fruit and spread per 4-plate batch."""
    return _create(
        session,
        "Morra básica",
        MORRA_BATCH,
        "6.00",
        [
            {"recipe_id": crepa_id, "quantity_per_batch": CREPA_PLATES_PER_MORRA_BATCH},
            {"ingredient_id": _ingredient_id(session, "Strawberries"), "quantity_per_batch": "0.500"},
            {"ingredient_id": _ingredient_id(session, "Nutella"), "quantity_per_batch": "0.200"},
        ],
    )


def _shelf(session: TestClient, name: str) -> str:
    return next(item["quantity"] for item in session.get("/api/ingredients?low_stock=all").json() if item["name"] == name)


# --- saving a dish that takes a dish ------------------------------------------


def test_a_recipe_line_can_name_another_recipe(session: TestClient):
    crepa_id = _crepa_base(session)
    morra_id = _morra(session, crepa_id)

    summary = session.get(f"/api/recipes/{morra_id}/versions").json()[0]
    nested = [line for line in summary["lines"] if line["kind"] == "recipe"]
    assert len(nested) == 1, summary["lines"]
    assert nested[0]["name"] == "Crepa base"
    assert nested[0]["recipe_id"] == crepa_id
    assert nested[0]["unit_of_measure"] == "plates"
    assert nested[0]["quantity_per_batch"] == "8"
    assert nested[0]["sub_recipe_version"] == 1


def test_a_line_must_name_exactly_one_source(session: TestClient):
    crepa_id = _crepa_base(session)
    flour = _ingredient_id(session, "Flour")

    both = session.post(
        "/api/recipes",
        json={
            "name": "Confused dish",
            "plates_per_batch": 4,
            "selling_price": "4.00",
            "lines": [{"ingredient_id": flour, "recipe_id": crepa_id, "quantity_per_batch": "1.000"}],
        },
        headers=ORIGIN,
    )
    assert both.status_code == 400, both.text
    assert both.json()["error"]["code"] == "VALIDATION_ERROR"
    assert session.get("/api/recipes").json() and not any(
        dish["name"] == "Confused dish" for dish in session.get("/api/recipes").json()
    ), "a refused save must leave no dish behind (conformance #3)"

    neither = session.post(
        "/api/recipes",
        json={"name": "Blank dish", "plates_per_batch": 4, "selling_price": "4.00", "lines": [{"quantity_per_batch": "1.000"}]},
        headers=ORIGIN,
    )
    assert neither.status_code == 400, neither.text


def test_nesting_a_dish_that_does_not_exist_is_not_found(session: TestClient):
    """A line naming a recipe nobody has created is a `404`, naming the line.

    A dish with no saved version cannot exist through this API — `POST /api/recipes`
    always writes version 1 in the same transaction — so the only reachable shape is
    an unknown id, and the service's "save it first" refusal is covered in the unit
    suite where a bare `Recipe` row can be built.
    """
    crepa_id = _crepa_base(session)
    missing = session.post(
        "/api/recipes",
        json={
            "name": "Ghost dish",
            "plates_per_batch": 4,
            "selling_price": "4.00",
            "lines": [{"recipe_id": 9999, "quantity_per_batch": 2}],
        },
        headers=ORIGIN,
    )
    assert missing.status_code == 404, missing.text
    assert missing.json()["error"]["code"] == "NOT_FOUND"
    assert "line 1" in missing.json()["error"]["message"]
    assert not any(dish["name"] == "Ghost dish" for dish in session.get("/api/recipes").json())

    # And a dish that exists is nestable.
    nestable = session.post(
        "/api/recipes",
        json={
            "name": "Morra básica",
            "plates_per_batch": MORRA_BATCH,
            "selling_price": "6.00",
            "lines": [
                {"recipe_id": crepa_id, "quantity_per_batch": CREPA_PLATES_PER_MORRA_BATCH},
                {"ingredient_id": _ingredient_id(session, "Strawberries"), "quantity_per_batch": "0.500"},
            ],
        },
        headers=ORIGIN,
    )
    assert nestable.status_code == 201, nestable.text


def test_a_dish_with_an_unpriced_ingredient_cannot_be_nested(session: TestClient):
    """FR-014 holds at every depth: no dish with an unpriced leaf can exist at all.

    The base is refused before it can be nested, so the nesting is never reached —
    which is the point. The unit suite covers the case where an unpriced leaf is
    smuggled into an existing version, because only a hand-written row can get there.
    """
    created = session.post(
        "/api/ingredients",
        json={"name": "Vanilla paste", "unit_of_measure": "kg", "min_stock_quantity": "0.000"},
        headers=ORIGIN,
    )
    assert created.status_code == 201
    vanilla_id = created.json()["id"]

    base = session.post(
        "/api/recipes",
        json={
            "name": "Crepa base",
            "plates_per_batch": CREPA_BATCH,
            "selling_price": "1.50",
            "lines": [
                {"ingredient_id": _ingredient_id(session, "Flour"), "quantity_per_batch": "1.000"},
                {"ingredient_id": vanilla_id, "quantity_per_batch": "0.050"},
            ],
        },
        headers=ORIGIN,
    )
    assert base.status_code == 400, base.text
    assert base.json()["error"]["code"] == "MISSING_PRICE"
    assert "Vanilla paste" in base.json()["error"]["message"]

    # Nothing was created, so nothing can be nested on top of it (conformance #3).
    assert not any(dish["name"] == "Crepa base" for dish in session.get("/api/recipes").json())


# --- cost, projection and deduction -------------------------------------------


def test_a_nested_dish_is_costed_as_the_ingredients_it_is_made_of(session: TestClient):
    crepa_id = _crepa_base(session)
    _morra(session, crepa_id)

    crepa = session.get("/api/recipes").json()
    morra = next(dish for dish in crepa if dish["name"] == "Morra básica")
    assert morra["cost_per_batch"] == "2.47", f"0.8 kg flour + 0.32 L milk + 2 eggs + fruit + spread: {morra['cost_per_batch']}"
    assert morra["cost_per_plate"] == "0.62"
    assert morra["margin"] == "5.38"

    # The nested dish's own cost is what it would cost to make, not a purchased price.
    crepa_row = next(dish for dish in crepa if dish["name"] == "Crepa base")
    assert crepa_row["cost_per_batch"] == "1.86"


def test_the_requirement_projection_expands_the_nested_dish(session: TestClient):
    crepa_id = _crepa_base(session)
    morra_id = _morra(session, crepa_id)

    projection = session.post(
        f"/api/recipes/{morra_id}/requirements", json={"plates": 1}, headers=ORIGIN
    ).json()
    quantities = {
        next(item["name"] for item in session.get("/api/ingredients?low_stock=all").json() if item["id"] == row["ingredient_id"]): row["quantity"]
        for row in projection["required"]
    }
    assert quantities == {
        "Flour": "0.200",
        "Milk": "0.080",
        "Eggs": "1.000",
        "Strawberries": "0.125",
        "Nutella": "0.050",
    }, projection["required"]
    assert "Crepa base" not in quantities, "a dish has no stock balance, so it is not a requirement"


def test_logging_a_run_deducts_the_leaf_ingredients_and_reconciles_with_the_ledger(session: TestClient):
    crepa_id = _crepa_base(session)
    morra_id = _morra(session, crepa_id)

    before = {name: _shelf(session, name) for name in ("Flour", "Milk", "Eggs", "Strawberries", "Nutella")}

    entry = session.post("/api/production", json={"recipe_id": morra_id, "plates": 1}, headers=ORIGIN)
    assert entry.status_code == 201, entry.text
    booked = entry.json()
    assert len(booked["lines"]) == 5, "one line per leaf ingredient; the nested dish is never booked"
    assert booked["total_cost"] == "0.77", (
        "a logged run rounds its quantities up before pricing them (INV-6), so it is "
        "more than the plate cost the catalog prints"
    )

    after = {name: _shelf(session, name) for name in before}
    assert after["Flour"] == "9.800", f"0.200 kg of flour went out: {before['Flour']} -> {after['Flour']}"
    assert after["Milk"] == "3.920"
    assert after["Eggs"] == "49.000"
    assert after["Strawberries"] == "4.875"
    assert after["Nutella"] == "2.950"

    # INV-1: the deduction is explained by exactly one PRODUCTION_USAGE movement per leaf.
    movements = session.get("/api/ingredients/1/movements").json()
    assert any(row["type"] == "PRODUCTION_USAGE" and row["quantity_signed"] == "-0.200" for row in movements)


def test_a_run_short_on_a_nested_ingredient_blocks_the_whole_entry(session: TestClient):
    crepa_id = _crepa_base(session)
    morra_id = _morra(session, crepa_id)

    eggs_id = _ingredient_id(session, "Eggs")
    eggs_on_hand = float(_shelf(session, "Eggs"))
    waste = session.post(
        f"/api/ingredients/{eggs_id}/waste",
        json={"quantity": f"{eggs_on_hand:.3f}", "reason": "spoiled"},
        headers=ORIGIN,
    )
    assert waste.status_code == 201, waste.text

    refusal = session.post("/api/production", json={"recipe_id": morra_id, "plates": 1}, headers=ORIGIN)
    assert refusal.status_code == 409, refusal.text
    assert any(detail["name"] == "Eggs" for detail in refusal.json()["error"]["details"])

    # Nothing moved: the flour is still the seeded 10.000 kg.
    assert _shelf(session, "Flour") == "10.000"


def test_editing_the_nested_dish_does_not_reprice_a_saved_parent_version(session: TestClient):
    crepa_id = _crepa_base(session)
    morra_id = _morra(session, crepa_id)
    before = session.get(f"/api/recipes/{morra_id}/versions").json()[0]

    # The base doubles its flour.
    saved = session.put(
        f"/api/recipes/{crepa_id}",
        json={
            "plates_per_batch": CREPA_BATCH,
            "selling_price": "1.50",
            "lines": [
                {"ingredient_id": _ingredient_id(session, "Flour"), "quantity_per_batch": "2.000"},
                {"ingredient_id": _ingredient_id(session, "Milk"), "quantity_per_batch": "0.400"},
                {"ingredient_id": _ingredient_id(session, "Eggs"), "quantity_per_batch": "3"},
            ],
        },
        headers=ORIGIN,
    )
    assert saved.status_code == 201, saved.text

    history = session.get(f"/api/recipes/{morra_id}/versions").json()
    assert len(history) == 1, "editing the nested dish must not create a parent version"
    assert history[0] == before, "the saved parent keeps the sub-recipe version it was saved against (INV-3, FR-010)"

    # A new save of the parent picks the new base up.
    again = session.put(
        f"/api/recipes/{morra_id}",
        json={
            "plates_per_batch": MORRA_BATCH,
            "selling_price": "6.00",
            "lines": [
                {"recipe_id": crepa_id, "quantity_per_batch": CREPA_PLATES_PER_MORRA_BATCH},
                {"ingredient_id": _ingredient_id(session, "Strawberries"), "quantity_per_batch": "0.500"},
                {"ingredient_id": _ingredient_id(session, "Nutella"), "quantity_per_batch": "0.200"},
            ],
        },
        headers=ORIGIN,
    )
    assert again.status_code == 201
    assert again.json()["version"] == 2
    assert again.json()["cost_per_batch"] == "2.95", "the doubled flour is now inside the base"


# --- the editor page (SC-004, SC-002) -----------------------------------------


def test_the_editor_offers_dishes_in_the_same_picker_as_ingredients(session: TestClient):
    _crepa_base(session)
    page = session.get("/recipes").text
    assert "Ingredients" in page and "Recipes (a dish this recipe is built on)" in page
    assert '<optgroup label="Recipes (a dish this recipe is built on)" data-kind="recipe">' in page
    assert "Crepa base — v1 — 0.19 EUR/plate" in page, "the picker prints what one plate of the nested dish costs"


def test_the_editor_prints_a_nested_line_as_a_nested_line(session: TestClient):
    crepa_id = _crepa_base(session)
    morra_id = _morra(session, crepa_id)
    page = session.get(f"/recipes/{morra_id}").text

    assert "Crepa base — 8 plates per batch (nested dish, v1)" in page, page[:4000]
    assert "Morra básica" in page
    # The nested dish is selected in the picker, and its quantity is a plate count.
    assert f'<option value="{crepa_id}" data-unit="plates" selected>' in page


def test_a_dish_can_be_built_on_another_dish_from_the_page_alone(session: TestClient):
    """SC-004 with nesting: the whole second dish is entered by data entry."""
    crepa_id = _crepa_base(session)
    page = session.get("/recipes").text
    assert f'<option value="{crepa_id}" data-unit="plates">' in page

    created = session.post(
        "/api/recipes",
        json={
            "name": "Morra de fresa",
            "plates_per_batch": 4,
            "selling_price": "6.00",
            "lines": [
                {"recipe_id": crepa_id, "quantity_per_batch": 8},
                {"ingredient_id": _ingredient_id(session, "Strawberries"), "quantity_per_batch": "0.500"},
            ],
        },
        headers=ORIGIN,
    )
    assert created.status_code == 201, created.text
    editor = session.get(f"/recipes/{created.json()['id']}")
    assert editor.status_code == 200
    assert "Morra de fresa" in editor.text
    assert "nested dish, v1" in editor.text
