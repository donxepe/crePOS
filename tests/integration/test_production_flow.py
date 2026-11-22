"""Integration coverage for the production flow (T033; tests first — Principle II).

One request-driven run of User Story 3 end to end at the HTTP boundary only — no
service call, no SQL — in the order the quickstart runs it, so the state a later
scenario sees is the state an earlier one left:

* Scenario B: 30 plates of Crêpe Classique (1.5 batches of 20) → 201 with
  `total_cost "3.06"` and balances flour 8.500 / milk 3.400 / butter 1.700 /
  sugar 0.850 (FR-003, FR-008);
* Scenario C: 200 plates on that same state → 409 `INSUFFICIENT_STOCK` naming every
  short ingredient — flour 10.000 needed against the 8.500 left after Scenario B,
  plus milk, butter and sugar — and the refused run leaves nothing behind: balances,
  movement history and the entry list are all exactly what they were (V-1,
  conformance #3);
* Scenario H: 1 plate of a 3-plate batch → the deduction is `ceil(100 000 mg ÷ 3)`
  = 33 334 mg, the line is priced at `round_half_up(60 × 33 334 ÷ 1 000 000)` =
  `"0.02"`, and the movement history records that same rounded-up quantity — "the
  third of a gram is never silently dropped" (INV-6, conformance #4);
* plus the INV-1/INV-3 continuity that only an end-to-end run can show: the entry
  pins the version it was logged against, a later recipe save re-deducts nothing,
  and every balance still equals its opening receipt plus the sum of movements.

RED by design (Principle II): `ProductionEntry`/`ProductionLine` (T034),
`services/production.py` (T035) and `api/production.py` (T036) do not exist yet, so
every `POST /api/production` here currently answers 404 inside the contract envelope.
These tests pin the gap; they go green when the endpoints land, not by being weakened.

Two deliberate non-assertions:
* contracts/http-api.md §Production & reports promises "line costs" and `total_cost`
  but never names the key carrying a line's cost or quantity, so lines are read from
  `lines`/`production_lines`/`items` and costs from `line_cost`/`cost`/`line_cost_cents`;
  extra keys on the entry are tolerated;
* a kg quantity is stored in milligrams and rendered at 3 dp, so a 1 mg residue is
  invisible in the string: 33 334 mg and 33 333 mg both read `"-0.033"`. The exact
  33 334 mg is therefore pinned three ways — the movement's rendered value equals
  `format_quantity(33334, "kg")`; a litre line in the same recipe, whose minor unit
  (1 mL) *is* visible at 3 dp, reads `"-0.034"`; and a flour line opened at exactly
  0.100 kg is drained by two 1-plate logs, leaving 33 332 mg, so the third plate is
  refused. A truncated 33 333 mg deduction would leave 33 334 mg and the third log
  would succeed.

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
from app.units import (
    UNIT_SCALE,
    ceil_quantity,
    format_cents,
    format_quantity,
    round_half_up,
    to_cents,
    to_minor,
)

BASE_URL = "http://testserver"  # TestClient's own host: the Origin the guard accepts
ORIGIN = {"Origin": BASE_URL}
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"

# quickstart Scenario B: 30 plates of the seeded recipe at the seeded prices.
CREPE_NAME = "Crêpe Classique"
CREPE_BATCH = 20
CREPE_PLATES = 30
CREPE_LINES = (
    ("Flour", "kg", "1.000", "0.60"),
    ("Milk", "L", "0.400", "0.90"),
    ("Butter", "kg", "0.200", "5.00"),
    ("Sugar", "kg", "0.100", "0.80"),
)
# Scenario C: 200 plates needs 10.000 kg of flour against the 8.500 left after B;
# every one of the four lines is short. Each entry is (available, required) as the
# contract renders it (contracts/http-api.md §Error format).
OVERSHOOT_PLATES = 200
SCENARIO_C_SHORTFALLS = {
    "Flour": ("8.500", "10.000"),
    "Milk": ("3.400", "4.000"),
    "Butter": ("1.700", "2.000"),
    "Sugar": ("0.850", "1.000"),
}

# Scenario H: a 3-plate batch, one plate logged.
FRACTIONAL_NAME = "Third-batch batter"
FRACTIONAL_BATCH = 3
FRACTIONAL_FLOUR = "0.100"  # kg per batch
FRACTIONAL_MILK = "0.100"  # L per batch — the line whose residue is visible at 3 dp
RESIDUE_NAME = "Flour (residue test)"
FLOUR_RESIDUE = ceil_quantity(to_minor(FRACTIONAL_FLOUR, "kg"), 1, FRACTIONAL_BATCH)  # 33 334 mg
MILK_RESIDUE = ceil_quantity(to_minor(FRACTIONAL_MILK, "L"), 1, FRACTIONAL_BATCH)  # 34 mL

SHORTAGE_KEYS = {"ingredient_id", "name", "available", "required"}
QUANTITY_RE = re.compile(r"^-?\d+\.\d{3}$")
MONEY_RE = re.compile(r"^\d+\.\d{2}$")
TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")
LINE_KEYS = ("lines", "production_lines", "items")
LINE_COST_KEYS = ("line_cost", "cost", "line_cost_cents")
LINE_QUANTITY_KEYS = ("quantity_used", "quantity")
VERSION_KEYS = ("version", "version_number", "recipe_version_id", "version_id")


@pytest.fixture()
def db_path(tmp_path) -> Path:
    return tmp_path / "kitchen.db"


@pytest.fixture()
def client(db_path, monkeypatch) -> Iterator[TestClient]:
    """An app over a throwaway database; no state is shared between tests."""
    monkeypatch.setenv("CREPOS_DB", str(db_path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", "production-flow-only-secret")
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


def error_envelope(response, code: str) -> dict:
    """Every refused request is `{"error": {"code", "message", "details"}}` at its status."""
    status = {"VALIDATION_ERROR": 400, "NOT_FOUND": 404, "UNAUTHORIZED": 401, "INSUFFICIENT_STOCK": 409}[code]
    assert response.status_code == status, f"{response.request.method} {response.request.url} -> {response.status_code}: {response.text}"
    body = response.json()
    assert isinstance(body, dict) and set(body) == {"error"}, f"body must be only the error envelope: {body!r}"
    error = body["error"]
    assert error["code"] == code, f"expected {code}, got {error['code']!r}"
    assert isinstance(error["message"], str) and error["message"]
    assert isinstance(error["details"], list)
    return error


def _stock(session: TestClient) -> list[dict]:
    response = session.get("/api/ingredients?low_stock=all")
    assert response.status_code == 200, response.text
    return response.json()


def _ingredient(session: TestClient, name: str) -> dict:
    matches = [item for item in _stock(session) if item["name"] == name]
    assert matches, f"no ingredient named {name!r}"
    return matches[0]


def _balances(session: TestClient) -> dict[str, str]:
    """The stock list exactly as the contract renders it — the state a client can see."""
    return {item["name"]: item["quantity"] for item in _stock(session)}


def _movements(session: TestClient) -> list[dict]:
    """Every movement of every ingredient, tagged with its ingredient id.

    The history row contracts §Stock names does not repeat the ingredient id, so it is
    attached here from the balance row the history was fetched for: without it a
    movement cannot be paired with the line that booked it.
    """
    rows: list[dict] = []
    for item in _stock(session):
        history = session.get(f"/api/ingredients/{item['id']}/movements")
        assert history.status_code == 200, history.text
        rows.extend({**row, "ingredient_id": item["id"]} for row in history.json())
    return rows


def _ledger_total(session: TestClient, ingredient_id: int) -> Decimal:
    """Σ quantity_signed over one ingredient's history (conformance #2)."""
    return sum(
        (Decimal(row["quantity_signed"]) for row in _movements(session) if row["ingredient_id"] == ingredient_id),
        Decimal(0),
    )


