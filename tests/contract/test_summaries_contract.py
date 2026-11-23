"""Contract coverage for the period summary (T039; tests first — Principle II).

Pinned at the HTTP boundary against `contracts/http-api.md` §Production & reports and
FR-012, using only endpoints the contract already guarantees (`GET /api/ingredients`,
`GET /api/ingredients/{id}/movements`, `GET /api/production`) plus the arithmetic in
`app.units` — never a service call, so what a client sees is what is promised:

* `GET /api/summaries/period?from&to` answers 200 with exactly the four contract keys
  `{production_cost_by_dish, waste, movement_totals, ending_stock_value}`, and the
  sub-shapes it names: dish rows are exactly `{dish, plates, cost}`, `waste` is exactly
  `{quantity_by_item, total_value}`, `movement_totals` is exactly
  `{received, produced, wasted, corrected}` (conformance #1: response shapes are stable);
* money is a 2 dp decimal string and a quantity a 3 dp one (contracts: "the decimal
  string renders the stored minor-unit integer, which is authoritative"), so every
  figure here is re-decodable, never a float;
* INV-5 — "all figures from entry-time snapshots; price changes after `from` do not
  alter the result": the dish rows and the waste section are identical before and after
  a later price row is appended, while `ending_stock_value` (FR-012: "at current
  prices") does move;
* FR-012 with the spec's edge case "Waste vs usage": the butter a run consumed and the
  butter thrown away the same day land in different buckets — the dish's cost is the
  recipe's, the waste section is its own quantity and its own value, and
  `movement_totals.produced` is never `wasted`.

Boundary decisions the contract does not spell out, pinned here rather than guessed:

* **`movement_totals` are entry-time values, in money.** Quantities cannot be summed
  across kg and L, so a quantity total is not well defined, and INV-5's "entry-time
  snapshots" only means something for a value. Each total is therefore
  `Σ round_half_up(unit_cost_cents × |quantity_signed| ÷ UNIT_SCALE)` over the
  movements of that type inside the window — the same integer arithmetic the production
  log uses (research R3). `produced` is consequently the sum of the dish costs, asserted
  as an internal cross-check;
* **a bare date names a whole UTC day, inclusive at both ends** — quickstart Scenario F
  asks for `from=<today-T>&to=<today>` and expects today's activity, so the day cannot
  be cut at midnight. Exclusion is pinned with a whole day (`to=<yesterday>`), never a
  microsecond boundary, so an inclusive-vs-exclusive reading of an exact bound cannot
  change the result;
* **only items actually wasted appear in `waste.quantity_by_item`**: every reported
  quantity is > 0 and matches the `WASTE` rows in the window exactly;
* **`corrected` is unsigned.** A correction's sign says which way the balance moved; the
  summary reports the value of the movements recorded, so a −0.200 kg correction
  contributes 1.00, not −1.00. A signed total would make `movement_totals` a stock delta
  rather than the report FR-012 asks for.

Not pinned, because this payload has no place for it: an unpriced movement
(`price_unknown`; data-model.md says summaries "report these rows as unpriced rather than
as a 0 value"). The contract's summary shape names no unpriced field, so surfacing it is
T046's job on the reports page. Also unpinned: what `ending_stock_value` means for a
window that closed in the past — the contract says only "at current prices".

RED by design (Principle II): `src/app/api/summaries.py` does not exist yet (T044, T045),
so every request here currently answers 404 inside the contract envelope. That is the gap
these tests pin; they turn green when the endpoint exists, not by being weakened.
"""

