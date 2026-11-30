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
  displayed balance is the materialized `IngredientStock` quantity;
* the movement entry is one card, not a card per ingredient: a "Record a movement"
  card lets the cook pick the ingredient and the kind, and the page posts to the
  movement endpoints built from that choice; the ledger printed under the table
  shows each stored movement's exact signed quantity, the staff member who entered
  it and its timestamp (T024, FR-002, FR-003, FR-005).

T010 pins the responsive-UI contract on this same page (specs/003-responsive-ui):

* research R6 / contracts/pages.md §4: "`details` (+ `open` only when the item is
  below minimum)" — "`<details open>` for ingredients below their minimum,
  `<details>` collapsed otherwise"; "The movement `<li>` rows stay in the DOM,
  so ... collapsed is a visibility state, not absent markup";
* FR-010 / research R11: "a client-side filter input on the stock page" — the
  constitution's recorded relaxation pins only the markup here, because
  `TestClient` runs no JavaScript and the hiding behaviour is quickstart §3
  browser steps;
* the counts line `"{n} item(s) on file, {m} item(s) below minimum"` stays
  server-computed (§4: "never recomputed client-side"), and low items stay first.

RED until the stock.html rewrite (T011) provides: exactly one `<details>` per
item panel carrying the `open` attribute if and only if the item is below its
minimum, and a `<input type="search">` filter control on the page.

A minimum is a property of the ingredient, not a movement, so it is edited with
`PATCH /api/ingredients/{id}` rather than through a receipt: the page offers one
`form.edit` per item carrying only `min_stock_quantity`, and the badge it changes
is still decided by the server (FR-004). The edit writes no movement and moves no
stock (INV-1).

