"""Integration coverage for the reports page (T046; FR-012, SC-005, SC-004; INV-5; data-model `price_unknown`).

Everything is asserted at the HTTP boundary. What the page can be held to is three
things:

* the figures are the ledger's, not the template's. The dish table is the row list
  `GET /api/recipes` returns and every window figure is the payload
  `GET /api/summaries/period` returns for the same bounds (SC-002) — a screen that
  added its own arithmetic is a screen that can "quietly differ";
* the window picker actually selects rows (SC-005). A window that ends before the
  first entry prints nothing while the unbounded page prints the whole ledger, and the
  quick presets are the UTC whole-day bounds `api/parsing.py::parse_window_bound` accepts;
* an unpriced row is printed as unpriced (data-model.md: "summaries report these rows
  as unpriced rather than as a 0 value"). A waste row, a shelf row and the movement
  list name the item, its quantity and the moment it was booked; no cell on such a row
  prints `0.00`, and the totals exclude it;
* the window picker stays a plain GET form (`form.window[method=get][action=/reports]`)
  with `from`/`to` `type=date` inputs that echo the bounds just read, and the page
  names the window it read in words (SC-005). The T017 rewrite may restyle it; the
  picker, its echoed bounds and the stated bounds are the contract it keeps — as is the
  negative-margin cell's exact text, which no label may be appended inside (R10).

Isolation (Principle III): every test gets its own database in `tmp_path`.
"""

import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import TypedDict

import pytest
from fastapi.testclient import TestClient

from app.cli import seed_demo
from app.main import create_app

BASE_URL = "http://testserver"  # TestClient's own host: the Origin the guard accepts
ORIGIN = {"Origin": BASE_URL}
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"
CREPE_NAME = "Crêpe Classique"
SALT_NAME = "Sea salt"
LOSING_DISH = "Dish that loses money"
# quickstart Scenario E/F against the seeded fixture: 30 plates of the 20-plate recipe,
# 0.500 kg of butter wasted, then butter's price raised to 5.50/kg.
SCENARIO_B_TOTAL = "3.06"
WASTED_BUTTER = "2.50"  # butter wasted while its price row still said 5.00/kg (INV-5)
SCENARIO_F_STOCK_VALUE = "15.44"
# seeded flour is 0.60/kg, so 1.000 kg per batch is 60 cents: 30 cents a plate.
FLOUR_BATCH_COST = "0.60"
FLOUR_PLATE_COST = "0.30"
# salt is recorded in kg (the only units the kitchen supports are L, kg, pieces)
SALT_ADDED = "0.500"
SALT_WASTE = "0.200"
SALT_ON_SHELF = "0.300"

DISH_ROW_RE = re.compile(r'<tr class="dish-row" data-recipe-id="(\d+)">(.*?)</tr>', re.DOTALL)
# Attribute-order agnostic: the rewrite adds presentation-only `data-label` to
# cells (contracts/pages.md §4, research R5).
CELL_RE = re.compile(r'<td[^>]*class="[^"]*"[^>]*>(.*?)</td>', re.DOTALL)
PRODUCTION_ROW_RE = re.compile(r'<tr class="production-row" data-dish="([^"]+)">(.*?)</tr>', re.DOTALL)
WASTE_ROW_RE = re.compile(r'<tr class="waste-row" data-item="([^"]+)">(.*?)</tr>', re.DOTALL)
TOTAL_RE = re.compile(r'<div class="figure" data-type="(\w+)">\s*<span>.*?</span>\s*<strong>(.*?)</strong>', re.DOTALL)
STOCK_ROW_RE = re.compile(r'<tr class="stock-value-row" data-item="([^"]+)">(.*?)</tr>', re.DOTALL)
PRESET_RE = re.compile(r'<a href="/reports\?from=([^"&]*)(&amp;to=([^"&]*))?">([^<]+)</a>')
MONEY_CELL_RE = re.compile(r"-?\d+\.\d{2} EUR")
UNPRICED_BADGE_RE = re.compile(r'<span class="badge unpriced">(.*?)</span>')
FORM_TAG_RE = re.compile(r"<form[^>]*>")
INPUT_TAG_RE = re.compile(r"<input[^>]*>")
UNPRICED_SPAN_RE = re.compile(
    r'<span class="movement-type">(\w+)</span>\s*<span class="movement-quantity">([^<]+)</span>\s*'
    r'<span class="movement-item">([^<]+)</span>',
    re.DOTALL,
)
# `app.times.format_timestamp` renders the stored naive UTC with an explicit offset,
# the same string the stock page's `<time>` element carries.
TIME_RE = re.compile(
    r'<time class="movement-time">(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2}))</time>'
)


