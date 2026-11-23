"""Integration coverage for the costing flow (T040; tests first — Principle II).

Quickstart Scenario E and Scenario F, run in order at the HTTP boundary only — no
service call, no SQL — on the state the earlier scenarios left behind, because the
figures E and F read are exactly the ones B and D wrote:

* state: the Scenario B run (30 plates of Crêpe Classique, `total_cost "3.06"`,
  balances flour 8.500 / milk 3.400 / butter 1.700 / sugar 0.850) and the Scenario D
  waste (0.500 kg of butter, "expired" → butter 1.200);
* Scenario E: `POST /api/ingredients/{butter}/prices` with `"5.50"` moves the *current*
  cost of the dish — batch `60 + 36 + 110 + 8 = 214` cents = `"2.14"`, plate
  `round_half_up(214 ÷ 20) = 11` = `"0.11"`, margin `300 − 11 = 289` = `"2.89"` — and
  changes nothing else: `GET /api/production` still reports the Scenario B entry at
  `"3.06"` (INV-5), the price history keeps both rows with the old one intact (INV-2),
  and the recipe's version-1 history is still costed at the price in force at its own
  `created_at` (contracts §Recipes, research R4);
* Scenario F: the same-day summary reads production by dish `"3.06"`, waste value
  `"2.50"` (0.500 kg at the 5.00 snapshot, not at today's 5.50) and ending stock value
  `"15.44"` = flour 8.500 × 0.60 (5.10) + milk 3.400 × 0.90 (3.06) + butter 1.200 × 5.50
  (6.60) + sugar 0.850 × 0.80 (0.68) (FR-012).

The two halves of Scenario F are the whole point of INV-5 and are asserted together:
the waste line is an entry-time snapshot and stays `"2.50"`, while `ending_stock_value`
is "at current prices" and moves by exactly the butter still on the shelf —
`15.44 − 14.84 = 0.60 = 1.200 kg × (5.50 − 5.00)`.

Boundary decisions pinned here rather than guessed:
* the price row is posted with only `unit_cost`, so `effective_from` defaults to now
  (contracts §Prices) — which is what makes the INV-5 and version-history assertions
  meaningful: the new row is strictly newer than the seeded version and the seeded
  movements;
* `movement_totals` are money, unsigned, at entry-time snapshots — the reading pinned in
  T039 — and are checked here against the movement rows themselves, not against a
  number the implementation could legitimately dispute;
* the summary window is the whole UTC day (`from=today&to=today`), inclusive at both
  ends, exactly as quickstart Scenario F asks;
* `waste.quantity_by_item`'s shape is not enumerated by the contract, so a mapping or a
  list of rows is accepted and only the figures are pinned.

Already green on purpose (Principle III): the recipe header's cost keys and the
production entry's snapshots come from T029/T035/T036, so they are asserted first and
pass today. The gap this file pins is the two endpoints that do not exist yet —
`POST/GET /api/ingredients/{id}/prices` (T042) and `GET /api/summaries/period`
(T044/T045) — which currently answer 404 inside the contract envelope. These tests go
green when those land, not by being weakened.
"""

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.cli import seed_demo
from app.main import create_app
from app.units import (
    UNIT_SCALE,
    format_cents,
    round_half_up,
    to_cents,
    to_minor,
)

BASE_URL = "http://testserver"  # TestClient's own host: the Origin the guard accepts
ORIGIN = {"Origin": BASE_URL}
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"

CREPE_NAME = "Crêpe Classique"  # the seeded dish: 20 plates per batch, 3.00 per plate
CREPE_PLATES = 30
CREPE_SELLING_CENTS = 300
NEW_BUTTER_PRICE = "5.50"