import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.cli import seed_demo
from app.main import create_app
from app.units import (
    UNIT_SCALE,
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

CREPE_NAME = "Crêpe Classique"  # the seeded dish: 20 plates per batch
CREPE_PLATES = 30
SECOND_DISH = "Single-plate flatbread"  # 1 plate of a 3-plate batch, flour only

# Two losses, on items with different prices, so quantity and value cannot be confused.
WASTE_ROWS = (("Butter", "0.500", "expired"), ("Sugar", "0.200", "spilled"))

SUMMARY_KEYS = {"production_cost_by_dish", "waste", "movement_totals", "ending_stock_value"}
DISH_KEYS = {"dish", "plates", "cost"}
WASTE_KEYS = {"quantity_by_item", "total_value"}
TOTAL_KEYS = {"received", "produced", "wasted", "corrected"}
QUANTITY_RE = re.compile(r"^\d+\.\d{3}$")
MONEY_RE = re.compile(r"^\d+\.\d{2}$")

# Hand calculation at the seeded prices (Flour 0.60/kg, Milk 0.90/L, Butter 5.00/kg,
# Sugar 0.80/kg) and the seeded opening stock (10.000 kg, 4.000 L, 2.000 kg, 1.000 kg).
SEED_RECEIPT_VALUE = "20.40"  # 6.00 + 3.60 + 10.00 + 0.80
CREPE_COST = "3.06"  # Scenario B: 90 + 54 + 150 + 12 cents
FLATBREAD_COST = "0.02"  # ceil(100 000 mg ÷ 3) = 33 334 mg at 0.60/kg = 2.00004 cents
WASTE_VALUE = "2.66"  # 0.500 kg × 5.00 + 0.200 kg × 0.80 = 2.50 + 0.16
ENDING_AFTER_SCENARIO = "14.68"  # 8.500×0.60 + 3.400×0.90 + 1.200×5.00 + 0.650×0.80
NEW_BUTTER_PRICE = "9.00"
ENDING_AFTER_PRICE_CHANGE = "28.48"  # 5.10 + 3.06 + 2.200×9.00 + 0.650×0.80


@pytest.fixture()
def db_path(tmp_path) -> Path:
    return tmp_path / "kitchen.db"


@pytest.fixture()
def client(db_path, monkeypatch) -> Iterator[TestClient]:
    """An app over a throwaway database; no state is shared between tests."""
    monkeypatch.setenv("CREPOS_DB", str(db_path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", "summaries-contract-secret")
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


def assert_error_envelope(response, code: str) -> dict:
    """Every non-2xx body is `{"error": {"code", "message", "details"}}`."""
    status = {"VALIDATION_ERROR": 400, "UNAUTHORIZED": 401, "NOT_FOUND": 404}[code]
    assert response.status_code == status, (
        f"{response.request.method} {response.request.url} returned {response.status_code}, "
        f"contract expects {status} for {code}: {response.text}"
    )
    body = response.json()
    assert isinstance(body, dict) and set(body) == {"error"}, f"body must contain only 'error': {body!r}"
    error = body["error"]
    assert set(error) == {"code", "message", "details"}, f"error envelope keys: {error!r}"
    assert error["code"] == code, f"expected code {code}, got {error['code']!r}"
    assert isinstance(error["message"], str) and error["message"]
    assert isinstance(error["details"], list)
    return error


def _today() -> str:
    """The UTC day the ledger is keyed on — `created_at` is naive UTC (`app.models.utc_now`).

    A bare `from`/`to` names a whole UTC day, so the day a test writes rows into must be
    the UTC day, not the machine's local one; on a UTC−06:00 box those differ after 18:00
    local and the window would then exclude the rows the test just booked.
    """
    return datetime.now(UTC).date().isoformat()


def _yesterday() -> str:
    return (datetime.now(UTC).date() - timedelta(days=1)).isoformat()


def _now_utc() -> str:
    return datetime.now(UTC).isoformat()


def _summary(session: TestClient, *, from_date: str | None = None, to_date: str | None = None) -> dict:
    params: dict[str, str] = {}
    if from_date is not None:
        params["from"] = from_date
    if to_date is not None:
        params["to"] = to_date
    response = session.get("/api/summaries/period", params=params)
    assert response.status_code == 200, f"GET /api/summaries/period -> {response.status_code}: {response.text}"
    body = response.json()
    assert isinstance(body, dict), f"a period summary must be an object, got {body!r}"
    return body


def _stock_items(session: TestClient) -> list[dict]:
    response = session.get("/api/ingredients?low_stock=all")
    assert response.status_code == 200, response.text
    return response.json()


def _ingredient(session: TestClient, name: str) -> dict:
    matches = [item for item in _stock_items(session) if item["name"] == name]
    assert matches, f"no ingredient named {name!r}"
    return matches[0]


def _balances(session: TestClient) -> dict[str, str]:
    return {item["name"]: item["quantity"] for item in _stock_items(session)}


def _all_movements(session: TestClient) -> list[dict]:
    """Every movement of every ingredient, tagged with the item it belongs to.

    contracts §Stock's row shape does not repeat the ingredient id, so name and unit are
    attached here from the balance row the history was fetched for; without them a row
    cannot be attributed to an item.
    """
    rows: list[dict] = []
    for item in _stock_items(session):
        history = session.get(f"/api/ingredients/{item['id']}/movements")
        assert history.status_code == 200, history.text
        rows.extend(
            {**row, "name": item["name"], "unit": item["unit_of_measure"]} for row in history.json()
        )
    return rows


def _in_window(rows: list[dict], from_date: str, to_date: str) -> list[dict]:
    """Rows inside the same whole-day UTC window the summary was asked for.

    `created_at` is rendered ISO-8601 with an offset over a naive-UTC store, so the
    leading 10 characters are the UTC calendar date the window is keyed on.
    """
    return [row for row in rows if from_date <= row["created_at"][:10] <= to_date]


def _movement_value_cents(row: dict) -> int:
    """One movement's entry-time value in cents (research R3), unsigned."""
    minor = abs(to_minor(row["quantity_signed"], row["unit"]))
    return round_half_up(to_cents(row["unit_cost"]) * minor, UNIT_SCALE[row["unit"]])


def _log(session: TestClient, recipe_id: int, plates: int) -> dict:
    response = session.post("/api/production", json={"recipe_id": recipe_id, "plates": plates}, headers=ORIGIN)
    assert response.status_code == 201, response.text
    return response.json()


def _crepe_id(session: TestClient) -> int:
    recipes = session.get("/api/recipes")
    assert recipes.status_code == 200, recipes.text
    matches = [item for item in recipes.json() if item["name"] == CREPE_NAME]
    assert matches, f"the seeded recipe {CREPE_NAME!r} is missing: {recipes.json()!r}"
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
    assert recipe_id is not None, f"a 201 recipe save must identify the recipe: {body!r}"
    return recipe_id


def _run_scenario(session: TestClient) -> None:
    """30 plates of Crêpe Classique, then two waste events (the Scenario F state)."""
    _log(session, _crepe_id(session), CREPE_PLATES)
    for name, quantity, reason in WASTE_ROWS:
        item = _ingredient(session, name)
        response = session.post(
            f"/api/ingredients/{item['id']}/waste", json={"quantity": quantity, "reason": reason}, headers=ORIGIN
        )
        assert response.status_code == 201, response.text


def _waste_items(waste: dict) -> dict[str, Decimal]:
    """`quantity_by_item` normalised to {item name: quantity}.

    The contract names the key but not its shape, so a mapping name→quantity and a list
    of rows each carrying a name and a quantity are both accepted; the figures, not the
    spelling, are what is pinned.
    """
    by_item = waste["quantity_by_item"]
    if isinstance(by_item, dict):
        items: dict[str, Decimal] = {}
        for key, value in by_item.items():
            if isinstance(value, dict):
                name = value.get("name") or str(key)
                quantity = value.get("quantity", value.get("quantity_signed"))
            else:
                name, quantity = str(key), value
            assert QUANTITY_RE.match(str(quantity)), f"each waste quantity must be a 3 dp string, got {quantity!r} in {by_item!r}"
            items[name] = Decimal(str(quantity))
        return items
    if isinstance(by_item, list):
        items = {}
        for row in by_item:
            assert isinstance(row, dict), f"each quantity_by_item row must be an object: {by_item!r}"
            name = row.get("name") or row.get("item") or row.get("ingredient_name")
            quantity = row.get("quantity", row.get("quantity_signed"))
            assert QUANTITY_RE.match(str(quantity)), f"each waste quantity must be a 3 dp string, got {quantity!r} in {by_item!r}"
            items[str(name)] = Decimal(str(quantity))
        return items
    raise AssertionError(f"quantity_by_item must be a mapping or a list of rows, got {by_item!r}")


def _dish_rows(summary: dict) -> dict[str, dict]:
    rows = summary["production_cost_by_dish"]
    assert isinstance(rows, list), f"production_cost_by_dish must be a list, got {rows!r}"
    for row in rows:
        assert isinstance(row, dict) and set(row) == DISH_KEYS, f"dish rows must be exactly {DISH_KEYS}: {row!r}"
        assert isinstance(row["dish"], str) and row["dish"], f"dish must be the dish name: {row!r}"
        assert isinstance(row["plates"], int) and not isinstance(row["plates"], bool), (
            f"plates must be a whole number of plates, got {row['plates']!r}"
        )
        assert row["plates"] > 0, f"a listed dish must have produced plates: {row!r}"
        assert MONEY_RE.match(row["cost"]), f"cost must be a 2 dp money string, got {row['cost']!r}"
    return {row["dish"]: row for row in rows}


# --- the shape: exactly the keys the contract names ----------------------------


def test_the_period_summary_answers_with_exactly_the_contract_keys(session: TestClient):
    """contracts §Production & reports: the four keys, and nothing else."""
    _run_scenario(session)
    summary = _summary(session, from_date=_today(), to_date=_today())
    assert set(summary) == SUMMARY_KEYS, f"the payload must carry exactly the contract keys, got {set(summary)!r}"

    _dish_rows(summary)
    waste = summary["waste"]
    assert set(waste) == WASTE_KEYS, f"waste must be exactly {WASTE_KEYS}: {waste!r}"
    assert MONEY_RE.match(waste["total_value"]), f"total_value must be a 2 dp money string, got {waste['total_value']!r}"
    assert all(quantity > 0 for quantity in _waste_items(waste).values()), (
        f"the waste section lists actual waste, not zeros: {_waste_items(waste)!r}"
    )

    totals = summary["movement_totals"]
    assert set(totals) == TOTAL_KEYS, f"movement_totals must be exactly {TOTAL_KEYS}: {totals!r}"
    for key in TOTAL_KEYS:
        assert MONEY_RE.match(str(totals[key])), f"{key} must be a non-negative 2 dp money string, got {totals[key]!r}"

    assert MONEY_RE.match(str(summary["ending_stock_value"])), (
        f"ending_stock_value must be a 2 dp money string, got {summary['ending_stock_value']!r}"
    )
    assert Decimal(str(summary["ending_stock_value"])) > 0, "the seeded stock is worth something"


def test_a_period_with_no_activity_reports_empty_sections(session: TestClient):
    """A window with no movements has no dishes, no waste and zero totals."""
    _run_scenario(session)
    summary = _summary(session, from_date=_yesterday(), to_date=_yesterday())
    assert summary["production_cost_by_dish"] == [], f"nothing was produced yesterday: {summary['production_cost_by_dish']!r}"
    assert set(summary["waste"]) == WASTE_KEYS
    assert len(_waste_items(summary["waste"])) == 0, f"nothing was wasted yesterday: {summary['waste']!r}"
    assert summary["waste"]["total_value"] == "0.00", f"a waste-free period reports 0.00, got {summary['waste']['total_value']!r}"
    assert all(str(summary["movement_totals"][key]) == "0.00" for key in TOTAL_KEYS), (
        f"no movements in the window means every total is 0.00, got {summary['movement_totals']!r}"
    )
    # `ending_stock_value` is deliberately not pinned for a closed past window: the
    # contract only says "at current prices", not whether the stock is the one at the
    # window's end or the one on the shelf now.


# --- FR-012: production cost per dish, aggregated over the window --------------


def test_two_runs_of_the_same_dish_add_up_to_one_row(session: TestClient):
    """Two logged runs of one dish are one row whose plates and cost are the sums."""
    crepe_id = _crepe_id(session)
    logged = [_log(session, crepe_id, 20), _log(session, crepe_id, 40)]
    summary = _summary(session, from_date=_today(), to_date=_today())
    dishes = _dish_rows(summary)

    assert list(dishes) == [CREPE_NAME], f"only {CREPE_NAME} was produced, got {list(dishes)!r}"
    row = dishes[CREPE_NAME]
    assert row["plates"] == sum(entry["plates"] for entry in logged) == 60, f"plates must add up: {row!r} vs {logged!r}"
    # 1 batch = 2.04, 2 batches = 4.08, at the prices in force when each run was logged.
    assert row["cost"] == "6.12", f"2.04 + 4.08 = 6.12, got {row['cost']!r}"
    assert Decimal(row["cost"]) == sum(Decimal(entry["total_cost"]) for entry in logged), (
        f"the dish row must be the sum of the entries' own costs: {row['cost']!r} vs {[e['total_cost'] for e in logged]!r}"
    )


def test_dishes_are_reported_per_dish_not_merged(session: TestClient):
    """A second dish shows as its own row, with its own plates and cost."""
    flour = _ingredient(session, "Flour")
    flatbread_id = _create_recipe(
        session, SECOND_DISH, 3, "4.00", [{"ingredient_id": flour["id"], "quantity_per_batch": "0.100"}]
    )
    crepe_entry = _log(session, _crepe_id(session), CREPE_PLATES)
    flat_entry = _log(session, flatbread_id, 1)

    summary = _summary(session, from_date=_today(), to_date=_today())
    dishes = _dish_rows(summary)
    assert set(dishes) == {CREPE_NAME, SECOND_DISH}, f"one row per produced dish: {list(dishes)!r}"
    assert dishes[CREPE_NAME]["cost"] == crepe_entry["total_cost"] == CREPE_COST
    assert dishes[SECOND_DISH]["cost"] == flat_entry["total_cost"] == FLATBREAD_COST
    assert dishes[CREPE_NAME]["plates"] == CREPE_PLATES and dishes[SECOND_DISH]["plates"] == 1
    assert Decimal(dishes[CREPE_NAME]["cost"]) != Decimal(dishes[SECOND_DISH]["cost"])


def test_the_summary_counts_only_what_happens_inside_the_window(session: TestClient):
    """The same state read through two windows: today's activity in, yesterday's out."""
    _run_scenario(session)
    today = _summary(session, from_date=_today(), to_date=_today())
    assert list(_dish_rows(today)) == [CREPE_NAME], f"today's production must be reported: {today['production_cost_by_dish']!r}"
    assert today["waste"]["total_value"] == WASTE_VALUE, f"today's waste is 2.66, got {today['waste']['total_value']!r}"
    assert today["movement_totals"]["received"] == SEED_RECEIPT_VALUE, (
        f"the seeded opening stock is a receipt recorded today: got {today['movement_totals']['received']!r}"
    )

    outside = _summary(session, from_date=_yesterday(), to_date=_yesterday())
    assert outside["production_cost_by_dish"] == [], "yesterday's window must not include today's run"
    assert outside["movement_totals"]["wasted"] == "0.00", "yesterday's window must not include today's waste"
    assert outside["movement_totals"]["received"] == "0.00", "no receipt was recorded yesterday"


# --- FR-012: waste is its own quantity and its own value ------------------------


def test_waste_quantity_and_value_reconcile_with_the_ledger(session: TestClient):
    """Every reported waste figure equals the `WASTE` rows the history shows."""
    _run_scenario(session)
    summary = _summary(session, from_date=_today(), to_date=_today())
    rows = _in_window(_all_movements(session), _today(), _today())

    ledger_quantity: dict[str, Decimal] = {}
    ledger_value_cents: dict[str, int] = {}
    units: dict[str, str] = {}
    for row in rows:
        if row["type"] != "WASTE":
            continue
        ledger_quantity[row["name"]] = ledger_quantity.get(row["name"], Decimal(0)) + abs(Decimal(row["quantity_signed"]))
        ledger_value_cents[row["name"]] = ledger_value_cents.get(row["name"], 0) + _movement_value_cents(row)
        units[row["name"]] = row["unit"]

    reported = _waste_items(summary["waste"])
    assert reported == ledger_quantity, f"quantity_by_item must equal the WASTE movements: reported {reported}, ledger {ledger_quantity}"
    for name, quantity in reported.items():
        assert str(quantity) == format_quantity(to_minor(str(quantity), units[name]), units[name]), (
            f"{name} waste must render at 3 dp in its own unit, got {quantity!r}"
        )
    total_cents = sum(ledger_value_cents.values())
    assert summary["waste"]["total_value"] == format_cents(total_cents), (
        f"total_value must be the entry-time value of the waste rows ({ledger_value_cents} cents): {summary['waste']['total_value']!r}"
    )
    assert summary["waste"]["total_value"] == WASTE_VALUE, f"0.500 kg at 5.00 plus 0.200 kg at 0.80 is 2.66: {summary['waste']['total_value']!r}"
    assert set(reported) == {"Butter", "Sugar"}, f"only the wasted items are listed: {reported!r}"


def test_waste_is_never_charged_to_the_dish(session: TestClient):
    """Edge case "Waste vs usage": butter thrown away is not a cost of the crêpes."""
    _run_scenario(session)
    summary = _summary(session, from_date=_today(), to_date=_today())
    dishes = _dish_rows(summary)
    totals = summary["movement_totals"]

    assert dishes[CREPE_NAME]["cost"] == CREPE_COST, (
        f"the dish's cost is the recipe's 3.06, not the recipe plus 2.66 of expired butter: {dishes[CREPE_NAME]!r}"
    )
    assert Decimal(totals["wasted"]) == Decimal(WASTE_VALUE), f"waste is reported as waste: {totals!r}"
    assert Decimal(totals["produced"]) == Decimal(CREPE_COST), (
        f"movement_totals.produced is the value of the PRODUCTION_USAGE movements: got {totals['produced']!r}"
    )
    assert Decimal(totals["wasted"]) != Decimal(totals["produced"]), "waste and usage must never share a figure"

    merged = Decimal(CREPE_COST) + Decimal(WASTE_VALUE)
    reported_figures = {Decimal(str(value)) for value in totals.values()} | {Decimal(row["cost"]) for row in dishes.values()}
    assert merged not in reported_figures, f"nothing merges waste into production cost (5.72): {sorted(reported_figures)}"

    # Butter: 0.200 kg used by the run, 0.500 kg wasted — the waste section shows 0.500.
    butter_waste = _waste_items(summary["waste"])["Butter"]
    assert str(butter_waste) == "0.500", f"only the 0.500 kg thrown away belongs to waste, got {butter_waste!r}"
    assert Decimal(butter_waste) != Decimal("0.700"), "production usage must not be folded into the waste quantity"


def test_a_correction_is_totalled_apart_from_waste_and_usage(session: TestClient):
    """FR-012 "stock movements": the four types are four separate figures."""
    _run_scenario(session)
    butter = _ingredient(session, "Butter")
    up = session.post(
        f"/api/ingredients/{butter['id']}/corrections", json={"delta": "0.500", "reason": "counted shelf"}, headers=ORIGIN
    )
    assert up.status_code == 201, up.text
    down = session.post(
        f"/api/ingredients/{butter['id']}/corrections", json={"delta": "-0.200", "reason": "miscounted"}, headers=ORIGIN
    )
    assert down.status_code == 201, down.text

    summary = _summary(session, from_date=_today(), to_date=_today())
    totals = summary["movement_totals"]
    # Both corrections snapshot the price in force (5.00/kg): 0.500 kg → 2.50, 0.200 kg → 1.00.
    assert totals["corrected"] == "3.50", (
        f"movement_totals.corrected is the unsigned value of the correction movements (2.50 + 1.00): got {totals['corrected']!r}"
    )
    assert totals["wasted"] == WASTE_VALUE and totals["produced"] == CREPE_COST, (
        f"a correction must not move the waste or usage totals: {totals!r}"
    )
    assert totals["received"] == SEED_RECEIPT_VALUE, "no extra receipt was recorded in this run"
    assert set(summary["waste"]) == WASTE_KEYS and _waste_items(summary["waste"])["Butter"] == Decimal("0.500"), (
        f"the corrections are not counted as waste: {summary['waste']!r}"
    )


# --- INV-5: a later price change cannot rewrite the period ----------------------


def test_a_price_change_after_from_does_not_alter_the_period(session: TestClient):
    """INV-5: dish costs and waste value are snapshots; only ending stock re-prices."""
    _run_scenario(session)
    before = _summary(session, from_date=_today(), to_date=_today())

    butter = _ingredient(session, "Butter")
    receipt = session.post(
        f"/api/ingredients/{butter['id']}/receipts",
        json={"quantity": "1.000", "unit_cost": NEW_BUTTER_PRICE, "supplier": "New mill"},
        headers=ORIGIN,
    )
    assert receipt.status_code == 201, receipt.text

    after = _summary(session, from_date=_today(), to_date=_today())
    assert after["production_cost_by_dish"] == before["production_cost_by_dish"], (
        f"INV-5: a new butter price must not reprice a dish already logged: "
        f"{before['production_cost_by_dish']} -> {after['production_cost_by_dish']}"
    )
    assert after["waste"] == before["waste"], f"INV-5: the waste section is a snapshot, got {before['waste']} -> {after['waste']}"
    assert after["waste"]["total_value"] == WASTE_VALUE, (
        f"the 0.500 kg wasted while butter cost 5.00 stays 2.50; at 9.00/kg it would read 4.50: {after['waste']['total_value']!r}"
    )
    for key in ("produced", "wasted", "corrected"):
        assert after["movement_totals"][key] == before["movement_totals"][key], (
            f"INV-5: {key} must not move when a price row is appended later: "
            f"{before['movement_totals'][key]} -> {after['movement_totals'][key]}"
        )
    assert after["ending_stock_value"] != before["ending_stock_value"], (
        "FR-012 prices the ending stock at current prices, so the appended price must show up here"
    )


def test_ending_stock_value_is_the_balance_at_the_price_in_force(session: TestClient):
    """FR-012 "ending stock value at current prices", hand-checked against the balances."""
    _run_scenario(session)
    summary = _summary(session, from_date=_today(), to_date=_today())
    assert summary["ending_stock_value"] == ENDING_AFTER_SCENARIO, (
        f"8.500×0.60 + 3.400×0.90 + 1.200×5.00 + 0.650×0.80 = {ENDING_AFTER_SCENARIO}, "
        f"got {summary['ending_stock_value']!r}"
    )

    butter = _ingredient(session, "Butter")
    session.post(
        f"/api/ingredients/{butter['id']}/receipts",
        json={"quantity": "1.000", "unit_cost": NEW_BUTTER_PRICE, "supplier": "New mill"},
        headers=ORIGIN,
    )
    balances = _balances(session)
    assert balances["Butter"] == "2.200", f"the receipt added 1.000 kg to the 1.200 kg left: {balances!r}"
    repriced = _summary(session, from_date=_today(), to_date=_today())
    assert repriced["ending_stock_value"] == ENDING_AFTER_PRICE_CHANGE, (
        f"5.10 + 3.06 + 20.70 + 0.52 = {ENDING_AFTER_PRICE_CHANGE}, got {repriced['ending_stock_value']!r}"
    )
    assert repriced["production_cost_by_dish"] == summary["production_cost_by_dish"], (
        "the dish rows are snapshots and must not move with the stock or the price"
    )


# --- refusals at the boundary ---------------------------------------------------


def test_the_summary_requires_a_session(session: TestClient):
    """contracts §Auth: every endpoint but login requires a valid session."""
    anonymous = TestClient(create_app())
    assert_error_envelope(anonymous.get("/api/summaries/period?from=2026-01-01&to=2026-12-31"), "UNAUTHORIZED")


def test_an_unreadable_window_is_refused_with_the_error_envelope(session: TestClient):
    """A mistyped bound is a 400 envelope, not a 500 and not a silently open period."""
    for bound in ("not-a-date", "2026-13-01", "Nov 2026"):
        error = assert_error_envelope(session.get("/api/summaries/period", params={"from": bound}), "VALIDATION_ERROR")
        assert any(bound in str(detail) or "from" in str(detail) for detail in error["details"]), (
            f"the refusal must name what is wrong with the window: {error!r}"
        )
