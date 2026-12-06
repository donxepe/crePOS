"""Contract coverage for production logging (T032; tests first — Principle II).

Pinned at the HTTP boundary against `contracts/http-api.md` §Production & reports,
computed from the same integer primitives the service must use (`app.units.ceil_quantity`,
`round_half_up`, `format_quantity` — research R3), never from a re-derivation:

* `POST /api/production` with `{recipe_id, plates}` answers 201 with the entry's line
  costs and a `total_cost` money string, and the stock it deducts is exactly what the
  entry books (quickstart Scenario B: 30 plates of Crêpe Classique cost **3.06** and
  leave flour 8.500, milk 3.400, butter 1.700, sugar 0.850);
* on a shortage the request is refused **409 `INSUFFICIENT_STOCK`** with one `details`
  row per short ingredient in the contract's shape `{ingredient_id, name, available,
  required}` (contracts §Error format), and only for the ingredients that are short;
* conformance #3 — "a rejected `POST /api/production` leaves zero observable state
  change": balances, movement rows and production entries are identical before and
  after the 409 (V-1 is checked before any row is written);
* conformance #4 / INV-6 — the stored movement quantity is the rounded-up value, so no
  residue is dropped, and it is the same number the entry's line books;
* the contract's "uses recipe's current version; the resulting entry pins that version"
  — the entry identifies the version in force at log time, and saving a new version
  afterwards does not repoint the older entry (INV-3, data-model.md §ProductionEntry:
  "the version in force at log time — never repointed").

RED by design until T034–T036 land: `src/app/api/production.py` does not exist yet, so
every request here currently answers 404 inside the contract envelope. That is the gap
these tests pin; they turn green when the endpoints exist, not by being weakened. Every
assertion is made over HTTP only — no service call — so what a client can observe is
what is guaranteed (Principle III).

Boundary notes, deliberately left open rather than guessed:
* the contract does not enumerate the keys of a production entry. What it names is
  required — `total_cost`, the pinned version, and the entry's own id, which
  data-model.md §ProductionEntry says `StockMovement.source_ref` references — and
  extra keys are tolerated; line costs may sit under any of `line_cost`, `cost` or
  `line_cost_cents`, since only "line costs" is promised;
* "the resulting entry pins that version" is pinned as a version reference on the
  entry. No endpoint exposes a version row id, so a reference carrying a version
  *number* is compared with the version history, and a reference carrying an *id*
  is checked by identity: entries pinned to different versions differ, and the
  older entry keeps its own reference after the recipe moves on (INV-3). Which
  version's quantities were actually deducted is asserted from the movement rows
  themselves, whichever spelling the entry uses;
* a kg quantity is stored in milligrams but rendered at 3 dp, so a 1 mg residue is
  invisible in the string: 33 334 mg and 33 333 mg both render `"0.033"`. Conformance
  #4's exactness is therefore pinned with a litre line, whose minor unit (1 mL) is
  visible at 3 dp: `ceil(0.700 L × 1 ÷ 3) = 234 mL`, rendered `"-0.234"`, never the
  truncated `"-0.233"`. For the kg line the tests assert the rendered deduction equals
  `format_quantity(ceil_quantity(...))` and that the balance still reconciles with the
  movement total (conformance #2), which is all the contract can show.
"""

import re
from collections.abc import Iterator
from datetime import datetime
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

BASE_URL = "http://testserver"  # matches CREPOS_BASE_URL in the fixture
ORIGIN = {"Origin": BASE_URL}
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"

# quickstart Scenario B: 30 plates of the seeded recipe, hand-checked.
CREPE_NAME = "Crêpe Classique"
CREPE_BATCH = 20
CREPE_PLATES = 30
CREPE_LINES = (
    ("Flour", "kg", "1.000", "0.60"),
    ("Milk", "L", "0.400", "0.90"),
    ("Butter", "kg", "0.200", "5.00"),
    ("Sugar", "kg", "0.100", "0.80"),
)
# quickstart Scenario C: 200 plates needs 10.000 kg flour against the 8.500 left after
# Scenario B — every one of the four lines is short.
OVERSHOOT_PLATES = 200

# The INV-6 residue case (quickstart Scenario H): a 3-plate batch. Milk is the line
# whose exact rounded-up quantity is visible at 3 dp; flour is the one whose 1 mg
# residue is not.
FRACTIONAL_NAME = "Third-batch batter"
FRACTIONAL_BATCH = 3