Isolation (Principle III): every test gets its own database in `tmp_path`.
"""

import re
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.cli import init_database, seed_demo
from app.main import create_app
from app.ui.stock import RECENT_MOVEMENTS

BASE_URL = "http://testserver"  # TestClient's own host: the Origin the guard accepts
ORIGIN = {"Origin": BASE_URL}
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"

# One table row per ingredient; each cell is addressable by a class so the test
# reads the rendered values instead of scraping free text. The cell pattern is
# attribute-order agnostic because the rewrite (T011, contracts/pages.md §4,
# research R5) adds the presentation-only `data-label` attribute to every cell:
# the class capture and the cell text are the contract, their attribute order is not.
ROW_RE = re.compile(r'<tr class="stock-row([^"]*)"[^>]*>(.*?)</tr>', re.DOTALL)
CELL_RE = re.compile(r'<td[^>]*class="([a-z-]+)"[^>]*>(.*?)</td>', re.DOTALL)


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


# --- T024: movement entry and the ledger printed under the table (FR-002, FR-003, FR-005) ---

ARTICLE_RE = re.compile(r'<article class="item" data-ingredient-id="(\d+)">(.*?)</article>', re.DOTALL)
INPUT_RE = re.compile(r'<input name="([a-z_]+)"', re.DOTALL)
MOVEMENT_RE = re.compile(r'<li class="movement" data-movement-id="(\d+)" data-type="([A-Z_]+)">(.*?)</li>', re.DOTALL)
SPANS = re.compile(r'<span class="([a-z-]+)">(.*?)</span>', re.DOTALL)
TIME_RE = re.compile(r'<time class="movement-time">(.*?)</time>')

# The payload keys each contract endpoint accepts (contracts/http-api.md).
CONTRACT_FIELDS = {
    "receipts": {"quantity", "total_cost", "supplier"},
    "waste": {"quantity", "reason"},
    "corrections": {"delta", "reason"},
}


def _items(page: str) -> dict[int, str]:
    """The per-ingredient entry panel, keyed by ingredient id."""
    return {int(ingredient_id): body for ingredient_id, body in ARTICLE_RE.findall(page)}


def _history(body: str) -> list[dict[str, object]]:
    """The rendered ledger lines of one panel, as `{field: text}` in printed order."""
    lines = []
    for movement_id, movement_type, movement in MOVEMENT_RE.findall(body):
        fields = {name.removeprefix("movement-"): text.strip() for name, text in SPANS.findall(movement)}
        fields["id"] = int(movement_id)
        fields["type"] = movement_type
        fields["time"] = TIME_RE.search(movement).group(1).strip()
        lines.append(fields)
    return lines


MOVEMENT_CARD_RE = re.compile(r'<form class="movement-picker"[^>]*data-kind="movement">(.*?)</form>', re.DOTALL)
TYPE_SELECT_RE = re.compile(r'<select id="movement-type"[^>]*>(.*?)</select>', re.DOTALL)
TYPE_OPTION_RE = re.compile(r'<option value="([a-z]+)"')
FIELD_GROUP_RE = re.compile(r'<div class="movement-fields" data-type="([a-z]+)">((?:(?!</div>).)*?)</div>', re.DOTALL)
INGREDIENT_OPTION_RE = re.compile(r'<option value="(\d+)"[^>]*data-unit="([^"]*)"')


def test_one_movement_card_offers_every_kind_with_the_endpoint_fields(session: TestClient):
    """One card to book a movement, not one per ingredient (this feature).

    The cook picks the ingredient and the kind; `app.js` builds the endpoint
    `/api/ingredients/{id}/{kind}` from that choice, so the card still writes through
    the T021 endpoints and never a page-only route (INV-1). `TestClient` runs no
    JavaScript, so this pins the markup that makes that possible: the picker lists every
    ingredient on file (each option carrying the unit it is counted in), the kind
    selector offers exactly the three movement endpoints, and each kind's field group
    carries exactly that endpoint's payload keys. The recording itself is exercised by
    `test_a_recorded_movement_is_printed_with_the_exact_stored_quantity_user_and_time`.
    """
    page = session.get("/stock").text
    api_items = session.get("/api/ingredients?low_stock=all").json()

    card = MOVEMENT_CARD_RE.search(page)
    assert card, "the stock page must offer one movement card"
    body = card.group(1)

    # A single picker lists every ingredient on file, each carrying its unit.
    options = {int(ingredient_id): unit for ingredient_id, unit in INGREDIENT_OPTION_RE.findall(body)}
    assert options == {item["id"]: item["unit_of_measure"] for item in api_items}, (
        "the movement picker must list every ingredient on file with its unit"
    )

    # The kind selector offers exactly the three movement endpoints.
    kinds = set(TYPE_OPTION_RE.findall(TYPE_SELECT_RE.search(body).group(1)))
    assert kinds == {"receipts", "waste", "corrections"}, f"movement kinds: {sorted(kinds)}"

    # Each kind's fields are exactly that endpoint's payload keys.
    groups = {kind: set(INPUT_RE.findall(fields)) for kind, fields in FIELD_GROUP_RE.findall(body)}
    assert groups == CONTRACT_FIELDS, f"field groups: {groups}"


def test_a_recorded_movement_is_printed_with_the_exact_stored_quantity_user_and_time(session: TestClient):
    butter_id = next(i["id"] for i in session.get("/api/ingredients?low_stock=all").json() if i["name"] == "Butter")
    session.post(
        f"/api/ingredients/{butter_id}/receipts",
        json={"quantity": "3.250", "unit_cost": "5.40", "supplier": "Dairy Co"},
        headers=ORIGIN,
    )
    session.post(
        f"/api/ingredients/{butter_id}/waste",
        json={"quantity": "0.500", "reason": "expired"},
        headers=ORIGIN,
    )
    session.post(
        f"/api/ingredients/{butter_id}/corrections",
        json={"delta": "-0.250", "reason": "counted wrong"},
        headers=ORIGIN,
    )

    api_rows = session.get(f"/api/ingredients/{butter_id}/movements").json()
    printed = _history(_items(session.get("/stock").text)[butter_id])

    assert len(printed) == len(api_rows), "every movement is on the page, newest first"
    for printed_line, api_row in zip(printed, api_rows):
        assert printed_line["quantity"] == f"{api_row['quantity_signed']} kg", (
            f"movement {api_row['id']}: page prints {printed_line['quantity']!r}, API {api_row['quantity_signed']!r}"
        )
        assert printed_line["type"] == api_row["type"]
        assert printed_line["user"] == api_row["user"]["display_name"], "FR-003 attribution is on the page"
        assert printed_line["time"] == api_row["created_at"], "the timestamp is the stored one, offset and all"
        if api_row["source_ref"]:
            assert api_row["source_ref"] in printed_line["ref"]
    assert api_rows[0]["type"] == "CORRECTION" and printed[0]["quantity"] == "-0.250 kg"


def test_the_printed_history_sums_to_the_balance_on_the_page(session: TestClient):
    butter_id = next(i["id"] for i in session.get("/api/ingredients?low_stock=all").json() if i["name"] == "Butter")
    for quantity in ("2.000", "1.000"):
        session.post(
            f"/api/ingredients/{butter_id}/receipts",
            json={"quantity": quantity, "unit_cost": "5.00"},
            headers=ORIGIN,
        )
    session.post(f"/api/ingredients/{butter_id}/waste", json={"quantity": "0.800", "reason": "spilled"}, headers=ORIGIN)

    page = session.get("/stock").text
    body = _items(page)[butter_id]
    total = sum(Decimal(line["quantity"].split()[0]) for line in _history(body))
    shown = next(row for row in _rows(page) if row["name"] == "Butter")

    assert f"{total} kg" == shown["quantity"], f"history sums to {total} but the page prints {shown['quantity']}"
    assert total == sum(Decimal(row["quantity_signed"]) for row in session.get(f"/api/ingredients/{butter_id}/movements").json()), (
        "the printed ledger and the API ledger sum to the same balance (INV-1, FR-005)"
    )


def test_a_long_ledger_is_shown_with_its_older_rows_linked_not_dropped(session: TestClient):
    butter_id = next(i["id"] for i in session.get("/api/ingredients?low_stock=all").json() if i["name"] == "Butter")
    for _ in range(RECENT_MOVEMENTS + 5):
        session.post(
            f"/api/ingredients/{butter_id}/corrections",
            json={"delta": "0.001", "reason": "tick"},
            headers=ORIGIN,
        )

    page = session.get("/stock").text
    body = _items(page)[butter_id]
    printed = _history(body)
    ledger = session.get(f"/api/ingredients/{butter_id}/movements").json()
    assert len(printed) == RECENT_MOVEMENTS, f"the page prints the newest {RECENT_MOVEMENTS}, got {len(printed)}"
    assert f"{len(ledger)} movement(s)" in body, "the total is stated, not silently reduced"
    assert f"and {len(ledger) - RECENT_MOVEMENTS} older movement(s): <a href=\"/api/ingredients/{butter_id}/movements\">" in page
    assert printed[0]["id"] == ledger[0]["id"], "the newest printed line is the newest movement in the ledger"


# --- T010: low-stock-only open history and the name filter (research R6, R11; FR-010, FR-013) ---

DETAILS_RE = re.compile(r"<details\b([^>]*)>")
FILTER_INPUT_RE = re.compile(r'<input\b[^>]*type="search"')


def _details_open(body: str) -> bool:
    """Whether the item panel's history is expanded: exactly one `<details>`, `open` present or absent."""
    attrs = DETAILS_RE.findall(body)
    assert len(attrs) == 1, f"one history disclosure per item panel, found {len(attrs)}"
    return re.search(r"\bopen\b", attrs[0]) is not None


