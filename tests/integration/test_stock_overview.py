"""Integration coverage for the stock overview page (T023; tests first — Principle II).

SC-001: "A manager can check the current quantity of any ingredient on one screen
in under 10 seconds, without manual arithmetic." At the HTTP boundary that means:

* `GET /stock` answers HTML for a logged-in cook and the error envelope for nobody
  else (kitchen balances are not public);
* every row shows the balance, the unit and the minimum level as stored — the same
  3 dp strings the contract returns, so the page and the API cannot disagree
  (conformance #2, SC-002);
* the low-stock badge is on exactly the rows whose balance is below their minimum,
  decided by the server: the page renders no comparison the reader has to do
  (FR-004), and items below the minimum come first, so the reordering list is
  readable at a glance (SC-001, SC-006);
* nothing on the page is computed from floats or re-derived from history: the
  displayed balance is the materialized `IngredientStock` quantity.

Isolation (Principle III): every test gets its own database in `tmp_path`.
"""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.cli import init_database, seed_demo
from app.main import create_app

BASE_URL = "http://testserver"  # TestClient's own host: the Origin the guard accepts
ORIGIN = {"Origin": BASE_URL}
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"

# One table row per ingredient; each cell is addressable by a class so the test
# reads the rendered values instead of scraping free text.
ROW_RE = re.compile(r'<tr class="stock-row([^"]*)"[^>]*>(.*?)</tr>', re.DOTALL)
CELL_RE = re.compile(r'<td class="([a-z-]+)">(.*?)</td>', re.DOTALL)


@pytest.fixture()
def db_path(tmp_path) -> Path:
    return tmp_path / "kitchen.db"


@pytest.fixture()
def client(db_path, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setenv("CREPOS_DB", str(db_path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", "stock-overview-only-secret")
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture()
def session(db_path, client) -> TestClient:
    """A logged-in client over the quickstart fixture (Flour/Milk/Butter/Sugar)."""
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    login = client.post(
        "/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN
    )
    assert login.status_code == 200, f"seed-demo account login failed: {login.status_code} {login.text}"
    return client


def _rows(page: str) -> list[dict[str, str]]:
    """The rendered rows as `{field: text}`, in the order the page prints them."""
    rows = []
    for row_classes, cells in ROW_RE.findall(page):
        fields = {field: text.strip() for field, text in CELL_RE.findall(cells)}
        rows.append({"classes": row_classes.strip(), **fields})
    return rows


def test_stock_overview_is_a_rendered_page_for_a_logged_in_cook(session: TestClient):
    response = session.get("/stock")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/html"), response.headers["content-type"]
    assert "kg" in response.text, "the unit of measure is printed with the quantity"


def test_stock_overview_refuses_anonymous_requests_with_the_envelope(client: TestClient):
    response = client.get("/stock")
    assert response.status_code == 401, response.text
    assert response.json()["error"]["code"] == "UNAUTHORIZED", response.text


def test_every_row_shows_the_stored_balance_unit_and_minimum(session: TestClient):
    page = session.get("/stock").text
    api_items = session.get("/api/ingredients?low_stock=all").json()
    rows = {row["name"]: row for row in _rows(page)}

    assert set(rows) == {item["name"] for item in api_items}, "the page lists every ingredient on file"
    for item in api_items:
        row = rows[item["name"]]
        unit = item["unit_of_measure"]
        assert row["quantity"] == f"{item['quantity']} {unit}", (
            f"{item['name']}: page shows {row['quantity']!r}, API shows {item['quantity']!r} {unit}"
        )
        assert row["minimum"] == f"{item['min_stock_quantity']} {unit}"
        assert ("badge low" in row["status"]) is item["is_low_stock"], (
            f"{item['name']}: badge says {row['status']!r} but the API says is_low_stock={item['is_low_stock']}"
        )


def test_low_stock_rows_are_badged_and_come_first(session: TestClient):
    # quickstart Scenario D's end state: butter 2.000 - 0.800 = 1.200 against a 1.500 minimum.
    butter = session.get("/api/ingredients?low_stock=all").json()
    butter_id = next(item["id"] for item in butter if item["name"] == "Butter")
    waste = session.post(
        f"/api/ingredients/{butter_id}/waste",
        json={"quantity": "0.800", "reason": "expired"},
        headers=ORIGIN,
    )
    assert waste.status_code == 201, waste.text

    page = session.get("/stock").text
    rows = _rows(page)
    flagged = [row["name"] for row in rows if "Low stock" in row["status"]]
    assert flagged == ["Butter"], f"expected exactly Butter to be flagged, got {flagged}"
    assert "is-low" in rows[0]["classes"], "the low-stock item is the first row, not buried in the list"
    assert rows[0]["name"] == "Butter"
    assert rows[0]["quantity"] == "1.200 kg" and rows[0]["minimum"] == "1.500 kg"
    assert "Low stock" in page and "Enough" in page


def test_the_page_counts_the_short_items_so_the_list_reads_at_a_glance(session: TestClient):
    butter_id = next(i["id"] for i in session.get("/api/ingredients?low_stock=all").json() if i["name"] == "Butter")
    session.post(
        f"/api/ingredients/{butter_id}/waste",
        json={"quantity": "0.800", "reason": "expired"},
        headers=ORIGIN,
    )
    low = session.get("/api/ingredients?low_stock=true").json()
    assert len(low) == 1, "butter is below its 1.500 minimum"
    assert "1 item(s) below minimum" in session.get("/stock").text

    session.post(
        f"/api/ingredients/{butter_id}/receipts",
        json={"quantity": "1.000", "unit_cost": "5.00", "supplier": "Dairy"},
        headers=ORIGIN,
    )
    assert session.get("/api/ingredients?low_stock=true").json() == [], "the receipt lifts butter back above the minimum"
    assert "0 item(s) below minimum" in session.get("/stock").text


def test_a_kitchen_with_no_ingredients_says_so_instead_of_rendering_an_empty_table(db_path, monkeypatch):
    init_database(db_path, login_name=DEMO_LOGIN, display_name="Chef", password=DEMO_PASSWORD)
    monkeypatch.setenv("CREPOS_DB", str(db_path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", "empty-kitchen-secret")

    with TestClient(create_app()) as client:
        client.post(
            "/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN
        )
        page = client.get("/stock").text

    assert "<tr class=\"stock-row" not in page, "no rows without ingredients"
    assert "No ingredients yet" in page