SHORTAGE_KEYS = {"ingredient_id", "name", "available", "required"}
QUANTITY_RE = re.compile(r"^-?\d+\.\d{3}$")
MONEY_RE = re.compile(r"^\d+\.\d{2}$")
TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")


@pytest.fixture()
def db_path(tmp_path) -> Path:
    return tmp_path / "kitchen.db"


@pytest.fixture()
def client(db_path, monkeypatch) -> Iterator[TestClient]:
    """An app over a throwaway database; no state is shared between tests."""
    monkeypatch.setenv("CREPOS_DB", str(db_path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", "production-contract-secret")
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture()
def session(db_path, client) -> TestClient:
    """A logged-in client over the quickstart fixture (four priced ingredients + Crêpe Classique)."""
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    login = client.post(
        "/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN
    )
    assert login.status_code == 200, f"seed-demo account login failed: {login.status_code} {login.text}"
    return client


def assert_error_envelope(response, code: str) -> dict:
    """Every non-2xx body is `{"error": {"code", "message", "details"}}`."""
    status = {
        "VALIDATION_ERROR": 400,
        "MISSING_PRICE": 400,
        "NOT_FOUND": 404,
        "UNAUTHORIZED": 401,
        "INSUFFICIENT_STOCK": 409,
    }[code]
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


def _recipe(session: TestClient, name: str) -> dict:
    response = session.get("/api/recipes")
    assert response.status_code == 200, response.text
    matches = [item for item in response.json() if item.get("name") == name]
    assert matches, f"no recipe named {name!r}"
    return matches[0]


def _ingredient(session: TestClient, name: str) -> dict:
    response = session.get("/api/ingredients?low_stock=all")
    assert response.status_code == 200, response.text
    matches = [item for item in response.json() if item["name"] == name]
    assert matches, f"no ingredient named {name!r}"
    return matches[0]


def _balances(session: TestClient) -> list[dict]:
    """The full stock list, as the contract renders it — state a client can observe."""
    response = session.get("/api/ingredients?low_stock=all")
    assert response.status_code == 200, response.text
    return response.json()


def _movement_rows(session: TestClient) -> list[dict]:
    """Every movement of every ingredient, in the contract's own rendering.

    The row shape contracts §Stock names — `{id, type, quantity_signed, unit_cost,
    user, created_at, source_ref}` — does not repeat the ingredient id, so it is
    attached here from the balance row the history was fetched for: without it there
    is no way to pair a movement with the line that booked it.
    """
    rows: list[dict] = []
    for item in _balances(session):
        history = session.get(f"/api/ingredients/{item['id']}/movements")
        assert history.status_code == 200, history.text
        rows.extend({**row, "ingredient_id": item["id"]} for row in history.json())
    return rows


def _entries(session: TestClient) -> list[dict]:
    response = session.get("/api/production")
    assert response.status_code == 200, response.text
    return response.json()


def _state(session: TestClient) -> tuple[list[dict], int, list[dict]]:
    """(balances, movement count, production entries) — everything conformance #3 observes."""
    return _balances(session), len(_movement_rows(session)), _entries(session)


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


def _save_version(session: TestClient, recipe_id: int, plates_per_batch: int, selling_price: str, lines: list[dict]) -> dict:
    """Append a new version (FR-007: "any save creates a new version")."""
    response = session.put(
        f"/api/recipes/{recipe_id}",
        json={"plates_per_batch": plates_per_batch, "selling_price": selling_price, "lines": lines},
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _versions(session: TestClient, recipe_id: int) -> list[dict]:
    response = session.get(f"/api/recipes/{recipe_id}/versions")
    assert response.status_code == 200, response.text
    return response.json()


def _log(session: TestClient, recipe_id: int, plates: object):
    return session.post("/api/production", json={"recipe_id": recipe_id, "plates": plates}, headers=ORIGIN)


def _entry_id(entry: dict) -> int:
    """The entry's own id — data-model.md §ProductionEntry: it is what
    `StockMovement.source_ref` points at, so a client has to be able to read it."""
    for key in ("id", "entry_id", "production_id"):
        value = entry.get(key)
        if value is not None:
            return value
    raise AssertionError(f"a production entry must identify itself, since its movements reference it: {entry!r}")


def _line_rows(entry: dict) -> list[dict]:
    """The entry's lines; the contract promises "line costs", whatever key carries them."""
    for key in ("lines", "production_lines", "items"):
        value = entry.get(key)
        if isinstance(value, list):
            return value
    raise AssertionError(f"a production entry with line costs must carry its lines: {entry!r}")


def _line_cost_cents(line: dict) -> int:
    """One line's cost, in cents.

    The contract's key name for a line cost is not fixed, but its money rule is:
    "money is a decimal string in the configured currency". A bare integer cents
    field is accepted only where a string would read identically.
    """
    for key in ("line_cost", "cost", "line_cost_cents"):
        value = line.get(key)
        if value is None:
            continue
        if isinstance(value, str):
            assert MONEY_RE.match(value), f"a line cost must be a 2 dp money string, got {value!r} in {line!r}"
            return to_cents(value)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    raise AssertionError(f"every production line must carry its cost: {line!r}")


def _version_reference(entry: dict) -> tuple[str, int]:
    """The version an entry pins, as `("number" | "id", value)`.

    The contract says the entry "pins that version" but never names the key, nor
    whether it carries a version *number* or a version row *id*. No endpoint
    exposes a version row id (`GET /api/recipes/{id}/versions` answers
    `created_at`, `cost_per_batch`, `cost_per_plate` only), so a number can be
    compared with the version history but an id cannot: an id is then compared by
    identity — two entries pinned to the same version must carry the same
    reference, entries pinned to different versions must differ. An entry with no
    version reference at all makes "the resulting entry pins that version"
    unverifiable, so this raises.
    """
    for key in ("version", "version_number"):
        value = entry.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            return "number", value

    nested = entry.get("recipe_version")
    if isinstance(nested, dict):
        number = nested.get("version")
        if isinstance(number, int) and not isinstance(number, bool):
            return "number", number
        for key in ("id", "version_id", "recipe_version_id"):
            value = nested.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                return "id", value

    for key in ("recipe_version_id", "version_id"):
        value = entry.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            return "id", value

    raise AssertionError(f"the entry must expose the version it pinned: {entry!r}")


def _pins_version(session: TestClient, entry: dict, recipe_id: int, number: int) -> tuple[str, int]:
    """The entry pins version `number` of `recipe_id`, whatever key it uses."""
    reference = _version_reference(entry)
    if reference[0] == "number":
        assert reference[1] == number, (
            f"the entry must pin version {number} (the version in force at log time), "
            f"got {reference[1]!r}: {entry!r}"
        )
        versions = [version["version"] for version in _versions(session, recipe_id)]
        assert number in versions, f"version {number} is not in this recipe's history {versions}"
    assert reference[1] > 0, f"a version reference must be a positive identifier, got {reference[1]!r}"
    return reference


def _used_minor(quantity_per_batch: str, unit: str, plates: int, plates_per_batch: int) -> int:
    """INV-6: the share for `plates` plates, rounded UP to the ingredient's minor unit."""
    return ceil_quantity(to_minor(quantity_per_batch, unit), plates, plates_per_batch)


def _expected_line_cost_cents(
    unit_cost: str, quantity_per_batch: str, unit: str, plates: int, plates_per_batch: int
) -> int:
    """Research R3: the rounded-up quantity, priced half-up to whole cents."""
    return round_half_up(to_cents(unit_cost) * _used_minor(quantity_per_batch, unit, plates, plates_per_batch), UNIT_SCALE[unit])


def _usage_movements(session: TestClient, entry: dict) -> list[dict]:
    """The `PRODUCTION_USAGE` movements this entry wrote, found by their source_ref."""
    entry_id = str(_entry_id(entry))
    return [row for row in _movement_rows(session) if row["type"] == "PRODUCTION_USAGE" and str(row["source_ref"]) == entry_id]


# --- the happy path: 201, the deduction, the hand-checked cost -----------------


def test_logging_a_batch_returns_201_with_line_costs_and_total_cost(session: TestClient):
    """Scenario B: 30 plates of Crêpe Classique (1.5 batches) → 201, total 3.06."""
    crepe = _recipe(session, CREPE_NAME)
    response = _log(session, crepe["id"], CREPE_PLATES)
    assert response.status_code == 201, f"201 expected, got {response.status_code}: {response.text}"
    entry = response.json()

    assert isinstance(entry.get("total_cost"), str) and MONEY_RE.match(entry["total_cost"]), (
        f"total_cost must be a 2 dp money string, got {entry.get('total_cost')!r}"
    )
    assert _entry_id(entry) is not None
    assert _recipe(session, CREPE_NAME)["id"] == crepe["id"]
    assert entry.get("recipe_id", crepe["id"]) == crepe["id"], f"the entry must name its recipe: {entry!r}"
    _pins_version(session, entry, crepe["id"], 1)
    created_at = entry.get("created_at")
    if created_at is not None:
        assert TIMESTAMP_RE.match(created_at), f"created_at must be ISO-8601 with an offset: {created_at!r}"

    # Hand calculation (quickstart §Scenario B): 1.5 × each per-batch quantity, priced at
    # the seeded unit costs, summed as already-rounded line values (R3):
    # 90 + 54 + 150 + 12 = 306 cents.
    cents = sum(
        _expected_line_cost_cents(cost, quantity, unit, CREPE_PLATES, CREPE_BATCH) for _, unit, quantity, cost in CREPE_LINES
    )
    assert entry["total_cost"] == format_cents(cents) == "3.06", (
        f"total_cost {entry['total_cost']!r}, hand calculation {format_cents(cents)} (3.06)"
    )
    lines = _line_rows(entry)
    assert len(lines) == len(CREPE_LINES), f"one line per recipe ingredient expected, got {lines!r}"
    assert format_cents(sum(_line_cost_cents(line) for line in lines)) == entry["total_cost"], (
        f"total_cost must be the sum of the line costs the entry reports: {entry!r}"
    )

    balances = {item["name"]: item["quantity"] for item in _balances(session)}
    assert balances == {"Flour": "8.500", "Milk": "3.400", "Butter": "1.700", "Sugar": "0.850"}, (
        f"Scenario B balances after 30 plates: {balances!r}"
    )


def test_the_deduction_is_exactly_what_the_entry_books(session: TestClient):
    """INV-1 / INV-6: each booked line is the movement that left stock."""
    crepe = _recipe(session, CREPE_NAME)
    before = {item["name"]: Decimal(item["quantity"]) for item in _balances(session)}
    entry = _log(session, crepe["id"], CREPE_PLATES).json()
    after = {item["name"]: Decimal(item["quantity"]) for item in _balances(session)}

    movements = _usage_movements(session, entry)
    assert len(movements) == len(CREPE_LINES), f"one movement per booked line, got {movements!r}"
    for name, unit, quantity, _ in CREPE_LINES:
        used = _used_minor(quantity, unit, CREPE_PLATES, CREPE_BATCH)
        ingredient_id = _ingredient(session, name)["id"]
        rows = [row for row in movements if row["ingredient_id"] == ingredient_id]
        assert [row["quantity_signed"] for row in rows] == [format_quantity(-used, unit)], (
            f"{name}: the stored movement must be exactly the booked {format_quantity(used, unit)} {unit}, got {rows!r}"
        )
        assert before[name] - after[name] == Decimal(format_quantity(used, unit)), (
            f"{name}: stock fell by {before[name] - after[name]}, the entry booked {format_quantity(used, unit)}"
        )

    booked = {line["ingredient_id"]: line for line in _line_rows(entry)}
    assert set(booked) == {row["ingredient_id"] for row in movements}, (
        f"the entry's lines and its movements must cover the same ingredients: {booked!r} vs {movements!r}"
    )
    for line in _line_rows(entry):
        assert Decimal(line["line_cost"]) >= 0, f"a line cost must be non-negative money: {line!r}"


# --- conformance #4: the round-up is stored, not truncated --------------------


def test_a_fractional_batch_deducts_the_rounded_up_quantity_exactly(session: TestClient):
    """Scenario H: 1 plate of a 3-plate batch — `ceil` covers the true share."""
    milk = _ingredient(session, "Milk")
    flour = _ingredient(session, "Flour")
    recipe_id = _create_recipe(
        session,
        FRACTIONAL_NAME,
        FRACTIONAL_BATCH,
        "4.00",
        [{"ingredient_id": milk["id"], "quantity_per_batch": "0.700"}, {"ingredient_id": flour["id"], "quantity_per_batch": "0.100"}],
    )

    milk_used = ceil_quantity(to_minor("0.700", "L"), 1, 3)  # 234 mL
    flour_used = ceil_quantity(to_minor("0.100", "kg"), 1, 3)  # 33 334 mg
    assert milk_used == 234 and flour_used == 33_334, "the reference rounding: ceil(700/3)=234 mL, ceil(100000/3)=33334 mg"

    before = {item["id"]: Decimal(item["quantity"]) for item in _balances(session)}
    response = _log(session, recipe_id, 1)
    assert response.status_code == 201, response.text
    entry = response.json()

    signed = {row["ingredient_id"]: row["quantity_signed"] for row in _usage_movements(session, entry)}
    assert signed[milk["id"]] == "-0.234", (
        f"conformance #4: milk must be deducted as ceil(0.700 × 1 ÷ 3) = 234 mL, got {signed[milk['id']]!r} "
        "(the truncated -0.233 drops the residue)"
    )
    assert Decimal(signed[milk["id"]]) * Decimal(UNIT_SCALE["L"]) == Decimal(-milk_used), (
        f"the rendered movement must decode to the stored -{milk_used} mL exactly, got {signed[milk['id']]!r}"
    )
    assert signed[flour["id"]] == format_quantity(-flour_used, "kg") == "-0.033", (
        f"flour must be deducted as 33 334 mg, rendered {format_quantity(-flour_used, 'kg')}: got {signed[flour['id']]!r}"
    )

    after = {item["id"]: Decimal(item["quantity"]) for item in _balances(session)}
    assert after[milk["id"]] == before[milk["id"]] - Decimal("0.234"), (
        f"milk balance {before[milk['id']]} -> {after[milk['id']]}, expected a drop of exactly 0.234 L"
    )
    assert after[flour["id"]] == before[flour["id"]] - Decimal(format_quantity(flour_used, "kg")), (
        f"flour balance {before[flour['id']]} -> {after[flour['id']]} must match the booked 33 334 mg at 3 dp"
    )

    # Cost follows the rounded-up quantity, never the true fraction (R3):
    # 90 × 234 / 1000 = 21.06 -> 21 cents; 60 × 33 334 / 1e6 = 2.00004 -> 2 cents; total 0.23.
    expected_total = round_half_up(90 * milk_used, 1000) + round_half_up(60 * flour_used, 1_000_000)
    assert entry["total_cost"] == format_cents(expected_total) == "0.23", (
        f"total_cost {entry['total_cost']!r}, hand calculation {format_cents(expected_total)}"
    )
    booked = {line["ingredient_id"]: line for line in _line_rows(entry)}
    assert _line_cost_cents(booked[milk["id"]]) == 21, f"the milk line must cost 21 cents: {booked[milk['id']]!r}"
    assert _line_cost_cents(booked[flour["id"]]) == 2, f"the flour line must cost 2 cents: {booked[flour['id']]!r}"


# --- the shortage: 409, the shortfall rows, zero state change ------------------


def test_a_shortage_is_refused_409_with_one_row_per_short_ingredient(session: TestClient):
    """Scenario C: 200 plates needs 10.000 kg flour against the 8.500 left."""
    crepe = _recipe(session, CREPE_NAME)
    _log(session, crepe["id"], CREPE_PLATES)  # leaves 8.500 / 3.400 / 1.700 / 0.850

    error = assert_error_envelope(_log(session, crepe["id"], OVERSHOOT_PLATES), "INSUFFICIENT_STOCK")
    details = error["details"]
    assert details, f"a shortage must report every shortfall: {error!r}"
    for row in details:
        assert isinstance(row, dict) and set(row) == SHORTAGE_KEYS, f"shortfall rows must be exactly {SHORTAGE_KEYS}: got {row!r}"
        assert isinstance(row["ingredient_id"], int), f"ingredient_id must be an int: {row!r}"
        assert isinstance(row["name"], str) and row["name"], f"name must be the ingredient's name: {row!r}"
        assert QUANTITY_RE.match(row["available"]) and QUANTITY_RE.match(row["required"]), (
            f"available/required must be 3 dp quantity strings: {row!r}"
        )
        assert Decimal(row["available"]) < Decimal(row["required"]), f"a reported shortfall must really be short: {row!r}"

    balances = {item["id"]: item for item in _balances(session)}
    expected: dict[int, tuple[str, str, str]] = {}
    for name, unit, quantity, _ in CREPE_LINES:
        ingredient = _ingredient(session, name)
        required = format_quantity(_used_minor(quantity, unit, OVERSHOOT_PLATES, CREPE_BATCH), unit)
        if Decimal(balances[ingredient["id"]]["quantity"]) < Decimal(required):
            expected[ingredient["id"]] = (ingredient["name"], balances[ingredient["id"]]["quantity"], required)

    assert set(expected) == {row["ingredient_id"] for row in details}, (
        f"expected a shortfall row for every short ingredient {sorted(expected)}, got {sorted(row['ingredient_id'] for row in details)}"
    )
    for row in details:
        name, available, required = expected[row["ingredient_id"]]
        assert (row["name"], row["available"], row["required"]) == (name, available, required), (
            f"{name}: contract expects available {available}, required {required}, got {row!r}"
        )

    # The spec's edge case is "each missing item named and its shortfall shown": every
    # short item is named in its own row, and the message must say what was refused.
    assert "product" in error["message"].lower() or "stock" in error["message"].lower(), (
        f"the refusal message must say why production was refused: {error['message']!r}"
    )
    assert len(details) == 4, f"all four lines are short at 200 plates, got {len(details)} rows"
    assert any(row["name"] == "Flour" and row["required"] == "10.000" and row["available"] == "8.500" for row in details), (
        f"the quickstart's flour shortfall 'needs 10.000, has 8.500' must be reported: {details!r}"
    )


def test_a_partial_shortfall_lists_only_the_ingredient_that_is_short(session: TestClient):
    """V-1 blocks the whole entry, but reports only what is actually missing."""
    flour = _ingredient(session, "Flour")
    milk = _ingredient(session, "Milk")
    recipe_id = _create_recipe(
        session,
        "One-plate flatbread",
        3,
        "3.00",
        [{"ingredient_id": flour["id"], "quantity_per_batch": "0.100"}],
    )
    # 150 plates of a 3-plate batch is ceil(100 000 mg x 150 / 3) = 5 000 000 mg: half the
    # seeded 10.000 kg, so this one fits and leaves 5.000 kg on the shelf.
    logged = _log(session, recipe_id, 150)
    assert logged.status_code == 201, logged.text
    assert _ingredient(session, "Flour")["quantity"] == "5.000", "the fitting entry took half the flour"

    movements_before = len(_movement_rows(session))
    entries_before = len(_entries(session))
    error = assert_error_envelope(_log(session, recipe_id, 151), "INSUFFICIENT_STOCK")
    assert len(error["details"]) == 1, f"only flour is short, but the refusal reported {error['details']!r}"
    row = error["details"][0]
    assert row["ingredient_id"] == flour["id"] and row["name"] == "Flour", f"the shortfall must name flour: {row!r}"
    # The exact shortfall is 5 033 334 - 5 000 000 = 33 334 mg; the 3 dp rendering can only
    # show 5.033 against 5.000, which is why conformance #4's exactness is pinned on the
    # litre line in the test above.
    assert row["required"] == format_quantity(ceil_quantity(to_minor("0.100", "kg"), 151, 3), "kg") == "5.033", (
        f"required must be the rounded-up share, got {row['required']!r}"
    )
    assert row["available"] == "5.000", f"available must be the stock on hand, got {row['available']!r}"
    assert _ingredient(session, "Milk")["quantity"] == milk["quantity"], "a refused entry must not touch other stock"
    assert len(_movement_rows(session)) == movements_before, "the refused entry wrote no movement"
    assert len(_entries(session)) == entries_before, "the refused entry created no production entry"


def test_stock_that_is_exactly_enough_is_not_refused(session: TestClient):
    """V-1 reads `quantity >= quantity_used`: a request that empties a balance succeeds."""
    flour = _ingredient(session, "Flour")  # 10.000 kg on the shelf
    recipe_id = _create_recipe(
        session,
        "Batch of a hundred",
        100,
        "5.00",
        [{"ingredient_id": flour["id"], "quantity_per_batch": "1.000"}],
    )
    # 1000 plates is exactly 10 batches of a 100-plate batch: 10.000 kg, the whole shelf.
    assert _log(session, recipe_id, 1000).status_code == 201, "1000 plates uses exactly the 10.000 kg on hand"
    assert _ingredient(session, "Flour")["quantity"] == "0.000", "the balance is now empty"

    error = assert_error_envelope(_log(session, recipe_id, 1), "INSUFFICIENT_STOCK")
    assert error["details"] == [{"ingredient_id": flour["id"], "name": "Flour", "available": "0.000", "required": "0.010"}], (
        f"one plate of a 100-plate batch needs ceil(1 000 000 / 100) = 10 000 mg: {error['details']!r}"
    )


def test_a_refused_production_request_leaves_zero_observable_state_change(session: TestClient):
    """Conformance #3: balances, movement count and entries survive a 409 untouched."""
    crepe = _recipe(session, CREPE_NAME)
    _log(session, crepe["id"], CREPE_PLATES)

    balances_before, movements_before, entries_before = _state(session)
    for plates in (OVERSHOOT_PLATES, OVERSHOOT_PLATES * 2, 100_000_000):
        error = assert_error_envelope(_log(session, crepe["id"], plates), "INSUFFICIENT_STOCK")
        assert any(Decimal(row["required"]) > Decimal(row["available"]) for row in error["details"]), (
            f"the refusal must report the shortfall it refused on: {error['details']!r}"
        )

        balances_after, movements_after, entries_after = _state(session)
        assert balances_after == balances_before, f"a refused entry changed balances: {balances_before} -> {balances_after}"
        assert movements_after == movements_before, f"a refused entry wrote movements: {movements_before} -> {movements_after}"
        assert entries_after == entries_before, f"a refused entry created an entry: {entries_before} -> {entries_after}"
        assert len(balances_after) == len(balances_before) and len(entries_after) == len(entries_before)

    assert all(Decimal(item["quantity"]) >= 0 for item in _balances(session)), "no balance went negative"
    assert sum(_used_minor(quantity, unit, CREPE_PLATES, CREPE_BATCH) for _, unit, quantity, _ in CREPE_LINES) > 0, (
        "sanity: the deduction that was refused is non-zero, so an unchanged state is meaningful"
    )


# --- the entry pins the version it was logged against -------------------------


def test_the_entry_pins_the_current_version_and_is_not_repointed(session: TestClient):
    """Contract §Production: "uses recipe's current version; the resulting entry pins that version"."""
    flour = _ingredient(session, "Flour")
    milk = _ingredient(session, "Milk")
    recipe_id = _create_recipe(
        session,
        FRACTIONAL_NAME,
        FRACTIONAL_BATCH,
        "4.00",
        [{"ingredient_id": flour["id"], "quantity_per_batch": "0.100"}],
    )

    first = _log(session, recipe_id, 1).json()
    first_ref = _pins_version(session, first, recipe_id, 1)

    # A save appends version 2 (FR-007): the recipe's current version moves, the entry does not.
    _save_version(session, recipe_id, FRACTIONAL_BATCH, "4.00", [{"ingredient_id": milk["id"], "quantity_per_batch": "0.300"}])
    assert len(_versions(session, recipe_id)) == 2, "the save appended a version"

    second = _log(session, recipe_id, 1).json()
    second_ref = _pins_version(session, second, recipe_id, 2)
    assert first_ref != second_ref, (
        f"the two entries logged against different versions must pin different versions: {first!r} vs {second!r}"
    )

    # Version 1's quantities are what the first entry deducted, forever (INV-3):
    # 0.100 kg per 3-plate batch -> ceil(100 000 x 1 / 3) = 33 334 mg.
    first_flour = [row for row in _usage_movements(session, first) if row["ingredient_id"] == flour["id"]]
    assert [row["quantity_signed"] for row in first_flour] == ["-0.033"], (
        f"version 1 means 33 334 mg for 1 plate, got {first_flour!r}"
    )
    # Version 2 has milk only: ceil(300 mL x 1 / 3) = 100 mL for 1 plate.
    second_milk = [row for row in _usage_movements(session, second) if row["ingredient_id"] == milk["id"]]
    assert [row["quantity_signed"] for row in second_milk] == ["-0.100"], (
        f"version 2 means ceil(300 x 1 / 3) = 100 mL for 1 plate, got {second_milk!r}"
    )
    assert not [row for row in _usage_movements(session, second) if row["ingredient_id"] == flour["id"]], (
        "version 2 has no flour line: repointing the entry to the new version would have deducted flour"
    )

    entries = _entries(session)
    assert len(entries) == 2, f"two entries expected, got {entries!r}"
    # Newest-first, and the older entry still carries its own version after the recipe moved on.
    assert _version_reference(entries[0]) == second_ref, f"the newest entry must come first: {entries!r}"
    repointed = [entry for entry in entries if _entry_id(entry) == _entry_id(first)]
    assert len(repointed) == 1, f"the first entry must still be in the history: {entries!r}"
    assert _version_reference(repointed[0]) == first_ref, (
        f"the first entry's pinned version is never repointed: {repointed[0]!r}"
    )


def test_an_entry_keeps_the_prices_it_was_logged_at(session: TestClient):
    """INV-5: entry-time snapshots, not today's price."""
    flour = _ingredient(session, "Flour")
    recipe_id = _create_recipe(
        session,
        "Plain crepe",
        1,
        "3.00",
        [{"ingredient_id": flour["id"], "quantity_per_batch": "1.000"}],
    )
    entry = _log(session, recipe_id, 1).json()
    assert entry["total_cost"] == "0.60", f"1 batch of 1.000 kg flour at 0.60/kg is 0.60: got {entry['total_cost']!r}"

    # A receipt is the only way a price moves (FR-014): it appends a price row.
    priced = session.post(
        f"/api/ingredients/{flour['id']}/receipts",
        json={"quantity": "1.000", "unit_cost": "2.00", "supplier": "New mill"},
        headers=ORIGIN,
    )
    assert priced.status_code == 201, priced.text

    logged = [item for item in _entries(session) if _entry_id(item) == _entry_id(entry)]
    assert logged and logged[0]["total_cost"] == "0.60", (
        f"INV-5: the entry keeps its snapshot cost after the price change, got {logged!r}"
    )
    assert _log(session, recipe_id, 1).json()["total_cost"] == "2.00", "a new entry costs the new price"


# --- refusals that touch nothing ----------------------------------------------


def test_production_requests_are_refused_before_any_stock_is_touched(session: TestClient):
    """Bad plate counts, unknown dishes and missing auth are refusals, not deductions."""
    crepe = _recipe(session, CREPE_NAME)
    before = _state(session)

    for plates in (0, -3, "thirty", 1.5, None):
        error = assert_error_envelope(_log(session, crepe["id"], plates), "VALIDATION_ERROR")
        assert all(isinstance(detail, (str, dict)) for detail in error["details"]), (
            f"validation details must be readable: {error!r}"
        )

    assert_error_envelope(_log(session, 99999, 10), "NOT_FOUND")
    assert_error_envelope(
        session.post("/api/production", json={"recipe_id": crepe["id"], "plates": 10, "batch": 2}, headers=ORIGIN),
        "VALIDATION_ERROR",
    )
    assert_error_envelope(session.post("/api/production", json={"recipe_id": crepe["id"], "plates": 10}), "UNAUTHORIZED")
    assert_error_envelope(
        session.post(
            "/api/production",
            json={"recipe_id": crepe["id"], "plates": 10},
            headers={"Origin": "http://evil.example"},
        ),
        "UNAUTHORIZED",
    )

    assert _state(session) == before, "a refused request changed balances, movements or entries"


def test_production_entries_are_returned_newest_first(session: TestClient):
    """contracts §Production & reports: `GET /api/production` answers newest-first."""
    crepe = _recipe(session, CREPE_NAME)
    logged = []
    for plates in (20, 40):
        response = _log(session, crepe["id"], plates)
        assert response.status_code == 201, response.text
        logged.append(response.json())

    entries = _entries(session)
    assert len(entries) == 2, f"two entries expected, got {entries!r}"
    stamps = [entry["created_at"] for entry in entries if entry.get("created_at")]
    if len(stamps) == len(entries):
        ordered = [datetime.fromisoformat(stamp) for stamp in stamps]
        assert ordered == sorted(ordered, reverse=True), f"entries must be newest-first: {stamps!r}"
    assert _entry_id(entries[0]) == _entry_id(logged[-1]), f"the newest entry must be the last one logged: {entries!r}"

# --- the optional link to an order line (5.2): the new field's shapes -----------
#
# `POST /api/production` accepts an optional `order_line_id`: logging against the
# line of an order expands the run with the selected options' ingredient rows
# (design D6). The linked happy path is pinned in `tests/unit/test_production.py`
# — no endpoint exposes modifier option ids to a client yet, so an order line
# selecting an option cannot be built over HTTP alone. What the boundary owes is
# the field's own shapes: an id that names nothing is a 404, a malformed one a
# 400 naming the field, both before any stock is touched.


def test_an_unknown_order_line_is_refused_404_and_stores_nothing(session: TestClient):
    crepe = _recipe(session, CREPE_NAME)["id"]
    before = _state(session)

    response = session.post(
        "/api/production",
        json={"recipe_id": crepe, "plates": 5, "order_line_id": 999},
        headers=ORIGIN,
    )

    error = assert_error_envelope(response, "NOT_FOUND")
    assert "999" in error["message"]
    assert _state(session) == before  # conformance #3: a refusal leaves zero observable state


@pytest.mark.parametrize("bad", ["abc", 0, 1.5, True])
def test_a_malformed_order_line_is_refused_400_naming_the_field(session: TestClient, bad):
    crepe = _recipe(session, CREPE_NAME)["id"]

    response = session.post(
        "/api/production",
        json={"recipe_id": crepe, "plates": 5, "order_line_id": bad},
        headers=ORIGIN,
    )

    error = assert_error_envelope(response, "VALIDATION_ERROR")
    assert "order_line_id" in error["message"]