class Row(TypedDict):
    cells: list[str]
    money: list[str]
    badges: list[str]


def _cells(body: str) -> list[str]:
    """Each `<td>`'s text, whitespace collapsed."""
    return [re.sub(r"\s+", " ", cell).strip() for cell in CELL_RE.findall(body)]


def _attrs(tag: str) -> dict[str, str]:
    """Every `name="value"` pair on an opening tag, attribute order agnostic (R5)."""
    return dict(re.findall(r'([A-Za-z-]+)="([^"]*)"', tag))


def _row(body: str) -> Row:
    cells = _cells(body)
    return {
        "cells": cells,
        "money": [cell for cell in cells if MONEY_CELL_RE.fullmatch(cell)],
        "badges": UNPRICED_BADGE_RE.findall(body),
    }


@pytest.fixture()
def db_path(tmp_path) -> Path:
    return tmp_path / "kitchen.db"


@pytest.fixture()
def client(db_path, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setenv("CREPOS_DB", str(db_path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", "reports-ui-only-secret")
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture()
def session(db_path, client) -> TestClient:
    """A logged-in client over the quickstart fixture (Crêpe Classique at version 1)."""
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    login = client.post(
        "/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN
    )
    assert login.status_code == 200, f"seed-demo account login failed: {login.status_code} {login.text}"
    return client


def _report(session: TestClient, *, from_date: str | None = None, to_date: str | None = None) -> str:
    params: dict[str, str] = {}
    if from_date is not None:
        params["from"] = from_date
    if to_date is not None:
        params["to"] = to_date
    response = session.get("/reports", params=params)
    assert response.status_code == 200, response.text
    return response.text


def _ingredient_id(session: TestClient, name: str) -> int:
    return next(item["id"] for item in session.get("/api/ingredients?low_stock=all").json() if item["name"] == name)


def _run_scenario(session: TestClient) -> None:
    """Scenario E/F: log 30 plates, waste 0.500 kg of butter, then raise butter's price."""
    crepe_id = next(dish["id"] for dish in session.get("/api/recipes").json() if dish["name"] == CREPE_NAME)
    run = session.post("/api/production", json={"recipe_id": crepe_id, "plates": 30}, headers=ORIGIN)
    assert run.status_code == 201, run.text
    butter_id = _ingredient_id(session, "Butter")
    waste = session.post(
        f"/api/ingredients/{butter_id}/waste",
        json={"quantity": "0.500", "reason": "butter burned"},
        headers=ORIGIN,
    )
    assert waste.status_code == 201, waste.text
    price = session.post(f"/api/ingredients/{butter_id}/prices", json={"unit_cost": "5.50"}, headers=ORIGIN)
    assert price.status_code == 201, price.text


def _add_unpriced_salt(session: TestClient) -> int:
    """An ingredient nobody ever bought: 500 g on the shelf, 200 g wasted, no price row."""
    created = session.post(
        "/api/ingredients",
        json={"name": SALT_NAME, "unit_of_measure": "kg", "min_stock_quantity": "0.000"},
        headers=ORIGIN,
    )
    assert created.status_code == 201, created.text
    salt_id = created.json()["id"]
    correction = session.post(
        f"/api/ingredients/{salt_id}/corrections",
        json={"delta": SALT_ADDED, "reason": "counted the jar again"},
        headers=ORIGIN,
    )
    assert correction.status_code == 201, correction.text
    waste = session.post(
        f"/api/ingredients/{salt_id}/waste", json={"quantity": SALT_WASTE, "reason": "spilled"}, headers=ORIGIN
    )
    assert waste.status_code == 201, waste.text
    return salt_id


def _add_losing_dish(session: TestClient) -> int:
    """A dish sold below its own ingredient cost (FR-011's "negative is reported as such")."""
    created = session.post(
        "/api/recipes",
        json={
            "name": LOSING_DISH,
            "plates_per_batch": 2,
            "selling_price": "0.10",
            "lines": [{"ingredient_id": _ingredient_id(session, "Flour"), "quantity_per_batch": "1.000"}],
        },
        headers=ORIGIN,
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


# --- the page and its access (Principle III, SC-002) ---

def test_the_reports_page_is_not_public(client: TestClient):
    response = client.get("/reports")
    assert response.status_code == 401, response.text
    assert response.json()["error"]["code"] == "UNAUTHORIZED", response.text


def test_the_dish_table_is_the_recipe_api_row_list(session: TestClient):
    """Same rows, same numbers: the page prints `GET /api/recipes` verbatim (SC-002)."""
    page = _report(session)
    api_rows = {dish["id"]: dish for dish in session.get("/api/recipes").json()}
    page_rows = {int(recipe_id): _row(body) for recipe_id, body in DISH_ROW_RE.findall(page)}

    assert set(page_rows) == set(api_rows), f"the table lists a different dish set than the API: {sorted(page_rows)}"
    for recipe_id, row in page_rows.items():
        dish = api_rows[recipe_id]
        assert row["money"] == [
            f"{dish['selling_price']} EUR",
            f"{dish['cost_per_batch']} EUR",
            f"{dish['cost_per_plate']} EUR",
            f"{dish['margin']} EUR",
        ], f"dish {dish['name']!r} prints {row['cells']!r}, not the API's costs"
        assert row["cells"][1] == str(dish["plates_per_batch"]), f"dish {dish['name']!r} shows the wrong batch size"
        assert CREPE_NAME in page, "the seeded dish is on the report"


def test_a_negative_margin_is_printed_as_negative(session: TestClient):
    """FR-011: a dish that loses money per plate is shown as a loss, not floored to 0.00.

    The money cells are compared by exact text (R10): appending a label inside a cell
    would break this assertion, so the negative cue stays the leading `-` plus the
    `negative` class, never extra words in the cell.
    """
    _add_losing_dish(session)
    page = _report(session)
    body = next(b for _, b in DISH_ROW_RE.findall(page) if LOSING_DISH in b)
    row = _row(body)
    assert row["money"] == [
        "0.10 EUR",
        f"{FLOUR_BATCH_COST} EUR",
        f"{FLOUR_PLATE_COST} EUR",
        "-0.20 EUR",
    ], row["cells"]
    assert re.search(r'<td[^>]*class="[^"]*negative[^"]*"[^>]*>', body), f"a negative margin is not marked: {body!r}"
    assert "0.00 EUR" not in row["money"], "a loss was printed as zero"


# --- the window (SC-005, INV-5) ---

def test_the_window_figures_are_the_summary_endpoint_payload(session: TestClient):
    _run_scenario(session)
    today = datetime.now(UTC).date().isoformat()
    page = _report(session, from_date=today, to_date=today)
    payload = session.get("/api/summaries/period", params={"from": today, "to": today}).json()

    production = {dish: _row(body) for dish, body in PRODUCTION_ROW_RE.findall(page)}
    assert list(production) == [CREPE_NAME], sorted(production)
    assert production[CREPE_NAME]["cells"][1] == "30", "the plate count printed is the logged count"
    assert production[CREPE_NAME]["money"] == [f"{SCENARIO_B_TOTAL} EUR"], production[CREPE_NAME]

    waste = {item: _row(body) for item, body in WASTE_ROW_RE.findall(page)}
    assert list(waste) == ["Butter"], sorted(waste)
    assert waste["Butter"]["money"] == [f"{WASTED_BUTTER} EUR"], waste["Butter"]

    totals = {key: value for key, value in TOTAL_RE.findall(page)}
    assert totals == {key: f"{value} EUR" for key, value in payload["movement_totals"].items()}, totals
    assert payload["movement_totals"]["produced"] == SCENARIO_B_TOTAL, "the produced total is the run's snapshot cost"
    assert payload["ending_stock_value"] == SCENARIO_F_STOCK_VALUE, payload["ending_stock_value"]
    assert f"{SCENARIO_F_STOCK_VALUE} EUR" in page, "the shelf total on the page is the endpoint's figure"


def test_the_window_excludes_rows_outside_it(session: TestClient):
    """SC-005: one ledger read over two windows prints two different reports."""
    _run_scenario(session)
    yesterday = (datetime.now(UTC).date() - timedelta(days=1)).isoformat()

    empty = _report(session, from_date=yesterday, to_date=yesterday)
    assert PRODUCTION_ROW_RE.findall(empty) == [], "a window with no runs still lists a run"
    assert "Nothing was produced in this window." in empty
    assert "No waste was recorded in this window." in empty
    assert {key: value for key, value in TOTAL_RE.findall(empty)} == {
        "received": "0.00 EUR",
        "produced": "0.00 EUR",
        "wasted": "0.00 EUR",
        "corrected": "0.00 EUR",
    }

    whole = _report(session)
    assert {dish for dish, _ in PRODUCTION_ROW_RE.findall(whole)} == {CREPE_NAME}
    assert "the whole ledger" in whole, "no bounds means the whole ledger, and the page says so"


def test_the_quick_presets_are_the_shared_whole_day_bounds(session: TestClient):
    """SC-005's 30-day report is one click, and its bounds are the parser's own."""
    _run_scenario(session)
    page = _report(session)
    links = {label: (from_date, to_date or "") for from_date, _group, to_date, label in PRESET_RE.findall(page)}
    assert set(links) == {"Last 7 days", "Last 30 days", "Whole ledger"}, links
    today = datetime.now(UTC).date()
    assert links["Whole ledger"] == ("", ""), "the whole-ledger preset sends no bounds"
    assert links["Last 30 days"] == ((today - timedelta(days=29)).isoformat(), today.isoformat())
    assert links["Last 7 days"] == ((today - timedelta(days=6)).isoformat(), today.isoformat())

    for from_date, to_date in links.values():
        rendered = _report(session, from_date=from_date, to_date=to_date)
        api = session.get("/api/summaries/period", params={"from": from_date, "to": to_date}).json()
        page_totals = {key: value for key, value in TOTAL_RE.findall(rendered)}
        assert page_totals == {key: f"{value} EUR" for key, value in api["movement_totals"].items()}, (from_date, to_date)
        assert len(PRODUCTION_ROW_RE.findall(rendered)) == 1, f"the {from_date}..{to_date} window lost the run"


def test_the_window_picker_is_a_get_form_that_echoes_its_bounds(session: TestClient):
    """SC-005: the picker is a plain GET form; the bounds typed are the bounds sent.

    `form.window[method=get][action=/reports]` and the two `type=date` inputs named
    `from`/`to` are the markup contract (contracts/pages.md §4); the rewrite may
    restyle the picker but must keep it, and it must show the cook the bounds the
    page just read.
    """
    page = _report(session, from_date="2026-11-01", to_date="2026-11-10")
    forms = [_attrs(tag) for tag in FORM_TAG_RE.findall(page)]
    picker = [form for form in forms if form.get("class") == "window"]
    assert len(picker) == 1, f"expected one window form, found {forms!r}"
    assert picker[0].get("method") == "get", picker[0]
    assert picker[0].get("action") == "/reports", picker[0]

    date_inputs = [_attrs(tag) for tag in INPUT_TAG_RE.findall(page) if _attrs(tag).get("type") == "date"]
    assert sorted(attrs["name"] for attrs in date_inputs) == ["from", "to"], date_inputs
    echoed = {attrs["name"]: attrs.get("value", "") for attrs in date_inputs}
    assert echoed == {"from": "2026-11-01", "to": "2026-11-10"}, (
        f"the form does not echo the bounds it just read: {echoed}"
    )


def test_the_page_names_the_window_it_read(session: TestClient):
    """The cook must be able to tell which window a report covers (SC-005).

    `window_label` is route-side (`src/app/ui/reports.py`, untouched by T017), so the
    wording is pinned exactly: both bounds, one bound, or the whole ledger.
    """
    assert "2026-11-01 to 2026-11-10" in _report(session, from_date="2026-11-01", to_date="2026-11-10")
    assert "from 2026-11-01 onward" in _report(session, from_date="2026-11-01")
    assert "up to 2026-11-10" in _report(session, to_date="2026-11-10")
    assert "the whole ledger" in _report(session)


def test_an_unreadable_bound_is_a_400_naming_the_field(session: TestClient):
    response = session.get("/reports?to=banana")
    assert response.status_code == 400, response.text
    envelope = response.json()["error"]
    assert envelope["code"] == "VALIDATION_ERROR", envelope
    assert "to" in envelope["message"], envelope["message"]
    assert "banana" in envelope["message"], envelope["message"]


# --- unpriced rows (data-model.md: `price_unknown`) ---

def test_an_unpriced_waste_row_is_unpriced_not_zero(session: TestClient):
    """The row a summary cannot price is named with its quantity and adds nothing to the total."""
    _run_scenario(session)
    salt_id = _add_unpriced_salt(session)
    page = _report(session)
    payload = session.get("/api/summaries/period").json()

    waste = {item: _row(body) for item, body in WASTE_ROW_RE.findall(page)}
    assert sorted(waste) == ["Butter", SALT_NAME], sorted(waste)
    assert waste[SALT_NAME]["badges"] == ["unpriced"], waste[SALT_NAME]
    assert SALT_WASTE in waste[SALT_NAME]["cells"][1], "the quantity wasted is real even when the price is not"
    assert "0.00" not in "".join(waste[SALT_NAME]["cells"]), f"an unpriced item printed as a value: {waste[SALT_NAME]}"
    assert payload["waste"]["total_value"] == WASTED_BUTTER, "the salt's unknown value entered the total"

    # Types are the enum names, exactly as the movement history renders them
    # (`services/stock.py::movement_row`), not a page-local spelling.
    listed = [(type_, quantity, item) for type_, quantity, item in UNPRICED_SPAN_RE.findall(page)]
    assert sorted(listed) == [
        ("CORRECTION", f"{SALT_ADDED} kg", SALT_NAME),
        ("WASTE", f"{SALT_WASTE} kg", SALT_NAME),
    ], f"the unpriced list names {listed!r}"
    history = session.get(f"/api/ingredients/{salt_id}/movements").json()
    assert [row["type"] for row in history] == ["WASTE", "CORRECTION"], (
        f"the report's type names differ from the history's: {listed!r} vs {[row['type'] for row in history]}"
    )
    stamped = TIME_RE.findall(page)
    assert len(stamped) == len(listed), f"an unpriced row printed without its booking time: {stamped!r}"
    assert set(stamped) == {row["created_at"] for row in history}, (
        f"the report's unpriced rows are not the movements the ledger booked: {stamped!r}"
    )
    assert "not counted as 0" in page, "the page says the totals do not treat these rows as free"


def test_an_unpriced_shelf_item_carries_no_value(session: TestClient):
    """The shelf total is the sum of the priced rows only; the unpriced row says so."""
    _add_unpriced_salt(session)
    page = _report(session)
    payload = session.get("/api/summaries/period").json()

    rows = {item: _row(body) for item, body in STOCK_ROW_RE.findall(page)}
    assert SALT_NAME in rows, sorted(rows)
    assert rows[SALT_NAME]["badges"] == ["no price recorded", "unpriced"], rows[SALT_NAME]
    assert SALT_ON_SHELF in rows[SALT_NAME]["cells"][1], rows[SALT_NAME]
    assert "0.00" not in "".join(rows[SALT_NAME]["cells"]), f"an unpriced item printed as a value: {rows[SALT_NAME]}"

    shelf_total = sum(Decimal(row["cells"][3].split()[0]) for item, row in rows.items() if item != SALT_NAME)
    assert shelf_total == Decimal(payload["ending_stock_value"]), (
        f"the printed shelf total {shelf_total} is not the ledger's {payload['ending_stock_value']}"
    )
    assert f"{payload['ending_stock_value']} EUR" in page
    assert re.search(r"no price recorded, so they carry\s+no value in this total", page), page


def test_a_price_appended_after_the_fact_does_not_move_the_window(session: TestClient):
    """INV-5 at the page boundary: only the shelf value moves when a price is appended."""
    _run_scenario(session)
    before = _report(session)
    butter_id = _ingredient_id(session, "Butter")
    session.post(f"/api/ingredients/{butter_id}/prices", json={"unit_cost": "9.00"}, headers=ORIGIN)
    after = _report(session)

    assert {dish for dish, _ in PRODUCTION_ROW_RE.findall(before)} == {dish for dish, _ in PRODUCTION_ROW_RE.findall(after)}
    assert {item for item, _ in WASTE_ROW_RE.findall(before)} == {item for item, _ in WASTE_ROW_RE.findall(after)}
    assert {key: value for key, value in TOTAL_RE.findall(before)} == {
        key: value for key, value in TOTAL_RE.findall(after)
    }, "appending a price changed a snapshot figure"
    assert before != after, "the shelf value must move when a newer price is in force (FR-010)"
