"""Contract coverage for recipes (T026; tests first — Principle II).

Pinned at the HTTP boundary against `contracts/http-api.md` §Recipes, computed
from the same rounding primitives the service must use (`app.units.ceil_quantity`,
`round_half_up`, `format_quantity` — research R3), never from a re-derivation:

* `POST /api/recipes/{id}/requirements` with `{plates}` answers exactly
  `{plates, batches, required: [{ingredient_id, quantity}], estimated_cost}`, one
  line per recipe line, quantities as 3 dp strings and cost as a 2 dp money
  string (FR-008);
* conformance #4 / INV-6 — each projected quantity is
  `ceil(quantity_per_batch × plates ÷ plates_per_batch)` in minor units, the very
  rule the production deduction uses, so the projection is what logging will take,
  not a per-batch guess;
* `GET /api/recipes/{id}/versions` answers per-version `cost_per_batch` /
  `cost_per_plate` from the price in force at that version's `created_at`, not
  today's price (FR-010, research R4);
* conformance #3 — a save refused with `MISSING_PRICE` (FR-014) leaves nothing
  observable behind: no recipe row, no version, no repointed current version,
  no balance or movement.

RED by design until T028/T029 land: `src/app/api/recipes.py` does not exist yet,
so every request here currently answers 404 inside the contract envelope. That is
the gap these tests pin; they turn green when the endpoints exist, not by being
weakened. The recipe endpoints are exercised only through HTTP — no service call —
so the shape a client sees is what is asserted (Principle III).

Boundary notes, deliberately left open rather than guessed:
* the contract names `batches` but does not say whether it is the exact fractional
  batch count (30 plates at 20 plates/batch = 1.5, as the spec's own "log 30 plates
  (1.5 batches)" puts it) or the whole batches a cook must make (2). Every
  assertion below accepts either reading, and the *quantities* are pinned exactly
  regardless: they are per-plate, not per-whole-batch.
* `GET /api/recipes/{id}/versions` is described as "version summaries with
  `created_at`, `cost_per_batch` and `cost_per_plate`" without enumerating the
  whole key set, so those three keys are required and extra keys are tolerated.
* FR-010 words costing as "the ingredient prices applicable at the time of
  computation", while contracts §Recipes pins the versions endpoint to the price
  in force at each version's `created_at`. The narrower contract wording is what
  is pinned here; `GET /api/recipes` (the current version) is asserted at today's
  prices, which satisfies FR-010's wording for the recipe as it stands now.
* FR-004's `<` vs `<=` and similar open readings are avoided here by using plate
  counts and prices that give one answer under any of them.
"""

import re
from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.cli import seed_demo
from app.db import build_engine, session_factory
from app.main import create_app
from app.models.modifier import ModifierGroup
from app.models.recipe import RecipeModifierGroup, RecipeVersion
from app.units import (
    UNIT_SCALE,
    ceil_quantity,
    format_cents,
    format_quantity,
    round_half_up,
    to_cents,
    to_minor,
)

BASE_URL = "http://testserver"  # matches CREPOS_BASE_URL in the fixture
ORIGIN = {"Origin": BASE_URL}
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"

REQUIREMENT_KEYS = {"plates", "batches", "required", "estimated_cost"}
LINE_KEYS = {"ingredient_id", "quantity"}
VERSION_KEYS = {"created_at", "cost_per_batch", "cost_per_plate"}
QUANTITY_RE = re.compile(r"^\d+\.\d{3}$")
MONEY_RE = re.compile(r"^\d+\.\d{2}$")
TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")

# The quickstart fixture, restated so every expected figure below is a hand
# calculation the reader can check (quickstart.md §Demo seed data).
CREPE_NAME = "Crêpe Classique"
CREPE_BATCH = 20
# One 3-plate test batch's flour line, in mg: the residue case INV-6 is about.
BATTER_PER_BATCH_MG = 100_000
# name, unit, quantity per batch, seeded unit cost
CREPE_LINES = (
    ("Flour", "kg", "1.000", "0.60"),
    ("Milk", "L", "0.400", "0.90"),
    ("Butter", "kg", "0.200", "5.00"),
    ("Sugar", "kg", "0.100", "0.80"),
)


@pytest.fixture()
def db_path(tmp_path) -> Path:
    return tmp_path / "kitchen.db"