# Hand arithmetic, all in integer cents (research R3): each line is rounded to whole
# cents before the batch total is summed, so the batch figure is the sum of the line
# figures a cook can see.
SEED_PRICES = {"Flour": "0.60", "Milk": "0.90", "Butter": "5.00", "Sugar": "0.80"}
OLD_BATCH_CENTS = 60 + 36 + 100 + 8  # 1.000 kg × 0.60, 0.400 L × 0.90, 0.200 kg × 5.00, 0.100 kg × 0.80
NEW_BATCH_CENTS = 60 + 36 + 110 + 8  # only the butter line moves: 0.200 kg × 5.50 = 110
OLD_PLATE_CENTS = round_half_up(OLD_BATCH_CENTS, 20)  # 10.2 -> 10
NEW_PLATE_CENTS = round_half_up(NEW_BATCH_CENTS, 20)  # 10.7 -> 11
BATCH_BEFORE = format_cents(OLD_BATCH_CENTS)
PLATE_BEFORE = format_cents(OLD_PLATE_CENTS)
MARGIN_BEFORE = format_cents(CREPE_SELLING_CENTS - OLD_PLATE_CENTS)
BATCH_AFTER = format_cents(NEW_BATCH_CENTS)
PLATE_AFTER = format_cents(NEW_PLATE_CENTS)
MARGIN_AFTER = format_cents(CREPE_SELLING_CENTS - NEW_PLATE_CENTS)
# Scenario B: 1.5 batches of the seeded recipe at the prices in force then.
ENTRY_COST = format_cents(90 + 54 + 150 + 12)
# Scenario D: 0.500 kg of butter at the price in force when it was thrown away.
WASTE_VALUE = format_cents(round_half_up(to_cents("5.00") * 500_000, UNIT_SCALE["kg"]))
# Scenario F balances (8.500 / 3.400 / 1.200 / 0.850) priced at the row in force now.
ENDING_CENTS = 510 + 306 + 660 + 68
ENDING_IF_BUTTER_STILL_500 = 510 + 306 + 600 + 68
SEED_RECEIPT_CENTS = 600 + 360 + 1000 + 80

PRICE_KEYS = {"unit_cost", "effective_from"}
SUMMARY_KEYS = {"production_cost_by_dish", "waste", "movement_totals", "ending_stock_value"}
DISH_KEYS = {"dish", "plates", "cost"}
WASTE_KEYS = {"quantity_by_item", "total_value"}
TOTAL_KEYS = {"received", "produced", "wasted", "corrected"}
# The contract names the entry's `total_cost` but never the key carrying a line's cost
# or quantity, so the renderer's spelling is not pinned (T032/T033 use the same set).
LINE_KEYS = ("lines", "production_lines", "items")
LINE_COST_KEYS = ("line_cost", "cost", "line_cost_cents")
QUANTITY_RE = re.compile(r"^\d+\.\d{3}$")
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
    monkeypatch.setenv("CREPOS_SECRET_KEY", "costing-flow-only-secret")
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


def _stock(session: TestClient) -> list[dict]:
    response = session.get("/api/ingredients?low_stock=all")
    assert response.status_code == 200, response.text
    return response.json()


def _ingredient(session: TestClient, name: str) -> dict:
    matches = [item for item in _stock(session) if item["name"] == name]
    assert matches, f"no ingredient named {name!r}"
    return matches[0]


def _balances(session: TestClient) -> dict[str, str]:
    return {item["name"]: item["quantity"] for item in _stock(session)}


def _movements(session: TestClient) -> list[dict]:
    """Every movement of every ingredient, tagged with the item it belongs to.

    contracts §Stock's row shape does not repeat the ingredient id, so name and unit are
    attached here from the balance row the history was fetched for.
    """
    rows: list[dict] = []
    for item in _stock(session):
        history = session.get(f"/api/ingredients/{item['id']}/movements")
        assert history.status_code == 200, history.text
        rows.extend({**row, "name": item["name"], "unit": item["unit_of_measure"]} for row in history.json())
    return rows


def _recipe(session: TestClient, name: str = CREPE_NAME) -> dict:
    response = session.get("/api/recipes")
    assert response.status_code == 200, response.text
    matches = [item for item in response.json() if item.get("name") == name]
    assert matches, f"recipe {name!r} missing from {response.json()!r}"
    return matches[0]