def test_history_is_open_only_for_items_below_its_minimum(session: TestClient):
    """R6 / §4: `<details open>` for below-minimum items, `<details>` collapsed otherwise."""
    api_items = session.get("/api/ingredients?low_stock=all").json()
    items = _items(session.get("/stock").text)
    assert set(items) == {item["id"] for item in api_items}, "one entry panel per ingredient on file"
    for item in api_items:
        assert _details_open(items[item["id"]]) is item["is_low_stock"], (
            f"{item['name']}: history open={_details_open(items[item['id']])} but the API says is_low_stock={item['is_low_stock']}"
        )

    # quickstart Scenario D: butter 2.000 - 0.800 = 1.200 against a 1.500 minimum.
    butter_id = next(item["id"] for item in api_items if item["name"] == "Butter")
    waste = session.post(
        f"/api/ingredients/{butter_id}/waste",
        json={"quantity": "0.800", "reason": "expired"},
        headers=ORIGIN,
    )
    assert waste.status_code == 201, waste.text

    items = _items(session.get("/stock").text)
    assert _details_open(items[butter_id]), "the short item's history must be open (R6)"
    for item in api_items:
        if item["id"] != butter_id:
            assert not _details_open(items[item["id"]]), f"{item['name']} is not short, its history must be collapsed"
    assert "4 item(s) on file, 1 item(s) below minimum" in session.get("/stock").text

    # a receipt lifts butter back above the minimum: collapsed again, and the ledger
    # stays in the DOM — collapsed is a visibility state, not absent markup (R6).
    session.post(
        f"/api/ingredients/{butter_id}/receipts",
        json={"quantity": "1.000", "unit_cost": "5.00", "supplier": "Dairy"},
        headers=ORIGIN,
    )
    items = _items(session.get("/stock").text)
    assert not _details_open(items[butter_id]), "an item back above its minimum is collapsed"
    assert len(_history(items[butter_id])) == len(
        session.get(f"/api/ingredients/{butter_id}/movements").json()
    ), "every movement of a collapsed item is still in the DOM (R6)"