def _recipe_id(session: TestClient, name: str = CREPE_NAME) -> int:
    response = session.get("/api/recipes")
    assert response.status_code == 200, response.text
    matches = [recipe for recipe in response.json() if recipe.get("name") == name]
    assert matches, f"recipe {name!r} missing from {matches!r}"
    return matches[0]["id"]


def _create_recipe(session: TestClient, name: str, plates_per_batch: int, selling_price: str, lines: list[dict]) -> int:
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


def _create_ingredient(session: TestClient, name: str, unit: str, min_stock: str) -> dict:
    response = session.post(
        "/api/ingredients",
        json={"name": name, "unit_of_measure": unit, "min_stock_quantity": min_stock},
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _open_stock(session: TestClient, name: str, quantity: str, unit_cost: str) -> dict:
    """A dedicated ingredient whose whole balance is one priced receipt (INV-1, FR-014)."""
    ingredient = _create_ingredient(session, name, "kg", "0.000")
    receipt = session.post(
        f"/api/ingredients/{ingredient['id']}/receipts",
        json={"quantity": quantity, "unit_cost": unit_cost},
        headers=ORIGIN,
    )
    assert receipt.status_code == 201, receipt.text
    return _ingredient(session, name)


def _log(session: TestClient, recipe_id: int, plates: object):
    return session.post("/api/production", json={"recipe_id": recipe_id, "plates": plates}, headers=ORIGIN)


def _entries(session: TestClient) -> list[dict]:
    response = session.get("/api/production")
    assert response.status_code == 200, response.text
    entries = response.json()
    assert isinstance(entries, list), f"GET /api/production must answer an array, got {entries!r}"
    return entries


def _entry_id(entry: dict) -> int:
    """The entry's own id: data-model.md §ProductionEntry says `StockMovement.source_ref`
    references it, so a client has to be able to read it."""
    for key in ("id", "entry_id", "production_id"):
        value = entry.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    raise AssertionError(f"a production entry must identify itself, since its movements reference it: {entry!r}")


def _line_rows(entry: dict) -> list[dict]:
    for key in LINE_KEYS:
        value = entry.get(key)
        if isinstance(value, list):
            return value
    raise AssertionError(f"an entry with line costs must carry its lines: {entry!r}")


def _line_cost_cents(line: dict) -> int:
    for key in LINE_COST_KEYS:
        value = line.get(key)
        if value is None:
            continue
        if isinstance(value, str):
            assert MONEY_RE.match(value), f"a line cost must be a 2 dp money string, got {value!r} in {line!r}"
            return to_cents(value)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    raise AssertionError(f"every production line must carry its cost: {line!r}")


def _line_quantity_booked(line: dict, unit: str, expected_minor: int) -> None:
    """If the entry exposes the quantity it booked, it is the rounded-up value.

    The contract does not name the key, and a 3 dp rendering cannot show a milligram
    residue, so an integer field is asserted exactly and a rendered string only to the
    value `format_quantity` produces.
    """
    for key in LINE_QUANTITY_KEYS:
        value = line.get(key)
        if value is None:
            continue
        if isinstance(value, int) and not isinstance(value, bool):
            assert value == expected_minor, f"{key}={value} booked, INV-6 requires {expected_minor} minor units"
            return
        if isinstance(value, str) and QUANTITY_RE.match(value):
            assert value == format_quantity(expected_minor, unit), (
                f"{key}={value!r} booked, INV-6 requires {format_quantity(expected_minor, unit)} {unit}"
            )
            return


def _usage_movements(session: TestClient, entry: dict) -> list[dict]:
    """The `PRODUCTION_USAGE` movements this entry wrote, found by their source_ref."""
    entry_id = str(_entry_id(entry))
    return [
        row
        for row in _movements(session)
        if row["type"] == "PRODUCTION_USAGE" and str(row["source_ref"]) == entry_id
    ]


def _recorded_at(movement: dict) -> datetime:
    stamp = movement["created_at"]
    assert TIMESTAMP_RE.match(stamp), f"created_at must be ISO-8601 with an offset, got {stamp!r}"
    parsed = datetime.fromisoformat(stamp)
    assert parsed.tzinfo is not None, f"created_at {stamp!r} carries no offset"
    assert abs(datetime.now(UTC) - parsed.astimezone(UTC)) < timedelta(minutes=5), (
        f"created_at {stamp!r} is not the time the movement was recorded"
    )
    return parsed


def _state(session: TestClient) -> tuple[dict[str, str], list[dict], list[dict]]:
    """(balances, movement rows, production entries) — everything conformance #3 observes."""
    return _balances(session), _movements(session), _entries(session)


def _scenario_b(session: TestClient) -> dict:
    """Run Scenario B (30 plates of Crêpe Classique) and return the logged entry."""
    response = _log(session, _recipe_id(session), CREPE_PLATES)
    assert response.status_code == 201, f"Scenario B must log, got {response.status_code}: {response.text}"
    return response.json()


def _fractional_recipe(session: TestClient, flour_id: int, milk_id: int, name: str = FRACTIONAL_NAME) -> int:
    """Scenario H's dish: `FRACTIONAL_BATCH` plates per batch, one flour line, one milk line."""
    return _create_recipe(
        session,
        name,
        FRACTIONAL_BATCH,
        "4.00",
        [
            {"ingredient_id": flour_id, "quantity_per_batch": FRACTIONAL_FLOUR},
            {"ingredient_id": milk_id, "quantity_per_batch": FRACTIONAL_MILK},
        ],
    )


def _expected_line_cost_cents(unit_cost: str, quantity_per_batch: str, unit: str, plates: int, batch: int) -> int:
    """Research R3: the rounded-up quantity, priced half-up to whole cents."""
    return round_half_up(
        to_cents(unit_cost) * ceil_quantity(to_minor(quantity_per_batch, unit), plates, batch), UNIT_SCALE[unit]
    )


# --- Scenario B: the run logs, is priced, and moves exactly what it booked ------


def test_scenario_b_logs_30_plates_for_3_06_and_leaves_the_hand_checked_balances(session: TestClient):
    """quickstart §Scenario B: 1.5 batches of Crêpe Classique cost 3.06 and leave
    flour 8.500, milk 3.400, butter 1.700, sugar 0.850 (FR-003, FR-008)."""
    recipe_id = _recipe_id(session)
    response = _log(session, recipe_id, CREPE_PLATES)
    assert response.status_code == 201, f"201 expected, got {response.status_code}: {response.text}"
    entry = response.json()

    total_cost = entry.get("total_cost")
    assert isinstance(total_cost, str) and MONEY_RE.match(total_cost), f"total_cost must be a 2 dp money string: {total_cost!r}"

    # Hand calculation: 1.5 × each per-batch quantity at the seeded prices, each line
    # rounded half-up to cents, then summed as already-rounded values (R3):
    # 90 + 54 + 150 + 12 = 306 cents = 1.5 × 2.04.
    cents = sum(
        _expected_line_cost_cents(cost, quantity, unit, CREPE_PLATES, CREPE_BATCH)
        for _, unit, quantity, cost in CREPE_LINES
    )
    assert cents == 306, "the reference costing of this run is 306 cents"
    assert total_cost == format_cents(cents) == "3.06", f"total_cost {total_cost!r}, hand calculation 3.06"

    lines = _line_rows(entry)
    assert len(lines) == len(CREPE_LINES), f"one line per ingredient expected, got {lines!r}"
    assert format_cents(sum(_line_cost_cents(line) for line in lines)) == total_cost, (
        f"total_cost must be the sum of the entry's own line costs: {entry!r}"
    )

    assert _balances(session) == {"Flour": "8.500", "Milk": "3.400", "Butter": "1.700", "Sugar": "0.850"}, (
        f"balances after Scenario B: {_balances(session)!r}"
    )

    logged = _entries(session)
    assert len(logged) == 1, f"exactly one entry after one run, got {logged!r}"
    assert _entry_id(logged[0]) == _entry_id(entry), "the entry the POST returned must be in the log"
    assert logged[0].get("recipe_id", recipe_id) == recipe_id, f"the entry must name its recipe: {logged[0]!r}"
    assert logged[0].get("plates", CREPE_PLATES) == CREPE_PLATES, f"the entry must record the plate count: {logged[0]!r}"
    if created_at := logged[0].get("created_at"):
        assert TIMESTAMP_RE.match(created_at), f"created_at must be ISO-8601 with an offset: {created_at!r}"


def test_scenario_b_deducts_stock_with_movements_that_match_the_booked_lines(session: TestClient):
    """INV-1/INV-6: the movement that left stock is the line the entry booked, credited
    to the cook who logged it, priced at the price in force at log time (INV-5, FR-005)."""
    before = {item["name"]: Decimal(item["quantity"]) for item in _stock(session)}
    entry = _scenario_b(session)
    after = {item["name"]: Decimal(item["quantity"]) for item in _stock(session)}

    movements = _usage_movements(session, entry)
    assert len(movements) == len(CREPE_LINES), f"one movement per booked line, got {movements!r}"

    for name, unit, quantity, cost in CREPE_LINES:
        used = ceil_quantity(to_minor(quantity, unit), CREPE_PLATES, CREPE_BATCH)
        ingredient_id = _ingredient(session, name)["id"]
        rows = [row for row in movements if row["ingredient_id"] == ingredient_id]
        assert len(rows) == 1, f"{name}: exactly one PRODUCTION_USAGE movement expected, got {rows!r}"
        row = rows[0]
        assert row["quantity_signed"] == format_quantity(-used, unit), (
            f"{name}: stock fell by {row['quantity_signed']}, the entry booked {format_quantity(used, unit)} {unit}"
        )
        assert before[name] - after[name] == Decimal(format_quantity(used, unit)), (
            f"{name}: balance {before[name]} -> {after[name]} must equal the booked deduction"
        )
        assert row["unit_cost"] == cost, f"{name}: the movement must snapshot the entry-time price {cost}, got {row['unit_cost']!r}"
        assert row["user"]["login_name"] == DEMO_LOGIN, f"the run must be credited to the cook who logged it: {row['user']!r}"
        _recorded_at(row)
        assert _ledger_total(session, ingredient_id) == after[name], (
            f"{name}: {after[name]} must reconcile with the ledger total {_ledger_total(session, ingredient_id)}"
        )

    booked = {line["ingredient_id"]: line for line in _line_rows(entry)}
    assert set(booked) == {row["ingredient_id"] for row in movements}, (
        f"the entry's lines and its movements must cover the same ingredients: {booked!r} vs {movements!r}"
    )
    for name, unit, quantity, _ in CREPE_LINES:
        line = next((row for row in _line_rows(entry) if row.get("ingredient_id") == _ingredient(session, name)["id"]), None)
        assert line is not None, f"the entry must carry a line for {name}: {entry!r}"
        assert _line_cost_cents(line) >= 0, f"a line cost must be non-negative money: {line!r}"
        _line_quantity_booked(line, unit, ceil_quantity(to_minor(quantity, unit), CREPE_PLATES, CREPE_BATCH))


def test_the_logged_run_pins_the_version_it_was_logged_against(session: TestClient):
    """contracts §Production & reports: "uses recipe's current version; the resulting
    entry pins that version" (FR-007, INV-3, data-model.md: "never repointed")."""
    recipe_id = _recipe_id(session)
    entry = _scenario_b(session)
    pinned = next((entry[key] for key in VERSION_KEYS if isinstance(entry.get(key), int)), None)
    assert pinned is not None, f"the entry must expose the version it pinned: {entry!r}"
    assert pinned > 0, f"a version reference must be positive, got {pinned!r}"

    # The deduction is the version-1 recipe's whatever the reference is spelled as:
    # 30 plates of version 1 took 1.500 kg of flour.
    flour = _ingredient(session, "Flour")
    version_one_flour = ceil_quantity(to_minor("1.000", "kg"), CREPE_PLATES, CREPE_BATCH)
    usage = [row for row in _usage_movements(session, entry) if row["ingredient_id"] == flour["id"]]
    assert [row["quantity_signed"] for row in usage] == [format_quantity(-version_one_flour, "kg")]

    # A later save creates version 2 (FR-007); the logged entry keeps its pin and nothing
    # already logged is recomputed or re-deducted (INV-3, INV-5).
    balances_before = _balances(session)
    movements_before = _movements(session)
    butter = _ingredient(session, "Butter")
    save = session.put(
        f"/api/recipes/{recipe_id}",
        json={
            "plates_per_batch": CREPE_BATCH,
            "selling_price": "3.50",
            "lines": [
                {"ingredient_id": flour["id"], "quantity_per_batch": "2.000"},
                {"ingredient_id": butter["id"], "quantity_per_batch": "0.500"},
            ],
        },
        headers=ORIGIN,
    )
    assert save.status_code == 201, save.text
    assert _balances(session) == balances_before, "saving a new version must not move any stock"
    assert _movements(session) == movements_before, "saving a new version must not rewrite the ledger"

    reloaded = [row for row in _entries(session) if _entry_id(row) == _entry_id(entry)]
    assert len(reloaded) == 1, "the logged entry must still be in the log after a new version"
    reloaded_pin = next((reloaded[0][key] for key in VERSION_KEYS if isinstance(reloaded[0].get(key), int)), None)
    assert reloaded_pin == pinned, f"the entry pinned version {pinned} at log time and must keep it, got {reloaded_pin!r}"

    # The next run uses the version now in force: 2.000 kg flour per 20-plate batch,
    # so 30 plates takes ceil(2.000 × 30 ÷ 20) = 3.000 kg, not the version-1 1.500 kg.
    second = _log(session, recipe_id, CREPE_PLATES)
    assert second.status_code == 201, second.text
    assert Decimal(_balances(session)["Flour"]) == Decimal("8.500") - Decimal("3.000") == Decimal("5.500"), (
        f"the second run must deduct the current version's 3.000 kg of flour, got {_balances(session)['Flour']!r}"
    )
    second_pin = next((second.json()[key] for key in VERSION_KEYS if isinstance(second.json()[key], int)), None)
    assert second_pin is not None and second_pin != pinned, (
        f"the second run was logged against version 2 and must pin its own version, not {pinned!r}: {second.json()!r}"
    )


# --- Scenario C: the refusal names every shortfall and changes nothing ----------


def test_scenario_c_200_plates_is_refused_with_every_shortfall_named(session: TestClient):
    """quickstart §Scenario C: 200 plates needs 10.000 kg of flour against the 8.500 left
    after Scenario B — V-1 blocks the run and names each short ingredient."""
    _scenario_b(session)
    response = _log(session, _recipe_id(session), OVERSHOOT_PLATES)
    error = error_envelope(response, "INSUFFICIENT_STOCK")

    details = [row for row in error["details"] if isinstance(row, dict)]
    assert details, f"the refusal must name each short ingredient, got {error['details']!r}"
    for row in details:
        assert SHORTAGE_KEYS <= set(row), f"shortfall rows are {SHORTAGE_KEYS}, got {set(row)!r}: {row!r}"
        assert QUANTITY_RE.match(str(row["available"])), f"available must be a 3 dp quantity: {row!r}"
        assert QUANTITY_RE.match(str(row["required"])), f"required must be a 3 dp quantity: {row!r}"
        assert Decimal(row["required"]) > Decimal(row["available"]), f"{row['name']}: the shortfall must be real: {row!r}"

    named = {row["name"] for row in details}
    assert named == set(SCENARIO_C_SHORTFALLS), (
        f"every short ingredient must be named, got {named!r} — flour, milk, butter and sugar are all short at 200 plates"
    )
    assert {row["ingredient_id"] for row in details} == {_ingredient(session, name)["id"] for name in SCENARIO_C_SHORTFALLS}, (
        f"the details must identify the ingredients by id: {details!r}"
    )

    flour = next(row for row in details if row["name"] == "Flour")
    assert (flour["required"], flour["available"]) == ("10.000", "8.500"), (
        f"the quickstart states 'needs 10.000, has 8.500' for flour, got {flour!r}"
    )
    for name, (available, required) in SCENARIO_C_SHORTFALLS.items():
        row = next(row for row in details if row["name"] == name)
        assert (row["available"], row["required"]) == (available, required), f"{name}: expected {available} available / {required} needed, got {row!r}"

    # Only short ingredients are listed: an amount the stock can cover is not in the refusal.
    assert len(details) == 4, f"four short ingredients expected, got {len(details)}"


def test_the_refused_run_leaves_balances_history_and_entries_unchanged(session: TestClient):
    """Conformance #3: "a rejected POST /api/production leaves zero observable state
    change" — V-1 is checked before any row is written, so nothing is half-deducted."""
    _scenario_b(session)
    before = _state(session)
    response = _log(session, _recipe_id(session), OVERSHOOT_PLATES)
    error = error_envelope(response, "INSUFFICIENT_STOCK")
    after = _state(session)

    assert after[0] == before[0], f"balances moved on a refused run: {before[0]!r} -> {after[0]!r}"
    assert len(after[1]) == len(before[1]), (
        f"the refusal wrote {len(after[1]) - len(before[1])} movement rows: {error['message']!r}"
    )
    assert after[1] == before[1], "the ledger must be identical after a refusal — no partial deduction"
    assert after[2] == before[2], "no production entry may be created when the run is refused"

    # Repeated refusals are still no-ops, and the block is per-run, not a lock on the recipe.
    assert error_envelope(_log(session, _recipe_id(session), OVERSHOOT_PLATES), "INSUFFICIENT_STOCK")
    assert _state(session) == before, "a second refused attempt must also change nothing"
    assert _log(session, _recipe_id(session), CREPE_PLATES).status_code == 201, (
        "the stock that is available must still be loggable after a refusal"
    )


def test_a_partial_shortfall_blocks_the_whole_run(session: TestClient):
    """V-1: "a ProductionEntry may be created only if, for every line, quantity >= the
    rounded-up requirement" — one short line stops the entry, and only that line is named."""
    butter = _ingredient(session, "Butter")
    milk = _ingredient(session, "Milk")
    recipe_id = _create_recipe(
        session,
        "Butter-heavy crêpes",
        20,
        "3.00",
        [
            {"ingredient_id": butter["id"], "quantity_per_batch": "3.000"},
            {"ingredient_id": milk["id"], "quantity_per_batch": "0.400"},
        ],
    )

    # 10 plates takes 1.500 kg of butter against the 2.000 in stock: it logs.
    first = _log(session, recipe_id, 10)
    assert first.status_code == 201, first.text
    assert _balances(session) == {"Flour": "10.000", "Milk": "3.800", "Butter": "0.500", "Sugar": "1.000"}, (
        f"the logged run left: {_balances(session)!r}"
    )

    # 20 plates needs 3.000 kg of butter, which the shelf no longer has; milk is fine,
    # so the refusal names butter only.
    response = _log(session, recipe_id, 20)
    error = error_envelope(response, "INSUFFICIENT_STOCK")
    details = [row for row in error["details"] if isinstance(row, dict)]
    assert [row["name"] for row in details] == ["Butter"], f"only the short line is reported, got {details!r}"
    assert (details[0]["available"], details[0]["required"]) == ("0.500", "3.000"), f"got {details[0]!r}"
    assert _balances(session) == {"Flour": "10.000", "Milk": "3.800", "Butter": "0.500", "Sugar": "1.000"}, (
        f"a blocked run must leave every balance — milk included — untouched: {_balances(session)!r}"
    )
    assert len(_entries(session)) == 1, "a blocked run creates no production entry"
    usage = [row for row in _movements(session) if row["type"] == "PRODUCTION_USAGE"]
    booked = _line_rows(first.json())
    assert len(usage) == len(booked), (
        f"the refused run wrote no movements: usage rows must be the {len(booked)} booked lines of the logged run, got {len(usage)}"
    )
    assert all(str(row["source_ref"]) == str(_entry_id(first.json())) for row in usage), (
        "every usage movement belongs to the entry that logged it"
    )


# --- Scenario H: the residue is charged, not dropped ---------------------------


def test_scenario_h_one_plate_of_a_three_plate_batch_deducts_33334_mg(session: TestClient):
    """quickstart §Scenario H (INV-6): `ceil(100 000 mg × 1 ÷ 3)` = 33 334 mg, line cost
    `round_half_up(60 × 33 334 ÷ 1 000 000)` = 0.02, and the history records that number."""
    assert FLOUR_RESIDUE == 33_334 and MILK_RESIDUE == 34, (
        "the reference rounding: ceil(100000 ÷ 3) = 33334 mg, ceil(100 ÷ 3) = 34 mL"
    )
    flour = _ingredient(session, "Flour")
    milk = _ingredient(session, "Milk")
    recipe_id = _fractional_recipe(session, flour["id"], milk["id"])

    before = _balances(session)
    response = _log(session, recipe_id, 1)
    assert response.status_code == 201, f"1 plate must log, got {response.status_code}: {response.text}"
    entry = response.json()
    after = _balances(session)

    usage = {row["ingredient_id"]: row for row in _usage_movements(session, entry)}
    assert set(usage) == {flour["id"], milk["id"]}, f"one movement per line: {usage!r}"

    # Milk's minor unit (1 mL) is visible at 3 dp, so the round-up is readable exactly:
    # ceil(0.100 L ÷ 3) = 34 mL, never the truncated 33 mL (conformance #4).
    assert usage[milk["id"]]["quantity_signed"] == format_quantity(-MILK_RESIDUE, "L") == "-0.034", (
        f"milk must be deducted as 34 mL, got {usage[milk['id']]['quantity_signed']!r}"
    )
    assert usage[flour["id"]]["quantity_signed"] == format_quantity(-FLOUR_RESIDUE, "kg") == "-0.033", (
        f"flour must be deducted as 33 334 mg, rendered {format_quantity(-FLOUR_RESIDUE, 'kg')}, "
        f"got {usage[flour['id']]['quantity_signed']!r}"
    )

    assert Decimal(before["Flour"]) - Decimal(after["Flour"]) == Decimal(format_quantity(FLOUR_RESIDUE, "kg")), (
        f"flour {before['Flour']} -> {after['Flour']} must be a drop of 33 334 mg at 3 dp"
    )
    assert Decimal(before["Milk"]) - Decimal(after["Milk"]) == Decimal("0.034"), (
        f"milk {before['Milk']} -> {after['Milk']} must be a drop of exactly 34 mL"
    )

    # Cost follows the rounded-up quantity, never the true third (R3): 2 cents, not 1.
    line = next((row for row in _line_rows(entry) if row.get("ingredient_id") == flour["id"]), _line_rows(entry)[0])
    expected_cents = round_half_up(to_cents("0.60") * FLOUR_RESIDUE, UNIT_SCALE["kg"])
    assert expected_cents == 2, "round_half_up(60 × 33334 ÷ 1000000) = 2 cents"
    assert _line_cost_cents(line) == expected_cents, f"the flour line must cost 0.02, got {_line_cost_cents(line)} cents"
    total = entry.get("total_cost")
    assert isinstance(total, str) and MONEY_RE.match(total), f"total_cost must be money: {total!r}"
    assert Decimal(total) >= Decimal("0.02"), f"the total cannot be cheaper than its own flour line: {total!r}"

    _line_quantity_booked(line, "kg", FLOUR_RESIDUE)

    assert _ledger_total(session, flour["id"]) == Decimal(after["Flour"]), (
        f"flour {after['Flour']} must equal its movement total {_ledger_total(session, flour['id'])} (INV-1)"
    )


def test_scenario_h_charges_the_residue_across_plates_not_a_rounded_down_share(session: TestClient):
    """INV-6, proven where the 3 dp rendering cannot show it.

    A flour line opened at exactly 0.100 kg is drained by two 1-plate logs of a 3-plate
    batch: the round-up books 33 334 mg twice, leaving 33 332 mg — less than one plate's
    share, so the third plate is refused. A truncated 33 333 mg deduction would leave
    33 334 mg and the third log would succeed.
    """
    flour = _open_stock(session, RESIDUE_NAME, FRACTIONAL_FLOUR, "0.60")
    assert _balances(session)[RESIDUE_NAME] == "0.100", "the test line opens at exactly 0.100 kg"
    recipe_id = _create_recipe(
        session,
        "Single-plate batter",
        FRACTIONAL_BATCH,
        "4.00",
        [{"ingredient_id": flour["id"], "quantity_per_batch": FRACTIONAL_FLOUR}],
    )

    assert _log(session, recipe_id, 1).status_code == 201, "first plate of a 3-plate batch must log"
    assert _log(session, recipe_id, 1).status_code == 201, "second plate must log too"

    remaining = _ingredient(session, RESIDUE_NAME)
    assert remaining["quantity"] == "0.033", f"two rounded-up shares leave 33 332 mg, rendered 0.033; got {remaining['quantity']!r}"

    # Each usage row renders as "-0.033", so the ledger's own strings sum to 0.066 and
    # cannot show the 66 668 mg actually taken; only the refusal can.
    usage = [row for row in _movements(session) if row["ingredient_id"] == flour["id"] and row["type"] == "PRODUCTION_USAGE"]
    assert [row["quantity_signed"] for row in usage] == ["-0.033", "-0.033"], f"both plates booked the rounded-up share: {usage!r}"

    third = _log(session, recipe_id, 1)
    error = error_envelope(third, "INSUFFICIENT_STOCK")
    assert _ingredient(session, RESIDUE_NAME) == remaining, "the refused third plate must change nothing"
    short = [row for row in error["details"] if row.get("name") == RESIDUE_NAME]
    assert short, f"the refusal must name the flour: {error['details']!r}"
    assert (short[0]["available"], short[0]["required"]) == ("0.033", "0.033"), (
        f"both figures render 0.033 at 3 dp and the run is still refused, which is the whole point: "
        f"33 332 mg of stock against a rounded-up 33 334 mg requirement. A truncated 33 333 mg "
        f"deduction would have left 33 334 mg and this plate would have logged: {short[0]!r}"
    )
    assert _balances(session)[RESIDUE_NAME] == "0.033"


# --- the guard and the log ------------------------------------------------------


def test_production_requires_a_session_and_refuses_bad_input_without_state_change(session: TestClient):
    """contracts §Auth + FR-013: the endpoint needs a session, and a bad request is a
    400 naming the field — never a silently zero-cost entry."""
    entry = _scenario_b(session)
    expected_balances = _balances(session)

    anonymous = TestClient(create_app())
    refused = anonymous.post("/api/production", json={"recipe_id": 1, "plates": 30}, headers=ORIGIN)
    error_envelope(refused, "UNAUTHORIZED")
    assert _entries(session) == [entry], "an unauthenticated attempt must log nothing"
    assert _balances(session) == expected_balances

    bad_requests = (
        {"recipe_id": 9999, "plates": CREPE_PLATES},  # recipe does not exist
        {"recipe_id": _recipe_id(session), "plates": 0},  # plates must be >= 1
        {"recipe_id": _recipe_id(session), "plates": -5},
    )
    for body in bad_requests:
        response = _log(session, body["recipe_id"], body["plates"])
        code = "NOT_FOUND" if body["recipe_id"] == 9999 else "VALIDATION_ERROR"
        error_envelope(response, code)
    assert anonymous.get("/api/production").status_code != 200, "the log is not readable without a session"

    assert _balances(session) == expected_balances, f"rejected attempts must not move stock: {_balances(session)!r}"
    assert _entries(session) == [entry], "no entry may be created by a rejected request"


def test_the_log_lists_entries_newest_first(session: TestClient):
    """contracts §Production & reports: `GET /api/production` answers newest-first, and
    a `from`/`to` window brackets the run (FR-008)."""
    crepe = _recipe_id(session)
    first = _log(session, crepe, CREPE_PLATES)
    assert first.status_code == 201, first.text
    second = _log(session, crepe, CREPE_PLATES)
    assert second.status_code == 201, second.text

    entries = _entries(session)
    assert len(entries) == 2, f"two logged runs must appear, got {entries!r}"
    assert _entry_id(entries[0]) > _entry_id(entries[1]), "entries must come back newest-first"
    stamps = [entry.get("created_at") for entry in entries]
    if all(isinstance(stamp, str) for stamp in stamps):
        parsed = [datetime.fromisoformat(stamp).astimezone(UTC) for stamp in stamps]
        assert parsed[0] >= parsed[1], f"the newest entry must carry the newest timestamp: {stamps!r}"

    today = date.today()
    window = session.get(
        f"/api/production?from={(today - timedelta(days=1)).isoformat()}&to={(today + timedelta(days=1)).isoformat()}"
    )
    assert window.status_code == 200, window.text
    assert len(window.json()) == 2, "a window bracketing the run must return both entries"