def _versions(session: TestClient, recipe_id: int) -> list[dict]:
    response = session.get(f"/api/recipes/{recipe_id}/versions")
    assert response.status_code == 200, response.text
    versions = response.json()
    assert isinstance(versions, list) and versions, f"a recipe must have at least one version: {versions!r}"
    return versions


def _price_rows(session: TestClient, ingredient_id: int) -> list[dict]:
    response = session.get(f"/api/ingredients/{ingredient_id}/prices")
    assert response.status_code == 200, (
        f"GET /api/ingredients/{ingredient_id}/prices -> {response.status_code}: {response.text}"
    )
    rows = response.json()
    assert isinstance(rows, list), f"a price history must be an array, got {rows!r}"
    return rows


def _post_price(session: TestClient, ingredient_id: int, unit_cost: str):
    return session.post(f"/api/ingredients/{ingredient_id}/prices", json={"unit_cost": unit_cost}, headers=ORIGIN)


def _price_now_in_force(session: TestClient, ingredient_id: int) -> str:
    """The unit_cost of the row with the greatest `effective_from` (INV-5)."""
    rows = _price_rows(session, ingredient_id)
    assert rows, f"ingredient {ingredient_id} has no price rows at all: {rows!r}"
    newest = max(rows, key=lambda row: row["effective_from"])
    assert rows[0]["effective_from"] == newest["effective_from"], f"contracts §Prices: the history is newest-first: {rows!r}"
    return newest["unit_cost"]


def _summary(session: TestClient, *, from_date: str, to_date: str) -> dict:
    response = session.get("/api/summaries/period", params={"from": from_date, "to": to_date})
    assert response.status_code == 200, f"GET /api/summaries/period -> {response.status_code}: {response.text}"
    body = response.json()
    assert isinstance(body, dict), f"a period summary must be an object, got {body!r}"
    assert set(body) == SUMMARY_KEYS, f"the payload must carry exactly the contract keys, got {set(body)!r}"
    return body


def _today() -> str:
    """The UTC day the ledger is keyed on; `created_at` is naive UTC (`app.models.utc_now`)."""
    return datetime.now(UTC).date().isoformat()


def _dish_rows(summary: dict) -> dict[str, dict]:
    rows = summary["production_cost_by_dish"]
    assert isinstance(rows, list), f"production_cost_by_dish must be a list, got {rows!r}"
    for row in rows:
        assert isinstance(row, dict) and set(row) == DISH_KEYS, f"dish rows must be exactly {DISH_KEYS}: {row!r}"
        assert MONEY_RE.match(row["cost"]), f"cost must be a 2 dp money string, got {row['cost']!r}"
    return {row["dish"]: row for row in rows}


def _waste_items(waste: dict) -> dict[str, Decimal]:
    """`quantity_by_item` normalised to {item name: quantity}; the shape is unpinned.

    A mapping name→quantity, a mapping name→row, and a list of rows each carrying a
    name and a quantity are all accepted: the figures, not the spelling, are pinned.
    """
    by_item = waste["quantity_by_item"]
    assert isinstance(by_item, (dict, list)), f"quantity_by_item must be a mapping or a list of rows, got {by_item!r}"
    entries = list(by_item.items()) if isinstance(by_item, dict) else [(None, row) for row in by_item]

    items: dict[str, Decimal] = {}
    for key, value in entries:
        if isinstance(value, dict):
            name = value.get("name") or value.get("item") or value.get("ingredient_name") or key
            quantity = value.get("quantity", value.get("quantity_signed"))
        else:
            name, quantity = key, value
        assert name is not None, f"each waste row must name its item: {by_item!r}"
        assert QUANTITY_RE.match(str(quantity)), f"each waste quantity must be a 3 dp string, got {quantity!r} in {by_item!r}"
        items[str(name)] = Decimal(str(quantity))
    assert all(quantity > 0 for quantity in items.values()), f"the waste section lists actual waste, not zeros: {items!r}"
    return items