def test_a_stock_filter_control_exists_on_the_page(session: TestClient):
    """FR-010 / R11: the stock page ships a name-filter control.

    Hiding non-matching items is browser-side (R11); `TestClient` runs no
    JavaScript, so the constitution's recorded relaxation pins only the markup
    here — the hiding behaviour itself is quickstart §3 browser steps. The
    movement forms' field-set assertion above already guards that the filter
    input is not wired into a write path.
    """
    page = session.get("/stock").text
    assert FILTER_INPUT_RE.search(page), "the stock page must offer a filter control (FR-010, R11)"


LOW_ONLY_RE = re.compile(r'<input\b[^>]*id="low-stock-only"[^>]*>')


def test_a_low_stock_only_control_exists_and_is_not_a_write_field(session: TestClient):
    """A presentation-only 'show only low stock' toggle, like the name filter (R11).

    Hiding non-low items is browser-side; `TestClient` runs no JavaScript, so only the
    markup is pinned here. The toggle must carry no `name` attribute, so it is never
    part of a write path (INV-1) — the movement forms' field-set assertion above already
    guards that no stray field leaks into a POST.
    """
    page = session.get("/stock").text
    match = LOW_ONLY_RE.search(page)
    assert match, "the stock page must offer a 'show only low stock' toggle"
    tag = match.group(0)
    assert 'type="checkbox"' in tag, f"the toggle must be a checkbox: {tag}"
    assert "name=" not in tag, f"the toggle must not be a form field (never a write path): {tag}"


# --- Staff can create an ingredient from the page, not from curl (US2, INV-1) ---

NEW_INGREDIENT_RE = re.compile(
    r'<form class="new-ingredient" action="(/api/ingredients)" method="post">', re.DOTALL
)


def test_the_stock_page_carries_an_add_ingredient_form(session: TestClient):
    """Staff are not developers: the shelf offers a form, not a curl command.

    It posts to the API (INV-1 — no page-only write route), so the form is a
    thin view over `POST /api/ingredients`, which creates the ingredient and its
    balance row at 0.000.
    """
    page = session.get("/stock").text
    match = NEW_INGREDIENT_RE.search(page)
    assert match, "the stock page must offer an add-ingredient form"
    assert match.group(1) == "/api/ingredients"
    for field in ("name", "unit_of_measure", "min_stock_quantity"):
        assert f'name="{field}"' in page, f"the form must carry a {field} field"


def test_an_ingredient_added_from_the_form_appears_on_the_shelf(session: TestClient):
    """Data entry alone creates the ingredient; its balance starts at 0.000."""
    before = {item["name"] for item in session.get("/api/ingredients?low_stock=all").json()}
    created = session.post(
        "/api/ingredients",
        json={"name": "Sea salt", "unit_of_measure": "kg", "min_stock_quantity": "0.250"},
        headers=ORIGIN,
    )
    assert created.status_code == 201, created.text
    assert created.json()["quantity"] == "0.000", "a new ingredient's balance is 0.000"

    after = session.get("/api/ingredients?low_stock=all").json()
    assert "Sea salt" not in before and "Sea salt" in {item["name"] for item in after}
    assert "Sea salt" in session.get("/stock").text, "the new ingredient shows on the shelf"