@pytest.fixture()
def client(db_path, monkeypatch) -> Iterator[TestClient]:
    """An app over a throwaway database; no state is shared between tests."""
    monkeypatch.setenv("CREPOS_DB", str(db_path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", "recipe-contract-secret")
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture()
def session(db_path, client) -> TestClient:
    """A logged-in client over the quickstart fixture (four priced ingredients + Crêpe Classique)."""
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    login = client.post("/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN)
    assert login.status_code == 200, f"seed-demo account login failed: {login.status_code} {login.text}"
    return client


def assert_error_envelope(response, code: str) -> dict:
    """Every non-2xx body is `{"error": {"code", "message", "details"}}`."""
    status = {"VALIDATION_ERROR": 400, "MISSING_PRICE": 400, "NOT_FOUND": 404, "UNAUTHORIZED": 401}[code]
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


def _ingredient(session: TestClient, name: str) -> dict:
    response = session.get("/api/ingredients?low_stock=all")
    assert response.status_code == 200, response.text
    matches = [item for item in response.json() if item["name"] == name]
    assert matches, f"no ingredient named {name!r}"
    return matches[0]


def _create_ingredient(session: TestClient, name: str, unit: str) -> dict:
    """An ingredient with a balance row at 0 and, deliberately, no price row."""
    response = session.post("/api/ingredients", json={"name": name, "unit_of_measure": unit}, headers=ORIGIN)
    assert response.status_code == 201, response.text
    return response.json()


def _receipt(session: TestClient, ingredient_id: int, quantity: str, unit_cost: str) -> None:
    """A receipt at a new unit cost: `apply_movement` appends the differing price row (FR-009)."""
    response = session.post(
        f"/api/ingredients/{ingredient_id}/receipts",
        json={"quantity": quantity, "unit_cost": unit_cost},
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text


def _recipes(session: TestClient) -> list[dict]:
    response = session.get("/api/recipes")
    assert response.status_code == 200, response.text
    return response.json()


def _recipe(session: TestClient, name: str) -> dict:
    matches = [item for item in _recipes(session) if item.get("name") == name]
    assert matches, f"no recipe named {name!r} in {matches!r}"
    return matches[0]


def _versions(session: TestClient, recipe_id: int) -> list[dict]:
    response = session.get(f"/api/recipes/{recipe_id}/versions")
    assert response.status_code == 200, response.text
    return response.json()


def _requirements(session: TestClient, recipe_id: int, plates: int) -> dict:
    response = session.post(f"/api/recipes/{recipe_id}/requirements", json={"plates": plates}, headers=ORIGIN)
    assert response.status_code == 200, response.text
    return response.json()


def _expected_quantity(quantity_per_batch: str, unit: str, plates: int, plates_per_batch: int) -> str:
    """The contract's quantity: ceil over the true share, rendered at 3 dp (INV-6)."""
    minor = ceil_quantity(to_minor(quantity_per_batch, unit), plates, plates_per_batch)
    return format_quantity(minor, unit)


def _line_cost_cents(unit_cost: str, quantity_per_batch: str, unit: str, plates: int, plates_per_batch: int) -> int:
    """One line's cost at a given unit cost: the rounded-up quantity, priced half-up (research R3)."""
    minor = ceil_quantity(to_minor(quantity_per_batch, unit), plates, plates_per_batch)
    return round_half_up(to_cents(unit_cost) * minor, UNIT_SCALE[unit])


# --- the shape of a requirement projection ------------------------------------


def test_requirements_returns_exactly_the_contract_fields(session: TestClient):
    recipe = _recipe(session, CREPE_NAME)
    payload = _requirements(session, recipe["id"], 20)

    assert set(payload) == REQUIREMENT_KEYS, f"requirements keys {set(payload)!r}, contract wants {REQUIREMENT_KEYS!r}"
    assert payload["plates"] == 20 and isinstance(payload["plates"], int), f"plates echoed as an int: {payload['plates']!r}"
    assert isinstance(payload["batches"], (int, float, str)) and not isinstance(payload["batches"], bool), (
        f"batches must be a number, got {payload['batches']!r}"
    )
    assert isinstance(payload["estimated_cost"], str) and MONEY_RE.match(payload["estimated_cost"]), (
        f"estimated_cost must be a 2 dp money string, got {payload['estimated_cost']!r}"
    )

    for line in payload["required"]:
        assert set(line) == LINE_KEYS, f"requirement line keys {set(line)!r}, contract wants {LINE_KEYS!r}"
        assert isinstance(line["ingredient_id"], int), f"ingredient_id must be an int: {line['ingredient_id']!r}"
        assert isinstance(line["quantity"], str) and QUANTITY_RE.match(line["quantity"]), (
            f"quantity must be a 3 dp decimal string, got {line['quantity']!r}"
        )


def test_the_projection_for_whole_batches_is_the_batch_quantity_times_the_count(session: TestClient):
    """US2 independent test: 3 batches of Crêpe Classique = 3 × each per-batch quantity."""
    recipe = _recipe(session, CREPE_NAME)
    payload = _requirements(session, recipe["id"], 60)

    assert Decimal(str(payload["batches"])) == 3, f"60 plates at 20/batch is 3 batches, got {payload['batches']!r}"
    projected = {line["ingredient_id"]: line["quantity"] for line in payload["required"]}
    expected = {
        _ingredient(session, name)["id"]: _expected_quantity(quantity, unit, 60, CREPE_BATCH)
        for name, unit, quantity, _ in CREPE_LINES
    }
    assert projected == expected, f"projection {projected!r} != per-batch × 3 {expected!r}"
    assert projected[_ingredient(session, "Flour")["id"]] == "3.000"
    assert projected[_ingredient(session, "Milk")["id"]] == "1.200"

    # Hand check (quickstart): 0.60×3 + 0.90×1.2 + 5.00×0.6 + 0.80×0.3 = 6.12,
    # summed as already-rounded line costs, never from unrounded inputs (R3).
    assert payload["estimated_cost"] == "6.12", f"estimated_cost {payload['estimated_cost']!r}, hand calculation 6.12"
    cents = sum(_line_cost_cents(unit_cost, quantity, unit, 60, CREPE_BATCH) for _, unit, quantity, unit_cost in CREPE_LINES)
    assert Decimal(payload["estimated_cost"]) == Decimal(format_cents(cents))


# --- INV-6: the round-up rule, identical to production deduction --------------


def _create_recipe(session: TestClient, name: str, plates_per_batch: int, selling_price: str, lines: list[dict]) -> int:
    """Save a recipe and return its id; the contract spells it `id` in a header and
    `recipe_id` in a save response, so either spelling is accepted here."""
    response = session.post(
        "/api/recipes",
        json={"name": name, "plates_per_batch": plates_per_batch, "selling_price": selling_price, "lines": lines},
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text
    body = response.json()
    recipe_id = body.get("id", body.get("recipe_id"))
    assert recipe_id is not None, f"a 201 recipe save must identify the recipe it created: {body!r}"
    return recipe_id


def test_a_fractional_batch_rounds_up_per_line_and_drops_no_residue(session: TestClient):
    """Conformance #4: a share that does not divide evenly is rounded UP, per line."""
    flour = _ingredient(session, "Flour")
    recipe_id = _create_recipe(session, "Third-batch batter", 3, "4.00", [{"ingredient_id": flour["id"], "quantity_per_batch": "0.100"}])

    # ceil(100000 mg × 1 ÷ 3) = 33334 mg — the third of a gram is never dropped (quickstart Scenario H).
    projections: dict[int, dict] = {}
    for plates, expected in ((1, "0.033"), (7, "0.233"), (20, "0.667")):
        payload = _requirements(session, recipe_id, plates)
        assert payload["required"] == [{"ingredient_id": flour["id"], "quantity": expected}], (
            f"{plates} plates of a 3-plate batch: expected {expected}, got {payload['required']!r}"
        )
        stored = ceil_quantity(BATTER_PER_BATCH_MG, plates, 3)
        exact = Decimal(BATTER_PER_BATCH_MG) * plates / Decimal(3)
        # The residue is checked against the integer `ceil_quantity` produces, not
        # against the 3 dp string: contracts/http-api.md states the rendered string is
        # a display of the stored minor-unit integer and that no arithmetic is ever
        # performed on it ("0.033" is 33334 mg shown at gram resolution).
        assert Decimal(stored) > exact, f"{plates} plates: {stored} mg does not cover the true share {exact}"
        assert Decimal(stored) - exact < 1, f"{plates} plates: {stored} mg over-deducts by more than one minor unit"
        assert format_quantity(stored, "kg") == expected, f"{plates} plates: {stored} mg must render as {expected}"
        projections[plates] = payload

    # 7 plates of a 3-plate batch is 2.33 batches, not 3 whole batches (0.300 kg): the
    # projection is the per-plate share logging will take, never "whole batches rounded up".
    assert to_minor(projections[7]["required"][0]["quantity"], "kg") < 3 * BATTER_PER_BATCH_MG, (
        f"7 plates must not be projected as 3 whole batches: {projections[7]['required']!r}"
    )

    # `batches` is accepted under either reading (see the boundary note above); it must
    # still describe the plate count that was asked for.
    batches = Decimal(str(projections[7]["batches"]))
    exact_batches = Decimal(7) / Decimal(3)
    assert batches > 0, f"batches must be positive, got {projections[7]['batches']!r}"
    # 1/100 tolerance so a 2 dp rendering of the exact fraction ("2.33") is not
    # mistaken for an under-count.
    assert batches >= exact_batches - Decimal("0.01"), f"batches {batches} covers fewer plates than requested ({exact_batches})"
    assert batches < exact_batches + 1, f"batches {batches} is more than one batch more than the plate count needs"


def test_requirements_reject_a_plate_count_below_one_and_an_unknown_recipe(session: TestClient):
    recipe = _recipe(session, CREPE_NAME)
    assert_error_envelope(session.post(f"/api/recipes/{recipe['id']}/requirements", json={"plates": 0}, headers=ORIGIN), "VALIDATION_ERROR")
    assert_error_envelope(session.post(f"/api/recipes/{recipe['id']}/requirements", json={"plates": -3}, headers=ORIGIN), "VALIDATION_ERROR")
    assert_error_envelope(session.post(f"/api/recipes/{recipe['id']}/requirements", json={"plates": "thirty"}, headers=ORIGIN), "VALIDATION_ERROR")
    assert_error_envelope(session.post("/api/recipes/99999/requirements", json={"plates": 10}, headers=ORIGIN), "NOT_FOUND")

    assert _requirements(session, recipe["id"], 20)["required"], "the rejected requests must have changed nothing"


# --- version costs are dated to the version, not to today ---------------------


def test_version_summaries_render_money_and_timestamps_per_the_contract(session: TestClient):
    recipe = _recipe(session, CREPE_NAME)
    versions = _versions(session, recipe["id"])
    assert versions, "the seeded recipe must have at least one version"
    for version in versions:
        missing = VERSION_KEYS - set(version)
        assert not missing, f"version summary missing {missing}: {version!r}"
        assert TIMESTAMP_RE.match(version["created_at"]), f"created_at must be ISO-8601 with an offset: {version['created_at']!r}"
        for key in ("cost_per_batch", "cost_per_plate"):
            assert isinstance(version[key], str) and MONEY_RE.match(version[key]), f"{key} must be a 2 dp money string: {version[key]!r}"

    # Seeded prices: 0.60 + 0.36 + 1.00 + 0.08 = 2.04/batch, 204/20 = 10.2 -> 10 cents/plate.
    first = versions[0]
    assert first["cost_per_batch"] == "2.04", f"version 1 batch cost {first['cost_per_batch']!r}, hand calculation 2.04"
    assert first["cost_per_plate"] == "0.10", f"version 1 plate cost {first['cost_per_plate']!r}, hand calculation 0.10"


def test_an_older_version_keeps_the_price_in_force_when_it_was_created(session: TestClient):
    """`versions` costs use `created_at`, not today's price (contracts §Recipes)."""
    recipe = _recipe(session, CREPE_NAME)
    before = _versions(session, recipe["id"])
    assert before[0]["cost_per_batch"] == "2.04"

    butter = _ingredient(session, "Butter")
    _receipt(session, butter["id"], "1.000", "5.50")  # today's butter price is 5.50/kg

    after = _versions(session, recipe["id"])
    assert len(after) == len(before), "a price change must not create a recipe version"
    for earlier, snapshot in zip(after, before, strict=True):
        assert earlier == snapshot, f"version {snapshot} cost shifted when the price changed: {earlier!r}"
    assert after[0]["cost_per_batch"] == "2.04", (
        f"version 1 was created at {after[0]['created_at']}, so it must still cost 2.04, not 2.14 (today's butter)"
    )

    # Today's prices are visible where they belong: the requirement projection.
    projection = _requirements(session, recipe["id"], CREPE_BATCH)
    assert projection["required"] == [
        {"ingredient_id": _ingredient(session, name)["id"], "quantity": _expected_quantity(q, u, CREPE_BATCH, CREPE_BATCH)}
        for name, u, q, _ in CREPE_LINES
    ], "quantities do not depend on price"
    assert projection["estimated_cost"] == "2.14", (
        f"requirements are costed at current prices: {projection['estimated_cost']!r}, expected 2.14 (butter 5.50)"
    )


def test_a_version_created_after_a_price_change_is_costed_at_that_price(session: TestClient):
    """Each version is costed at its own `created_at`, so two versions of one recipe differ."""
    recipe = _recipe(session, CREPE_NAME)
    butter = _ingredient(session, "Butter")

    _receipt(session, butter["id"], "1.000", "5.50")
    saved = session.put(
        f"/api/recipes/{recipe['id']}",
        json={
            "plates_per_batch": CREPE_BATCH,
            "selling_price": "3.50",
            "lines": [
                {"ingredient_id": _ingredient(session, name)["id"], "quantity_per_batch": quantity}
                for name, _, quantity, _ in CREPE_LINES
            ],
        },
        headers=ORIGIN,
    )
    assert saved.status_code == 201, saved.text
    body = saved.json()
    assert {"recipe_id", "version"} <= set(body), f"PUT response keys {set(body)!r}, contract wants recipe_id and version"
    assert body["recipe_id"] == recipe["id"]

    versions = _versions(session, recipe["id"])
    assert len(versions) == 2, f"two versions expected after the save, got {len(versions)}"
    old, new = versions[0], versions[-1]
    assert new["version"] == old["version"] + 1, f"version numbers must increase: {old['version']!r} -> {new['version']!r}"
    assert datetime.fromisoformat(new["created_at"]) >= datetime.fromisoformat(old["created_at"]), (
        "the new version must be dated at or after the one it replaces"
    )

    price_after_change = {"Flour": "0.60", "Milk": "0.90", "Butter": "5.50", "Sugar": "0.80"}
    new_batch_cost = sum(
        _line_cost_cents(price_after_change[name], quantity, unit, CREPE_BATCH, CREPE_BATCH) for name, unit, quantity, _ in CREPE_LINES
    )
    assert new["cost_per_batch"] == format_cents(new_batch_cost) == "2.14", (
        f"version {new['version']} created after the price change must cost 2.14, got {new['cost_per_batch']!r}"
    )
    assert new["cost_per_plate"] == "0.11", f"214 cents over 20 plates is 0.11/plate, got {new['cost_per_plate']!r}"
    assert old["cost_per_batch"] == "2.04", f"version {old['version']} must keep its own price, got {old['cost_per_batch']!r}"

    # The recipe header reports the current version at today's prices (FR-010/FR-011).
    header = _recipe(session, CREPE_NAME)
    assert {"cost_per_batch", "cost_per_plate", "margin"} <= set(header), f"recipe header keys: {set(header)!r}"
    assert header["cost_per_batch"] == "2.14"
    assert header["cost_per_plate"] == "0.11"
    assert header["margin"] == "3.39", f"margin at 3.50 selling and 0.11 cost is 3.39, got {header['margin']!r}"


# --- conformance #3: a MISSING_PRICE save changes nothing ---------------------


def test_a_save_refused_for_a_missing_price_leaves_no_trace(session: TestClient):
    recipe = _recipe(session, CREPE_NAME)
    versions_before = _versions(session, recipe["id"])
    recipes_before = _recipes(session)
    unpriced = _create_ingredient(session, "Vanilla pods", "pieces")
    balance_before = _ingredient(session, "Vanilla pods")

    lines_with_vanilla = [
        {"ingredient_id": _ingredient(session, name)["id"], "quantity_per_batch": quantity}
        for name, _, quantity, _ in CREPE_LINES
    ] + [{"ingredient_id": unpriced["id"], "quantity_per_batch": "2.000"}]

    for method, url, payload in (
        ("post", "/api/recipes", {"name": "Vanilla crepe", "plates_per_batch": 10, "selling_price": "4.00", "lines": lines_with_vanilla}),
        ("put", f"/api/recipes/{recipe['id']}", {"plates_per_batch": CREPE_BATCH, "selling_price": "3.50", "lines": lines_with_vanilla}),
    ):
        response = getattr(session, method)(url, json=payload, headers=ORIGIN)
        error = assert_error_envelope(response, "MISSING_PRICE")
        assert "vanilla" in error["message"].lower() or any("vanilla" in detail.lower() for detail in error["details"]), (
            f"FR-014 requires the refusal to name the ingredient: {error!r}"
        )

    assert _recipes(session) == recipes_before, "a refused save created or altered a recipe row"
    assert _versions(session, recipe["id"]) == versions_before, "a refused save appended a version or repointed the recipe"
    after = _ingredient(session, "Vanilla pods")
    assert after == balance_before, f"the refused save touched the ingredient: {balance_before!r} -> {after!r}"
    history = session.get(f"/api/ingredients/{unpriced['id']}/movements")
    assert history.status_code == 200 and history.json() == [], "a refused recipe save must not write a movement"


# --- a line may name another recipe (feature 004) -----------------------------

NESTED_LINE_KEYS = {"kind", "recipe_id", "name", "sub_recipe_version", "unit_of_measure", "quantity_per_batch"}


def test_a_nested_line_is_reported_as_a_nested_line(session: TestClient):
    """`versions` carries the union the contract promises: ingredient lines and dish lines."""
    flour = _create_ingredient(session, "Nesting flour", "kg")
    _receipt(session, flour["id"], "1.000", "0.60")
    base_id = _create_recipe(session, "Nest base", 10, "1.00", [{"ingredient_id": flour["id"], "quantity_per_batch": "1.000"}])
    top_id = _create_recipe(
        session,
        "Nest top",
        4,
        "5.00",
        [{"recipe_id": base_id, "quantity_per_batch": 8}, {"ingredient_id": flour["id"], "quantity_per_batch": "0.100"}],
    )

    lines = _versions(session, top_id)[0]["lines"]
    nested = [line for line in lines if line["kind"] == "recipe"]
    plain = [line for line in lines if line["kind"] == "ingredient"]
    assert len(nested) == 1 and len(plain) == 1, lines
    assert set(nested[0]) == NESTED_LINE_KEYS, f"nested line keys {set(nested[0])!r}, contract wants {NESTED_LINE_KEYS!r}"
    assert nested[0]["recipe_id"] == base_id
    assert nested[0]["sub_recipe_version"] == 1
    assert nested[0]["unit_of_measure"] == "plates"
    assert nested[0]["quantity_per_batch"] == "8", "a plate count is a whole number, not a 3 dp quantity"

    # The nesting never leaks into `required`: a dish has no stock balance.
    projection = _requirements(session, top_id, 4)
    assert set(projection["required"][0]) == LINE_KEYS, "requirements stay ingredient-only"
    assert all(row["ingredient_id"] != base_id for row in projection["required"]), (
        "a nested dish must be expanded, not listed: recipes have no stock to deduct"
    )
    assert len(projection["required"]) == 1, "flour reached twice is one summed requirement"
    assert projection["required"][0]["quantity"] == _expected_quantity("0.900", "kg", 4, 4), (
        "0.800 through the base plus 0.100 directly"
    )


def test_a_line_naming_both_sources_is_a_validation_error(session: TestClient):
    """The contract's union is exclusive, and the refusal is the envelope."""
    flour = _create_ingredient(session, "Ambiguous flour", "kg")
    _receipt(session, flour["id"], "1.000", "0.60")
    base_id = _create_recipe(session, "Ambiguous base", 10, "1.00", [{"ingredient_id": flour["id"], "quantity_per_batch": "1.000"}])

    response = session.post(
        "/api/recipes",
        json={
            "name": "Ambiguous dish",
            "plates_per_batch": 4,
            "selling_price": "4.00",
            "lines": [{"ingredient_id": flour["id"], "recipe_id": base_id, "quantity_per_batch": "1.000"}],
        },
        headers=ORIGIN,
    )
    error = assert_error_envelope(response, "VALIDATION_ERROR")
    assert "one source" in error["message"], error
    assert not any(dish["name"] == "Ambiguous dish" for dish in _recipes(session)), "a refused save wrote nothing"


# --- Group references on the save payload (change 3.1) -------------------------


def _catalog_group(db_path: Path, name: str) -> int:
    """A catalog group written straight to the database — the read shapes do not
    render modifiers, so the file's own precedent — and its id."""
    engine = build_engine(db_path)
    try:
        with session_factory(engine)() as db:
            group = ModifierGroup(name=name)
            db.add(group)
            db.commit()
            return group.id
    finally:
        engine.dispose()


def _references(db_path: Path, recipe_id: int) -> list[int]:
    """The recipe-level join rows, in id order: the groups this dish references."""
    with session_factory(build_engine(db_path))() as db:
        return list(
            db.scalars(
                select(RecipeModifierGroup.modifier_group_id)
                .where(RecipeModifierGroup.recipe_id == recipe_id)
                .order_by(RecipeModifierGroup.modifier_group_id)
            )
        )


def test_a_recipe_save_carries_group_references(session: TestClient, db_path: Path):
    """The contract's `modifier_groups` field upserts references into the
    recipe-level join (3.1, D5): the save appends a version and references the
    groups it names, and writes no modifier definitions of its own."""
    butter = _ingredient(session, "Butter")
    group_id = _catalog_group(db_path, "Toppings")
    response = session.post(
        "/api/recipes",
        json={
            "name": "Crêpe Suprême",
            "plates_per_batch": 10,
            "selling_price": "5.00",
            "lines": [{"ingredient_id": butter["id"], "quantity_per_batch": "0.200"}],
            "modifier_groups": [group_id],
        },
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text
    recipe_id = _recipe(session, "Crêpe Suprême")["id"]

    # The read shapes do not render modifiers, so the references are checked against
    # the rows the save wrote: the join names the group, and the version carries no
    # snapshot rows of its own (3.1 removed the inline `modifiers` payload).
    assert _references(db_path, recipe_id) == [group_id]
    with session_factory(build_engine(db_path))() as db:
        version = db.scalar(select(RecipeVersion).where(RecipeVersion.recipe_id == recipe_id))
        assert version is not None, "the save did not create the version"
        assert list(db.scalars(select(ModifierGroup.id).where(ModifierGroup.recipe_version_id == version.id))) == []


def test_a_bad_group_reference_in_the_save_is_refused_and_writes_nothing(session: TestClient, db_path: Path):
    """A bad `modifier_groups` entry is the envelope, names what was wrong, and
    writes nothing: an unknown id is the 404, a non-whole id and a non-list the
    validation error, and the save's transaction rolls back — no version appended,
    no reference written."""
    butter = _ingredient(session, "Butter")
    recipe_id = _create_recipe(
        session, "Crêpe Refusée", 10, "5.00", [{"ingredient_id": butter["id"], "quantity_per_batch": "0.200"}]
    )
    versions_before = _versions(session, recipe_id)
    payload = {
        "plates_per_batch": 10,
        "selling_price": "5.00",
        "lines": [{"ingredient_id": butter["id"], "quantity_per_batch": "0.200"}],
    }
    cases = (
        ([999999], "NOT_FOUND", "999999"),
        (["abc"], "VALIDATION_ERROR", "modifier_groups[1]"),
        ("Toppings", "VALIDATION_ERROR", "modifier_groups"),
    )
    for modifier_groups, code, named in cases:
        response = session.put(
            f"/api/recipes/{recipe_id}", json={**payload, "modifier_groups": modifier_groups}, headers=ORIGIN
        )
        error = assert_error_envelope(response, code)
        assert named in error["message"] or any(named in str(detail) for detail in error["details"]), (
            f"the refusal must name what was wrong: {error!r}"
        )
    assert _versions(session, recipe_id) == versions_before, "a refused save appended a version"
    assert _references(db_path, recipe_id) == [], "a refused save wrote a reference"


def test_the_inline_modifiers_payload_is_no_longer_a_save_field(session: TestClient):
    """3.1 removed the inline `modifiers` payload — definitions live in the catalog,
    the save carries group references — so the field is refused by name and nothing
    is written."""
    butter = _ingredient(session, "Butter")
    recipe_id = _create_recipe(
        session, "Crêpe Sans Garniture", 10, "5.00", [{"ingredient_id": butter["id"], "quantity_per_batch": "0.200"}]
    )
    versions_before = _versions(session, recipe_id)
    response = session.put(
        f"/api/recipes/{recipe_id}",
        json={
            "plates_per_batch": 10,
            "selling_price": "5.00",
            "lines": [{"ingredient_id": butter["id"], "quantity_per_batch": "0.200"}],
            "modifiers": [{"name": "Toppings", "options": [{"name": "X", "price_delta_cents": 0}]}],
        },
        headers=ORIGIN,
    )
    error = assert_error_envelope(response, "VALIDATION_ERROR")
    assert "modifiers" in error["message"] or any("modifiers" in str(detail) for detail in error["details"])
    assert _versions(session, recipe_id) == versions_before, "a refused save appended a version"