def _entry_lines(entry: dict) -> list[dict]:
    """The entry's line rows, whichever key the renderer uses (the contract names none)."""
    for key in LINE_KEYS:
        value = entry.get(key)
        if isinstance(value, list):
            return value
    raise AssertionError(f"a production entry must expose its lines to be checked: {entry!r}")


def _line_cost(line: dict) -> str:
    for key in LINE_COST_KEYS:
        if key in line:
            return str(line[key])
    raise AssertionError(f"a production line must carry its cost: {line!r}")


def _line_for(lines: list[dict], name: str) -> dict:
    matches = [line for line in lines if line.get("name") == name or line.get("ingredient_name") == name]
    assert matches, f"the entry must still carry its {name} line: {lines!r}"
    return matches[0]


def _movement_value_cents(row: dict) -> int:
    """One movement's entry-time value in cents, unsigned (research R3)."""
    minor = abs(to_minor(row["quantity_signed"], row["unit"]))
    return round_half_up(to_cents(row["unit_cost"]) * minor, UNIT_SCALE[row["unit"]])


def _stock_value_cents(session: TestClient, prices: dict[str, str]) -> int:
    """Σ round_half_up(price × balance) over every item on the shelf."""
    return sum(
        round_half_up(
            to_cents(prices[item["name"]]) * abs(to_minor(item["quantity"], item["unit_of_measure"])),
            UNIT_SCALE[item["unit_of_measure"]],
        )
        for item in _stock(session)
    )


def _shelf_prices(session: TestClient) -> dict[str, str]:
    """The price in force for every item, read only through the price endpoints."""
    return {item["name"]: _price_now_in_force(session, item["id"]) for item in _stock(session)}


def _run_scenarios_b_and_d(session: TestClient) -> dict:
    """Build the state Scenario E and Scenario F read: the 30-plate run, then the waste."""
    log = session.post(
        "/api/production", json={"recipe_id": _recipe(session)["id"], "plates": CREPE_PLATES}, headers=ORIGIN
    )
    assert log.status_code == 201, f"Scenario B must succeed before Scenario E can read it: {log.status_code} {log.text}"
    entry = log.json()
    assert entry["total_cost"] == ENTRY_COST, f"1.5 batches at the seeded prices is 3.06, got {entry['total_cost']!r}"

    butter = _ingredient(session, "Butter")
    waste = session.post(
        f"/api/ingredients/{butter['id']}/waste",
        json={"quantity": "0.500", "reason": "expired"},
        headers=ORIGIN,
    )
    assert waste.status_code == 201, f"Scenario D's waste must be recorded: {waste.status_code} {waste.text}"
    return entry


def _bump_butter_price(session: TestClient) -> dict:
    """Scenario E's request: butter 5.00 → 5.50, effective now."""
    butter = _ingredient(session, "Butter")
    created = _post_price(session, butter["id"], NEW_BUTTER_PRICE)
    assert created.status_code == 201, (
        f"POST /api/ingredients/{butter['id']}/prices must answer 201, got {created.status_code}: {created.text}"
    )
    return butter


# --- Scenario E: a new price row moves the current cost, nothing else ---------


def test_the_seeded_dish_is_costed_at_the_seeded_prices(session: TestClient):
    """Before any price change: 204 cents per batch, 10 per plate, 290 margin.

    This is the half of Scenario E that already exists (T029); pinning it here makes the
    later failure attributable to the missing `/prices` endpoint, not to the expectation.
    """
    header = _recipe(session)
    assert header["plates_per_batch"] == 20, f"the seeded recipe batches 20 plates: {header!r}"
    assert header["selling_price"] == "3.00", f"the seeded selling price is 3.00/plate: {header!r}"
    assert header["cost_per_batch"] == BATCH_BEFORE, f"60 + 36 + 100 + 8 = 204 cents, got {header['cost_per_batch']!r}"
    assert header["cost_per_plate"] == PLATE_BEFORE, f"round_half_up(204 ÷ 20) = 10 cents, got {header['cost_per_plate']!r}"
    assert header["margin"] == MARGIN_BEFORE, f"300 − 10 = 290 cents, got {header['margin']!r}"
    assert header["cost_per_batch"] != "0.00", "a costed recipe is never reported as free (FR-010)"