# --- Staff can change a minimum once the ingredient exists (US2, INV-1) -------
#
# `PATCH /api/ingredients/{id}` has always accepted `min_stock_quantity`; what was
# missing was a way to reach it from the shelf. The form below is a thin view over
# that endpoint (INV-1: no page-only write route), and the badge it changes is
# decided by the server, not by the browser (FR-004).

EDIT_CARD_RE = re.compile(
    r'<form class="edit-picker"[^>]*data-method="PATCH"[^>]*data-kind="edit">(.*?)</form>',
    re.DOTALL,
)
EDIT_OPTION_RE = re.compile(r'<option value="(\d+)"[^>]*data-min="([^"]*)"')


def _balance(session: TestClient, name: str) -> Decimal:
    """The stored balance of one ingredient, straight from the API's row."""
    return Decimal(next(i["quantity"] for i in session.get("/api/ingredients?low_stock=all").json() if i["name"] == name))


def test_one_minimum_card_edits_only_the_minimum(session: TestClient):
    """The shelf offers one way to change the minimum, not a form per ingredient.

    The card posts `PATCH /api/ingredients/{id}` — the same call a script uses —
    carries exactly the one payload key that edit accepts, and its picker lists every
    ingredient on file with the stored minimum on each option, so `app.js` can fill the
    field with the value the cook is changing (FR-012: the figure on the screen is the
    stored one, not a recomputed one). `TestClient` runs no JavaScript, so this pins the
    markup; the edit itself is exercised by the PATCH tests below.
    """
    api_items = session.get("/api/ingredients?low_stock=all").json()
    page = session.get("/stock").text
    card = EDIT_CARD_RE.search(page)
    assert card, "the stock page must offer one minimum-edit card"
    body = card.group(1)

    assert set(INPUT_RE.findall(body)) == {"min_stock_quantity"}, (
        "the edit card must send only the minimum, not a movement"
    )
    assert re.search(r'\brequired\b', body), "an empty minimum must never be posted"

    options = {int(ingredient_id): minimum for ingredient_id, minimum in EDIT_OPTION_RE.findall(body)}
    assert options == {item["id"]: item["min_stock_quantity"] for item in api_items}, (
        "the minimum picker must list every ingredient with its stored minimum"
    )