def test_a_new_price_row_moves_the_current_batch_cost_plate_cost_and_margin(session: TestClient):
    """Scenario E: butter 5.00 → 5.50 makes the batch 2.14, the plate 0.11, the margin 2.89."""
    _run_scenarios_b_and_d(session)
    _bump_butter_price(session)

    header = _recipe(session)
    assert header["cost_per_batch"] == BATCH_AFTER, f"60 + 36 + 110 + 8 = 214 cents, got {header['cost_per_batch']!r}"
    assert header["cost_per_plate"] == PLATE_AFTER, f"round_half_up(214 ÷ 20) = 11 cents, got {header['cost_per_plate']!r}"
    assert header["margin"] == MARGIN_AFTER, f"300 − 11 = 289 cents, got {header['margin']!r}"
    assert header["selling_price"] == "3.00", "a cost change must not touch the selling price"
    assert Decimal(header["margin"]) == Decimal(header["selling_price"]) - Decimal(header["cost_per_plate"]), (
        f"margin is the selling price minus the plate cost: {header!r}"
    )
    # Only the butter line moved: 0.200 kg at +0.50 is +0.10 per batch.
    assert Decimal(BATCH_AFTER) - Decimal(BATCH_BEFORE) == Decimal("0.10"), "the batch change is exactly the butter"
    assert PLATE_AFTER != PLATE_BEFORE, "a 0.10 change over 20 plates must show up in the plate cost"


def test_the_price_history_is_append_only_and_answers_newest_first(session: TestClient):
    """INV-2: "price rows are append-only, never updated or deleted"."""
    butter = _ingredient(session, "Butter")
    before = _price_rows(session, butter["id"])
    assert len(before) == 1, f"the seeded price is exactly one row, got {before!r}"

    _bump_butter_price(session)

    after = _price_rows(session, butter["id"])
    assert len(after) == 2, f"appending a price must add a row, not replace one: {after!r}"
    for row in after:
        assert set(row) == PRICE_KEYS, f"contracts §Prices rows are exactly {PRICE_KEYS}: {row!r}"
        assert MONEY_RE.match(row["unit_cost"]), f"unit_cost must be a 2 dp money string, got {row['unit_cost']!r}"
        assert TIMESTAMP_RE.match(row["effective_from"]), f"effective_from must be an ISO-8601 time, got {row['effective_from']!r}"
    assert after[0]["unit_cost"] == NEW_BUTTER_PRICE, f"the newest row must come first: {after!r}"
    assert after[1] == before[0], f"the old row must be byte-for-byte intact (INV-2): {after[1]!r} vs {before[0]!r}"

    for name, price in SEED_PRICES.items():
        if name == "Butter":
            continue
        assert _price_now_in_force(session, _ingredient(session, name)["id"]) == price, (
            f"{name}'s price must be untouched by the butter append"
        )


def test_the_price_change_leaves_the_production_entry_at_its_snapshot(session: TestClient):
    """Scenario E's other half: `GET /api/production` still reads 3.06 (INV-5)."""
    entry = _run_scenarios_b_and_d(session)
    lines_before = _entry_lines(entry)
    assert _line_cost(_line_for(lines_before, "Butter")) == "1.50", "0.300 kg booked at 5.00 is 1.50"

    _bump_butter_price(session)

    listed = session.get("/api/production")
    assert listed.status_code == 200, listed.text
    entries = listed.json()
    assert isinstance(entries, list) and len(entries) == 1, f"exactly one entry was logged: {entries!r}"
    logged = entries[0]
    assert logged["total_cost"] == ENTRY_COST, (
        f"the entry must still read 3.06 after the price change, got {logged['total_cost']!r}"
    )
    assert logged["plates"] == CREPE_PLATES, f"the entry still reports 30 plates: {logged!r}"

    lines_after = _entry_lines(logged)
    assert [(_line_cost(line), line) for line in lines_after] == [(_line_cost(line), line) for line in lines_before], (
        "not one line of a past entry moved when the price moved"
    )
    assert _line_cost(_line_for(lines_after, "Butter")) == "1.50", (
        f"the butter line is 0.300 kg at its booked 5.00, not at today's 5.50 (1.65): {lines_after!r}"
    )

    # The ledger rows behind that entry are snapshots too, waste included.
    for row in _movements(session):
        if row["name"] == "Butter":
            assert row["unit_cost"] == "5.00", (
                f"{row['type']} of {row['quantity_signed']} was booked at 5.00, got {row['unit_cost']!r}"
            )
    assert _balances(session) == {"Flour": "8.500", "Milk": "3.400", "Butter": "1.200", "Sugar": "0.850"}
    assert _price_now_in_force(session, _ingredient(session, "Butter")["id"]) == NEW_BUTTER_PRICE


def test_an_older_recipe_version_is_still_costed_at_its_own_created_at(session: TestClient):
    """contracts §Recipes: version history is costed at the price in force then."""
    crepe = _recipe(session)
    history_before = _versions(session, crepe["id"])
    assert history_before[0]["cost_per_batch"] == BATCH_BEFORE, (
        f"version 1 was saved while butter was 5.00: {history_before[0]!r}"
    )

    _bump_butter_price(session)

    history_after = _versions(session, crepe["id"])
    assert history_after[0]["created_at"] == history_before[0]["created_at"], "a price change must not rewrite a version"
    assert history_after[0]["cost_per_batch"] == BATCH_BEFORE, (
        f"version 1 predates the new price, so it still costs 2.04, got {history_after[0]['cost_per_batch']!r}"
    )
    assert history_after[0]["cost_per_plate"] == PLATE_BEFORE
    assert _recipe(session)["cost_per_batch"] == BATCH_AFTER, "the header uses today's price, the history does not"


# --- Scenario F: the same-day period summary ----------------------------------


def test_the_same_day_summary_reports_production_waste_and_stock_value(session: TestClient):
    """Scenario F, in the order the quickstart runs it."""
    _run_scenarios_b_and_d(session)
    _bump_butter_price(session)

    assert _balances(session) == {"Flour": "8.500", "Milk": "3.400", "Butter": "1.200", "Sugar": "0.850"}

    summary = _summary(session, from_date=_today(), to_date=_today())
    dishes = _dish_rows(summary)
    assert list(dishes) == [CREPE_NAME], f"only {CREPE_NAME} was produced today: {list(dishes)!r}"
    assert dishes[CREPE_NAME]["plates"] == CREPE_PLATES, f"30 plates were logged: {dishes[CREPE_NAME]!r}"
    assert dishes[CREPE_NAME]["cost"] == ENTRY_COST, f"the run cost 3.06 at the prices in force then: {dishes[CREPE_NAME]!r}"

    waste = summary["waste"]
    assert set(waste) == WASTE_KEYS, f"waste must be exactly {WASTE_KEYS}: {waste!r}"
    assert waste["total_value"] == WASTE_VALUE, (
        f"0.500 kg wasted at the 5.00 snapshot is 2.50, got {waste['total_value']!r}"
    )
    assert _waste_items(waste) == {"Butter": Decimal("0.500")}, f"only the butter was wasted: {waste['quantity_by_item']!r}"

    assert summary["ending_stock_value"] == format_cents(ENDING_CENTS), (
        f"5.10 + 3.06 + 6.60 + 0.68 = 15.44, got {summary['ending_stock_value']!r}"
    )
    assert _ingredient(session, "Butter")["is_low_stock"] is True, "1.200 kg is below butter's 1.500 minimum (FR-004)"