def test_editing_a_minimum_from_the_page_moves_the_badge(session: TestClient):
    """Raising or lowering a minimum changes who is flagged — decided by the server.

    quickstart Scenario D's butter: 1.200 kg on hand. Against a 1.500 minimum it is
    short; against a 0.500 minimum it is not. The page prints the new minimum and
    the new counts line, and the short item is still first (SC-006).
    """
    butter_id = next(i["id"] for i in session.get("/api/ingredients?low_stock=all").json() if i["name"] == "Butter")
    session.post(
        f"/api/ingredients/{butter_id}/waste", json={"quantity": "0.800", "reason": "expired"}, headers=ORIGIN
    )
    assert "1 item(s) below minimum" in session.get("/stock").text

    updated = session.patch(
        f"/api/ingredients/{butter_id}", json={"min_stock_quantity": "0.500"}, headers=ORIGIN
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["min_stock_quantity"] == "0.500"

    page = session.get("/stock").text
    row = next(r for r in _rows(page) if r["name"] == "Butter")
    assert row["minimum"] == "0.500 kg", f"the page prints the new minimum, got {row['minimum']!r}"
    assert "Enough" in row["status"], "1.200 kg against a 0.500 minimum is not short"
    assert "0 item(s) below minimum" in page

    # Lowering it again flags butter, and the reorder list is at the top again.
    session.patch(f"/api/ingredients/{butter_id}", json={"min_stock_quantity": "1.500"}, headers=ORIGIN)
    rows = _rows(session.get("/stock").text)
    assert rows[0]["name"] == "Butter" and "is-low" in rows[0]["classes"]
    assert "1 item(s) below minimum" in session.get("/stock").text


def test_a_minimum_edit_moves_no_stock_and_records_no_movement(session: TestClient):
    """A minimum is not a movement: the balance and the ledger are untouched (INV-1)."""
    butter_id = next(i["id"] for i in session.get("/api/ingredients?low_stock=all").json() if i["name"] == "Butter")
    before = session.get(f"/api/ingredients/{butter_id}/movements").json()

    session.patch(f"/api/ingredients/{butter_id}", json={"min_stock_quantity": "2.500"}, headers=ORIGIN)

    assert session.get(f"/api/ingredients/{butter_id}/movements").json() == before, (
        "editing a minimum must not write a movement"
    )
    assert _balance(session, "Butter") == Decimal("2.000"), "editing a minimum must not move stock"


def test_a_refused_minimum_edit_changes_nothing(session: TestClient):
    """A negative minimum is refused in the contract envelope and leaves the row alone."""
    butter_id = next(i["id"] for i in session.get("/api/ingredients?low_stock=all").json() if i["name"] == "Butter")
    response = session.patch(f"/api/ingredients/{butter_id}", json={"min_stock_quantity": "-1.000"}, headers=ORIGIN)

    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "VALIDATION_ERROR", response.text
    assert next(i["min_stock_quantity"] for i in session.get("/api/ingredients?low_stock=all").json() if i["name"] == "Butter") == "1.500"
    assert "1.500 kg" in session.get("/stock").text, "the refused edit left the printed minimum alone"


# --- Preferred display unit: show a balance in a smaller sub-unit (US: display preference) ---
#
# The registered unit stays fixed and is what stock is stored and priced in; a
# display preference only changes how the quantity is rendered. Setting it posts
# `PATCH /api/ingredients/{id}` — the same call a script uses (INV-1) — and writes
# no movement and moves no stock. With no preference set the page reads exactly as
# before this feature (the assertions above already pin that).

DISPLAY_FORM_RE = re.compile(
    r'<form class="display" action="(/api/ingredients/(\d+))" data-method="PATCH" data-kind="display">(.*?)</form>',
    re.DOTALL,
)
DISPLAY_TOGGLE_RE = re.compile(r'<button type="button" class="display-toggle" aria-expanded="false">Change display unit</button>')


def _display_forms(page: str) -> dict[int, tuple[str, str]]:
    return {int(ingredient_id): (action, body) for action, ingredient_id, body in DISPLAY_FORM_RE.findall(page)}


def test_every_ingredient_carries_a_display_unit_form(session: TestClient):
    """The shelf offers a way to change the display unit, posting only `display_unit` to the API."""
    api_items = session.get("/api/ingredients?low_stock=all").json()
    page = session.get("/stock").text
    forms = _display_forms(page)

    assert set(forms) == {item["id"] for item in api_items}, "one display-unit form per ingredient on file"
    assert len(DISPLAY_TOGGLE_RE.findall(page)) == len(api_items), "each display form sits behind its own toggle"
    expected_options = {"kg": {"kg", "g"}, "L": {"L", "mL"}, "pieces": {"pieces"}}
    for item in api_items:
        action, body = forms[item["id"]]
        assert action == f"/api/ingredients/{item['id']}", f"{item['name']}: action {action}"
        assert set(re.findall(r'<select name="([a-z_]+)"', body)) == {"display_unit"}, (
            f"{item['name']}: the display form must send only display_unit"
        )
        # The options are exactly the registered unit plus its sub-units, and the
        # stored value is selected so the cook sees the current choice.
        offered = set(re.findall(r'<option value="([^"]+)"', body))
        assert offered == expected_options[item["unit_of_measure"]], (
            f"{item['name']}: offered {offered}, expected {expected_options[item['unit_of_measure']]}"
        )
        assert f'value="{item["display_unit"]}" selected' in body, (
            f"{item['name']}: the current display unit must be selected"
        )


def test_choosing_a_display_unit_shows_the_balance_in_that_unit(session: TestClient):
    """A kg item shown in grams prints the same stored balance, divided exactly."""
    flour_id = next(i["id"] for i in session.get("/api/ingredients?low_stock=all").json() if i["name"] == "Flour")
    updated = session.patch(f"/api/ingredients/{flour_id}", json={"display_unit": "g"}, headers=ORIGIN)
    assert updated.status_code == 200, updated.text
    assert updated.json()["display_unit"] == "g"
    assert updated.json()["display_quantity"] == "10000", "10.000 kg is 10000 g, exactly"
    assert updated.json()["quantity"] == "10.000", "the registered-unit quantity is untouched"

    page = session.get("/stock").text
    row = next(r for r in _rows(page) if r["name"] == "Flour")
    assert row["quantity"] == "10000 g", f"the page prints the balance in grams, got {row['quantity']!r}"
    assert row["minimum"] == "2000 g", "the minimum is shown in the same unit"
    # The balance is unchanged: 10000 g is the same stock as 10.000 kg.
    assert Decimal(next(i["quantity"] for i in session.get("/api/ingredients?low_stock=all").json() if i["name"] == "Flour")) == Decimal("10.000")


def test_a_display_unit_change_moves_no_stock_and_records_no_movement(session: TestClient):
    """A display preference is not a movement: the balance and the ledger are untouched (INV-1)."""
    butter_id = next(i["id"] for i in session.get("/api/ingredients?low_stock=all").json() if i["name"] == "Butter")
    before = session.get(f"/api/ingredients/{butter_id}/movements").json()

    session.patch(f"/api/ingredients/{butter_id}", json={"display_unit": "g"}, headers=ORIGIN)

    after = session.get(f"/api/ingredients/{butter_id}/movements").json()
    # The ledger rows are the same movements: the display fields re-render the same
    # stored quantities, so the ids and the registered-unit quantities are unchanged.
    assert [m["id"] for m in after] == [m["id"] for m in before], (
        "changing a display unit must not write a movement"
    )
    assert [m["quantity_signed"] for m in after] == [m["quantity_signed"] for m in before], (
        "changing a display unit must not rewrite a movement quantity"
    )
    assert Decimal(next(i["quantity"] for i in session.get("/api/ingredients?low_stock=all").json() if i["name"] == "Butter")) == Decimal("2.000"), (
        "changing a display unit must not move stock"
    )


def test_history_is_printed_in_the_preferred_display_unit(session: TestClient):
    """The ledger beside a panel reads in the same unit the balance is shown in."""
    butter_id = next(i["id"] for i in session.get("/api/ingredients?low_stock=all").json() if i["name"] == "Butter")
    session.post(f"/api/ingredients/{butter_id}/receipts", json={"quantity": "3.250", "unit_cost": "5.40"}, headers=ORIGIN)
    session.patch(f"/api/ingredients/{butter_id}", json={"display_unit": "g"}, headers=ORIGIN)

    api_rows = session.get(f"/api/ingredients/{butter_id}/movements").json()
    printed = _history(_items(session.get("/stock").text)[butter_id])
    assert printed[0]["quantity"] == "3250 g", f"the receipt of 3.250 kg prints as 3250 g, got {printed[0]['quantity']!r}"
    assert api_rows[0]["display_quantity_signed"] == "3250"
    assert api_rows[0]["quantity_signed"] == "3.250", "the contract's registered-unit string is unchanged"


def test_a_display_unit_that_is_not_a_sub_unit_is_refused_and_changes_nothing(session: TestClient):
    """A kg item cannot be shown in litres; the rejection names the field and leaves the row alone."""
    flour_id = next(i["id"] for i in session.get("/api/ingredients?low_stock=all").json() if i["name"] == "Flour")
    response = session.patch(f"/api/ingredients/{flour_id}", json={"display_unit": "L"}, headers=ORIGIN)
    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "VALIDATION_ERROR", response.text
    assert "display_unit" in response.json()["error"]["message"]
    assert next(i["display_unit"] for i in session.get("/api/ingredients?low_stock=all").json() if i["name"] == "Flour") == "kg"
    assert "10.000 kg" in session.get("/stock").text, "the refused edit left the printed balance alone"


def test_setting_the_display_unit_back_to_the_registered_unit_clears_the_preference(session: TestClient):
    flour_id = next(i["id"] for i in session.get("/api/ingredients?low_stock=all").json() if i["name"] == "Flour")
    session.patch(f"/api/ingredients/{flour_id}", json={"display_unit": "g"}, headers=ORIGIN)
    back = session.patch(f"/api/ingredients/{flour_id}", json={"display_unit": "kg"}, headers=ORIGIN)
    assert back.json()["display_quantity"] == "10.000"
    assert "10.000 kg" in session.get("/stock").text