def test_ending_stock_value_uses_todays_price_while_waste_keeps_the_old_one(session: TestClient):
    """The two halves of INV-5 in one payload: the shelf is priced now, the loss then."""
    _run_scenarios_b_and_d(session)
    _bump_butter_price(session)

    summary = _summary(session, from_date=_today(), to_date=_today())
    now = {name: NEW_BUTTER_PRICE if name == "Butter" else price for name, price in SEED_PRICES.items()}
    then = dict(SEED_PRICES)

    assert Decimal(summary["ending_stock_value"]) == Decimal(format_cents(_stock_value_cents(session, now))), (
        f"ending_stock_value must equal Σ (current price × balance), got {summary['ending_stock_value']!r}"
    )
    assert summary["ending_stock_value"] != format_cents(_stock_value_cents(session, then)), (
        "the shelf value must move with the new butter price, not stay at the receipt price"
    )
    assert Decimal(summary["ending_stock_value"]) - Decimal(format_cents(_stock_value_cents(session, then))) == Decimal(
        "0.60"
    ), f"the only change is 1.200 kg × 0.50 = 0.60: {summary['ending_stock_value']!r}"
    assert summary["waste"]["total_value"] == WASTE_VALUE, "the waste value is an entry-time snapshot"

    # Cross-check against the ledger the client can read, row by row.
    rows = _movements(session)
    wasted = sum(_movement_value_cents(row) for row in rows if row["type"] == "WASTE")
    produced = sum(_movement_value_cents(row) for row in rows if row["type"] == "PRODUCTION_USAGE")
    received = sum(_movement_value_cents(row) for row in rows if row["type"] == "RECEIPT")
    assert wasted == 250, f"the butter thrown away is worth 2.50 at its own snapshot: {wasted} cents"
    assert produced == 306, f"the 30 plates used 3.06 worth of stock: {produced} cents"
    assert received == SEED_RECEIPT_CENTS, f"the opening receipts are booked at 20.40: {received} cents"


def test_movement_totals_are_the_snapshot_values_of_the_window(session: TestClient):
    """received / produced / wasted / corrected, in money, from entry-time costs."""
    _run_scenarios_b_and_d(session)
    _bump_butter_price(session)

    summary = _summary(session, from_date=_today(), to_date=_today())
    totals = summary["movement_totals"]
    assert set(totals) == TOTAL_KEYS, f"movement_totals must be exactly {TOTAL_KEYS}: {totals!r}"
    for key in TOTAL_KEYS:
        assert MONEY_RE.match(str(totals[key])), f"{key} must be a non-negative 2 dp money string, got {totals[key]!r}"

    assert totals["received"] == format_cents(SEED_RECEIPT_CENTS), (
        f"the opening receipts are booked at 6.00 + 3.60 + 10.00 + 0.80 = 20.40, got {totals['received']!r}"
    )
    assert totals["produced"] == ENTRY_COST, f"production totals 3.06, got {totals['produced']!r}"
    assert totals["wasted"] == WASTE_VALUE, f"waste totals 2.50, got {totals['wasted']!r}"
    assert totals["corrected"] == "0.00", f"nothing was corrected today: {totals['corrected']!r}"

    assert Decimal(totals["produced"]) == sum(Decimal(row["cost"]) for row in _dish_rows(summary).values()), (
        "the produced total must be the sum of the dish costs, not a recomputation at today's prices"
    )
    assert totals["wasted"] != totals["produced"], "usage and waste are different buckets (FR-012)"


def test_the_summary_prices_the_shelf_with_the_row_it_reports(session: TestClient):
    """15.44 is not a magic number: it is each balance times the row in force."""
    _run_scenarios_b_and_d(session)
    _bump_butter_price(session)

    current = _shelf_prices(session)
    assert current == {"Flour": "0.60", "Milk": "0.90", "Butter": "5.50", "Sugar": "0.80"}
    assert _summary(session, from_date=_today(), to_date=_today())["ending_stock_value"] == format_cents(
        _stock_value_cents(session, current)
    )
