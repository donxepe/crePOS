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
  movement endpoints built from that choice; the global movement log prints each
  stored movement's exact signed quantity, its ingredient, the staff member who
  entered it and its timestamp (T024, FR-002, FR-003, FR-005; feature 007).

T010 pins the responsive-UI contract on this same page (specs/003-responsive-ui):

* contracts/pages.md §4 (feature 007): the page carries one global movement log —
  a `<details>` collapsed by default (no `open` attribute) holding the single
  `ol.history` of `li.movement` rows, newest-first, each naming its ingredient;
  the per-ingredient history panels and their below-minimum `open` rule are gone;
* FR-010 / research R11: "a client-side filter input on the stock page" — the
  constitution's recorded relaxation pins only the markup here, because
  `TestClient` runs no JavaScript and the hiding behaviour is quickstart §3
  browser steps;
* the counts line `"{n} item(s) on file, {m} item(s) below minimum"` stays
  server-computed (§4: "never recomputed client-side"), and low items stay first.

RED until the stock.html rewrite (feature 007, T006) provides the single global
movement log: one `<details>` (no `open` attribute) after `<h2>Movement log</h2>`
holding one `ol.history`, in place of the removed per-ingredient history panels.

A minimum is a property of the ingredient, not a movement, so it is recorded
from the ingredient's page with `PATCH /api/ingredients/{id}` rather than
through a receipt: the overview keeps the read-only minimum — the Minimum
column, the low-stock badge and the low-first ordering — and carries no
control that changes a minimum (ingredient-minimum R3 "The stock overview
keeps the read-only minimum surface"). The badge is still decided by the
server (FR-004); the edit writes no movement and moves no stock (INV-1).

Isolation (Principle III): every test gets its own database in `tmp_path`.
"""

import itertools
import re
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.cli import init_database
from app.main import create_app
from app.ui.display import human_time, movement_label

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
TAG_RE = re.compile(r"<[^>]+>")


def _rows(page: str) -> list[dict[str, str]]:
    """The rendered rows as `{field: text}`, in the order the page prints them.

    T009 (US2) wraps the name cell in exactly one details link, so the row's
    `name` is that link's text: tags are stripped from the name cell only. The
    status cell keeps its markup because the badge classes are part of its
    contract; the link itself is pinned separately by the T008 tests below.
    """
    rows = []
    for row_classes, cells in ROW_RE.findall(page):
        fields = {field: text.strip() for field, text in CELL_RE.findall(cells)}
        if "name" in fields:
            fields["name"] = TAG_RE.sub("", fields["name"]).strip()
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


# --- T024: movement entry and the global movement log (FR-002, FR-003, FR-005; feature 007) ---

INPUT_RE = re.compile(r'<input name="([a-z_]+)"', re.DOTALL)
MOVEMENT_RE = re.compile(r'<li class="movement" data-movement-id="(\d+)" data-type="([A-Z_]+)">(.*?)</li>', re.DOTALL)
SPANS = re.compile(r'<span class="([a-z-]+)">(.*?)</span>', re.DOTALL)
TIME_RE = re.compile(r'<time class="movement-time"[^>]*>(.*?)</time>')

# The global log (feature 007): one `<details>` after `<h2>Movement log</h2>` holding
# the page's single `ol.history` (contracts/pages.md §4). The ingredient name is a
# link to its details page (research R6); the parser reads the name whether the
# `movement-item` class sits on the link itself or on a span wrapping it.
MOVEMENT_LOG_RE = re.compile(r"<h2>Movement log</h2>\s*<details\b[^>]*>(.*?)</details>", re.DOTALL)
HISTORY_RE = re.compile(r'<ol class="history">(.*?)</ol>', re.DOTALL)
ITEM_RE = re.compile(r'<(?:a|span) class="movement-item"[^>]*>(.*?)</(?:a|span)>', re.DOTALL)
ITEM_HREF_RE = re.compile(r'href="(/ingredients/\d+)"')
TAG_RE = re.compile(r"<[^>]+>")

# The payload keys each contract endpoint accepts (contracts/http-api.md).
CONTRACT_FIELDS = {
    "receipts": {"quantity", "total_cost", "supplier"},
    "waste": {"quantity", "reason"},
    "corrections": {"delta", "reason"},
}


def _log(page: str) -> list[dict[str, object]]:
    """The rendered movement-log lines, as `{field: text}` in printed order.

    The log is the page's only history surface: the single global `ol.history`
    inside the movement-log `<details>` (feature 007). Each line names its
    ingredient (`item`) and carries that ingredient's details-page href
    (`item_href`), so a test can scope the global feed to one ingredient. A
    kitchen with no movements prints no `ol.history` — the empty state is text,
    not rows — so the parser returns no lines.
    """
    section = MOVEMENT_LOG_RE.search(page)
    assert section, "the stock page must offer a global movement log inside a <details>"
    history = HISTORY_RE.search(section.group(1))
    if history is None:
        return []
    lines = []
    for movement_id, movement_type, movement in MOVEMENT_RE.findall(history.group(1)):
        fields = {name.removeprefix("movement-"): text.strip() for name, text in SPANS.findall(movement)}
        fields["id"] = int(movement_id)
        # The span carries the kitchen's words (theme critique F5); the
        # data-type attribute stays the machine hook. The parser keeps both.
        fields["type_attr"] = movement_type
        fields["time"] = TIME_RE.search(movement).group(1).strip()
        item = ITEM_RE.search(movement)
        assert item, f"movement {movement_id} must name its ingredient (FR-001)"
        fields["item"] = TAG_RE.sub("", item.group(1)).strip()
        href = ITEM_HREF_RE.search(item.group(1))
        fields["item_href"] = href.group(1) if href else None
        lines.append(fields)
    return lines


def _log_for(page: str, ingredient_id: int) -> list[dict[str, object]]:
    """The movement-log lines of one ingredient, in printed (newest-first) order."""
    return [line for line in _log(page) if line["item_href"] == f"/ingredients/{ingredient_id}"]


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
    printed = _log_for(session.get("/stock").text, butter_id)

    assert len(printed) == len(api_rows), "every movement is in the global log, newest first"
    assert all(line["item"] == "Butter" for line in printed), "each log entry names its ingredient (FR-001)"
    for printed_line, api_row in zip(printed, api_rows):
        assert printed_line["quantity"] == f"{api_row['quantity_signed']} kg", (
            f"movement {api_row['id']}: page prints {printed_line['quantity']!r}, API {api_row['quantity_signed']!r}"
        )
        assert printed_line["type"] == movement_label(api_row["type"]), "the log names the kind in kitchen words"
        assert printed_line["type_attr"] == api_row["type"], "the machine hook stays the stored name"
        assert printed_line["user"] == api_row["user"]["display_name"], "FR-003 attribution is on the page"
        assert printed_line["time"] == human_time(api_row["created_at"]), (
            "the page prints the stored time in kitchen form: minute precision, zone named"
        )
        if api_row["source_ref"]:
            assert api_row["source_ref"] in printed_line["ref"]
    assert api_rows[0]["type"] == "CORRECTION" and printed[0]["quantity"] == "-0.250 kg"


# --- T003: US1 — the global movement log (FR-001..FR-004, FR-008; R1) ---
#
# RED until T004–T006 ship the single collapsed log: every check below reads the
# one `ol.history` inside `<h2>Movement log</h2><details>`, which the current
# per-ingredient panels do not provide.

DETAILS_TAG_RE = re.compile(r"<h2>Movement log</h2>\s*<details\b([^>]*)>")
LOAD_OLDER_RE = re.compile(r'<a class="load-older" href="([^"]+)">')


def _record(session: TestClient, kind: str, ingredient_id: int, payload: dict[str, str]) -> int:
    """Book a movement through the contract endpoint and return its stored id."""
    response = session.post(f"/api/ingredients/{ingredient_id}/{kind}", json=payload, headers=ORIGIN)
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


def _api_ledger(session: TestClient) -> list[dict[str, object]]:
    """Every movement the API reports, merged across ingredients, newest-first.

    Each row carries the ingredient it belongs to (`ingredient_name`,
    `ingredient_href`) so the global log's per-entry fields can be checked
    against stored data rather than scraped text.
    """
    rows: list[dict[str, object]] = []
    for item in session.get("/api/ingredients?low_stock=all").json():
        for row in session.get(f"/api/ingredients/{item['id']}/movements").json():
            row["ingredient_name"] = item["name"]
            row["ingredient_href"] = f"/ingredients/{item['id']}"
            rows.append(row)
    rows.sort(key=lambda row: row["id"], reverse=True)
    return rows


def test_the_global_log_prints_every_movement_once_newest_first_with_full_fields(session: TestClient):
    """FR-001/FR-003/FR-004: one log over all ingredients, exactly once, id DESC, full fields.

    Movements of every kind are booked across several ingredients — a priced
    receipt with a supplier, an unpriced waste with a reason, a correction with
    no reason, and a receipt priced by total cost — so the log must show priced
    and unpriced entries, entries with and without a source reference, and rows
    from several ingredients, interleaved in one global order. The per-ingredient
    "Movement history" section is gone (FR-004).
    """
    api_items = {item["name"]: item for item in session.get("/api/ingredients?low_stock=all").json()}
    flour_id = api_items["Flour"]["id"]
    milk_id = api_items["Milk"]["id"]
    butter_id = api_items["Butter"]["id"]
    sugar_id = api_items["Sugar"]["id"]

    _record(session, "receipts", flour_id, {"quantity": "2.000", "unit_cost": "1.20", "supplier": "Mill"})
    _record(session, "waste", milk_id, {"quantity": "0.500", "reason": "sour"})
    _record(session, "corrections", butter_id, {"delta": "-0.250"})
    _record(session, "receipts", sugar_id, {"quantity": "1.000", "total_cost": "3.00"})

    page = session.get("/stock").text
    printed = _log(page)
    expected = _api_ledger(session)

    assert printed, "the log must print the kitchen's movements"
    ids = [line["id"] for line in printed]
    assert len(ids) == len(set(ids)), "no movement is printed twice"
    assert ids == sorted(ids, reverse=True), "the log is strictly newest-first (id DESC)"
    assert ids == [row["id"] for row in expected], (
        "the log holds every movement in the kitchen exactly once — across all ingredients, not per panel"
    )

    by_id = {row["id"]: row for row in expected}
    for line in printed:
        row = by_id[line["id"]]
        assert line["item"] == row["ingredient_name"], f"movement {row['id']}: entry must name its ingredient (FR-001)"
        assert line["item_href"] == row["ingredient_href"], (
            f"movement {row['id']}: the ingredient name must link to its details page (R6)"
        )
        assert line["type"] == movement_label(row["type"])
        assert line["type_attr"] == row["type"], "the machine hook stays the stored name"
        assert line["quantity"] == f"{row['display_quantity_signed']} {row['display_unit']}", (
            f"movement {row['id']}: signed quantity with unit"
        )
        assert line["user"] == row["user"]["display_name"], f"movement {row['id']}: who recorded it (FR-003)"
        assert line["time"] == human_time(row["created_at"]), (
            f"movement {row['id']}: the stored time in kitchen form"
        )
        if row["price_unknown"]:
            assert line["cost"] == "no price recorded", f"movement {row['id']}: unpriced entries say so"
        else:
            assert line["cost"] == f"{row['unit_cost']} EUR at entry", f"movement {row['id']}: unit cost as stored"
        if row["source_ref"]:
            assert line["ref"] == row["source_ref"], f"movement {row['id']}: the source reference is printed"
        else:
            assert "ref" not in line, f"movement {row['id']} has no source_ref: the field must be absent, not empty"

    # FR-004: the removed section leaves nothing behind — no heading, no panels.
    assert "Movement history" not in page, "the per-ingredient history heading is gone (FR-004)"
    assert '<article class="item"' not in page, "the per-ingredient history panels are gone (FR-004)"


def test_the_movement_log_is_collapsed_by_default(session: TestClient):
    """FR-002: the log's `<details>` carries no `open` attribute; the rows stay in the DOM."""
    butter_id = next(i["id"] for i in session.get("/api/ingredients?low_stock=all").json() if i["name"] == "Butter")
    _record(session, "waste", butter_id, {"quantity": "0.100", "reason": "spilled"})

    page = session.get("/stock").text
    tag = DETAILS_TAG_RE.search(page)
    assert tag, "the log is a <details> directly after <h2>Movement log</h2>"
    assert not re.search(r"\bopen\b", tag.group(1)), f"the log must be collapsed by default: <details{tag.group(1)}>"
    assert MOVEMENT_LOG_RE.search(page).group(0).count("<details") == 1, "one disclosure for the whole log"
    assert _log(page), "the rows stay in the markup so expanding reveals them"


@pytest.fixture()
def zero_movement_session(db_path, client) -> TestClient:
    """A logged-in kitchen with one ingredient and zero movements (FR-008)."""
    init_database(db_path, login_name=DEMO_LOGIN, display_name="Chef", password=DEMO_PASSWORD)
    login = client.post(
        "/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN
    )
    assert login.status_code == 200, login.text
    created = client.post(
        "/api/ingredients", json={"name": "Pepper", "unit_of_measure": "kg"}, headers=ORIGIN
    )
    assert created.status_code == 201, created.text
    return client


def test_a_kitchen_with_no_movements_prints_an_empty_state_naming_the_first_action(
    zero_movement_session: TestClient,
):
    """FR-008: zero movements renders a clear empty state naming the first action, not a blank list."""
    page = zero_movement_session.get("/stock").text
    section = MOVEMENT_LOG_RE.search(page)
    assert section, "the stock page must offer a global movement log inside a <details>"
    assert not MOVEMENT_RE.search(section.group(1)), "no movement rows without movements"
    assert '<p class="empty">' in section.group(1), "the empty state follows the page's empty-state convention"
    text = TAG_RE.sub(" ", section.group(1)).lower()
    for action in ("receipt", "waste", "correction"):
        assert action in text, f"the empty state must name the first action — record a {action} (FR-008)"


def test_the_log_is_capped_at_the_newest_200_and_older_rows_stay_on_the_details_page(session: TestClient):
    """R1: >200 movements → exactly the newest 200 print; older ones stay reachable per ingredient.

    205 corrections are booked on Butter on top of the seeded receipts, so the
    kitchen holds 209 movements. The log prints the newest 200; the oldest
    movement in the kitchen (Flour's seeded receipt) is absent from the log but
    printed on Flour's details page, and the oldest Butter correction — also
    below the cap — is reached by following the details page's `load-older`
    pagination to the end of Butter's ledger.
    """
    api_items = {item["name"]: item for item in session.get("/api/ingredients?low_stock=all").json()}
    flour_id = api_items["Flour"]["id"]
    butter_id = api_items["Butter"]["id"]

    first_butter_correction = _record(session, "corrections", butter_id, {"delta": "0.001", "reason": "tick"})
    for _ in range(204):
        _record(session, "corrections", butter_id, {"delta": "0.001", "reason": "tick"})

    printed = _log(session.get("/stock").text)
    ids = [line["id"] for line in printed]
    assert len(ids) == 200, f"the log prints exactly the newest 200 movements, got {len(ids)}"
    assert len(set(ids)) == 200, "no movement is printed twice"
    assert ids == sorted(ids, reverse=True), "the capped log stays strictly newest-first"
    assert first_butter_correction not in ids, "the oldest Butter correction is below the cap"

    # The oldest movement in the kitchen is Flour's seeded receipt (seeded first).
    flour_oldest = session.get(f"/api/ingredients/{flour_id}/movements").json()[0]["id"]
    assert flour_oldest not in ids, "the kitchen's oldest movement is below the cap"
    flour_page = session.get(f"/ingredients/{flour_id}").text
    assert f'data-movement-id="{flour_oldest}"' in flour_page, (
        "the oldest movement is still reachable on its ingredient's details page (R1)"
    )

    # Butter's own oldest movement sits past the cap too: walk its details
    # ledger via `load-older` to the terminus and find it there.
    url = f"/ingredients/{butter_id}"
    found = False
    for _ in range(10):
        details = session.get(url)
        assert details.status_code == 200, details.text
        if f'data-movement-id="{first_butter_correction}"' in details.text:
            found = True
            break
        link = LOAD_OLDER_RE.search(details.text)
        assert link, "the details ledger must offer a way to older movements until its end"
        url = link.group(1)
    assert found, "the oldest Butter correction stays reachable via details-page pagination (R1)"


# --- T010: the name filter and the low-stock toggle (research R11; FR-010, FR-013) ---

FILTER_INPUT_RE = re.compile(r'<input\b[^>]*type="search"')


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


# --- The minimum: read-only on this page, editable through the endpoint (US2, INV-1) ---
#
# The "Set a minimum" card leaves `/stock` (ingredient-minimum R3): the overview
# keeps the read-only minimum surface — the Minimum column, the low-stock badge
# and the low-first ordering, pinned by the balance-table tests below — and
# offers no control that changes a minimum. `PATCH /api/ingredients/{id}`
# remains the write path (INV-1: no page-only write route), and the badge it
# changes is decided by the server, not by the browser (FR-004).


def _balance(session: TestClient, name: str) -> Decimal:
    """The stored balance of one ingredient, straight from the API's row."""
    return Decimal(next(i["quantity"] for i in session.get("/api/ingredients?low_stock=all").json() if i["name"] == name))


def test_the_overview_carries_no_minimum_edit_control(session: TestClient):
    """R3 "The stock overview keeps the read-only minimum surface" (openspec/
    changes/ingredient-minimum-entry/specs/ingredient-minimum/spec.md):

    > The stock overview SHALL keep showing every item's minimum, its low-stock
    > badge and the low-items-first ordering. It SHALL NOT carry a control that
    > changes a minimum; the ingredient's page is the minimum's edit surface.

    The read-only surface stays pinned elsewhere in this file: the balance-table
    tests pin the Minimum column and the server-decided badges, the ordering
    tests pin low-items-first, and the T008 name-link tests pin the way to the
    edit surface — the item's name links to its page, where the minimum is
    recorded. What this test pins is the other half of R3: the absence of every
    control the "Set a minimum" card carried — no `edit-picker` form, no
    `data-kind="edit"` form, no "Save minimum" button.

    RED until task 2.2 lands: `stock.html` loses the card and `app.js` the
    picker sync. Today the page still carries the card, so each assertion below
    fails.
    """
    page = session.get("/stock").text
    assert "edit-picker" not in page, (
        "the overview still carries the edit-picker minimum card — the minimum "
        "is recorded from the ingredient's page (R3)"
    )
    assert 'data-kind="edit"' not in page, (
        'the overview still carries a data-kind="edit" form — /stock offers no '
        "minimum-edit control (R3)"
    )
    assert "Save minimum" not in page, (
        'the overview still carries a "Save minimum" button — /stock offers no '
        "minimum-edit control (R3)"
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
#
# Feature 006 (T009, research R6): the display-unit FORM markup moved out of the
# `/stock` rows to its sole home on the ingredient details page; the form-markup
# assertion migrated to `tests/integration/test_ingredient_details_ui.py`. What
# stays here pins the endpoint behavior and that `/stock` keeps RENDERING balances
# and history in the preferred unit — both independent of where the form lives.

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
    """The movement log prints the movement in the unit the balance is shown in."""
    butter_id = next(i["id"] for i in session.get("/api/ingredients?low_stock=all").json() if i["name"] == "Butter")
    session.post(f"/api/ingredients/{butter_id}/receipts", json={"quantity": "3.250", "unit_cost": "5.40"}, headers=ORIGIN)
    session.patch(f"/api/ingredients/{butter_id}", json={"display_unit": "g"}, headers=ORIGIN)

    api_rows = session.get(f"/api/ingredients/{butter_id}/movements").json()
    printed = _log_for(session.get("/stock").text, butter_id)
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


# --- T008: US2 — the balance-table name is the link to the details page (FR-006) ---
#
# The per-ingredient history panels removed by T006 carried the details link in
# their item head; US2 moves that link into the balance table, where the ingredient
# name in every `tr.stock-row` `td.name` becomes exactly one anchor pointing at that
# ingredient's details route (the same route the movement log's `a.movement-item`
# already uses, research R6). RED until stock.html wraps `{{ row.name }}` in the
# link: today `td.name` prints the bare name, so no anchor is found.

HTML_ACCEPT = {"Accept": "text/html"}
H1_RE = re.compile(r"<h1[^>]*>(.*?)</h1>", re.DOTALL)
BALANCE_RE = re.compile(r'<p class="balance">(.*?)</p>', re.DOTALL)
# The balance row's opening tag with its `data-ingredient-id` captured (the id the
# name link must point at) and the row's cells; attribute-order agnostic like ROW_RE.
STOCK_ROW_RE = re.compile(r'<tr class="stock-row[^"]*"([^>]*)>(.*?)</tr>', re.DOTALL)
ROW_ID_RE = re.compile(r'data-ingredient-id="(\d+)"')
NAME_CELL_RE = re.compile(r'<td[^>]*class="name"[^>]*>(.*?)</td>', re.DOTALL)
NAME_LINK_RE = re.compile(r'<a\b[^>]*href="/ingredients/(\d+)"[^>]*>(.*?)</a>', re.DOTALL)


def _stock_figure(page: str, ingredient_id: int) -> str:
    """The /stock row's quantity cell for one id — the only figure a page may print."""
    for row_attrs, cells in STOCK_ROW_RE.findall(page):
        match = ROW_ID_RE.search(row_attrs)
        if match is None or int(match.group(1)) != ingredient_id:
            continue
        cell = re.search(r'<td[^>]*class="quantity"[^>]*>(.*?)</td>', cells, re.DOTALL)
        assert cell is not None, f"/stock row for {ingredient_id} has no quantity cell"
        return " ".join(cell.group(1).split())
    raise AssertionError(f"no /stock row for ingredient {ingredient_id}")


def _name_links(page: str) -> list[tuple[int, str, str]]:
    """(ingredient id, href, link text) for every balance-table name cell, in printed order.

    US2 (T008): each `td.name` wraps the stored name in exactly one link to that
    ingredient's details page; the href must point at the row's own
    `data-ingredient-id`. A name cell with no single such anchor is a contract
    violation, so this helper asserts rather than skipping it.
    """
    links: list[tuple[int, str, str]] = []
    for row_attrs, cells in STOCK_ROW_RE.findall(page):
        match = ROW_ID_RE.search(row_attrs)
        assert match is not None, f"stock row carries no data-ingredient-id: {row_attrs!r}"
        ingredient_id = int(match.group(1))
        name_cell = NAME_CELL_RE.search(cells)
        assert name_cell is not None, f"stock row {ingredient_id} has no td.name cell"
        anchors = NAME_LINK_RE.findall(name_cell.group(1))
        assert len(anchors) == 1, (
            f"td.name for ingredient {ingredient_id} must wrap the name in exactly one "
            f"details link, found {len(anchors)}: {name_cell.group(1)!r}"
        )
        linked_id, text = anchors[0]
        assert linked_id == str(ingredient_id), (
            f"the name link for row {ingredient_id} points at /ingredients/{linked_id}, "
            f"not /ingredients/{ingredient_id}"
        )
        links.append((ingredient_id, f"/ingredients/{linked_id}", " ".join(text.split())))
    return links


def test_every_balance_row_links_its_name_to_the_details_page(session: TestClient):
    """US2 / FR-006: every `tr.stock-row` `td.name` is exactly one link to that ingredient's details page, with the stored name as its text."""
    stored = {int(item["id"]): item["name"] for item in session.get("/api/ingredients?low_stock=all").json()}
    links = _name_links(session.get("/stock").text)
    assert links, "the balance table printed no rows to link"
    assert {ingredient_id for ingredient_id, _, _ in links} == set(stored), (
        "every ingredient row must carry a name link to its details page"
    )
    for ingredient_id, href, text in links:
        assert href == f"/ingredients/{ingredient_id}", f"name link for {ingredient_id} is {href}"
        assert text == stored[ingredient_id], (
            f"the name link text must be the stored name {stored[ingredient_id]!r}, got {text!r}"
        )


def test_following_a_balance_row_name_link_opens_that_ingredient(session: TestClient):
    """US2 / FR-006: the name link lands on the details page naming the ingredient, its balance, and its ledger."""
    flour_id = next(int(i["id"]) for i in session.get("/api/ingredients?low_stock=all").json() if i["name"] == "Flour")
    receipt = session.post(
        f"/api/ingredients/{flour_id}/receipts",
        json={"quantity": "2.000", "unit_cost": "1.50"},
        headers=ORIGIN,
    )
    assert receipt.status_code == 201, receipt.text
    movement_id = int(receipt.json()["id"])

    stock_page = session.get("/stock").text
    href = next(link for ingredient_id, link, _ in _name_links(stock_page) if ingredient_id == flour_id)
    details = session.get(href, headers=HTML_ACCEPT)
    assert details.status_code == 200, f"following the name link {href}: {details.status_code} {details.text}"

    h1 = H1_RE.search(details.text)
    assert h1 is not None and h1.group(1).strip() == "Flour", f"details <h1> is not the ingredient name: {h1 and h1.group(1)!r}"

    figure = _stock_figure(stock_page, flour_id)
    balance = BALANCE_RE.search(details.text)
    assert balance is not None, "the details page prints no balance line"
    assert figure in balance.group(1), (
        f"the balance line {balance.group(1)!r} must print the /stock figure {figure!r}"
    )

    ledger = re.search(r'<ol class="history">.*?</ol>', details.text, re.DOTALL)
    assert ledger is not None, "the details page renders no ledger for an ingredient with movements"
    assert f'data-movement-id="{movement_id}"' in ledger.group(0), "the recorded movement is missing from the ledger"


# --- T010: US3 — FR-007 regression pin: the log replaces the panels, nothing else ---
#
# FR-007 pins that feature 007 touched only the history section: the balance
# table's columns (ingredient, on hand, minimum, status), the low-stock badges,
# the filter controls, and the movement-entry card must render exactly as they
# did before the global log arrived (the minimum card has since left the page —
# ingredient-minimum R3; its absence is pinned by the test above). `TestClient` runs no
# JavaScript, so acceptance scenario 3 ("expanding reveals the list, collapsing
# hides it") is pinned at the DOM level: the log's `<details>` carries no
# `open` attribute — collapsed is the default, which is what hides the list —
# while its `ol.history` rows stay in the markup, which is what an expand
# reveals.

THEAD_RE = re.compile(r"<thead>(.*?)</thead>", re.DOTALL)
TH_RE = re.compile(r"<th[^>]*>(.*?)</th>", re.DOTALL)
BADGE_RE = re.compile(r'<span class="badge (low|ok)"[^>]*>([^<]*)</span>')
STOCK_FILTER_RE = re.compile(r'<input\b[^>]*id="stock-filter"[^>]*>')
SUBMIT_RE = re.compile(r'<button type="submit">([^<]*)</button>')


def test_the_balance_table_columns_and_low_stock_badges_are_unchanged(session: TestClient):
    """FR-007 / scenario 2: the four columns and the server-decided badges survive the log rewrite."""
    page = session.get("/stock").text

    thead = THEAD_RE.search(page)
    assert thead is not None, "the balance table lost its header row"
    headers = [" ".join(text.split()) for text in TH_RE.findall(thead.group(1))]
    assert headers == ["Ingredient", "On hand", "Minimum", "Status"], f"the columns changed: {headers}"

    rows = _rows(page)
    assert rows, "the balance table printed no rows"
    low_by_name = {
        item["name"]: Decimal(item["quantity"]) < Decimal(item["min_stock_quantity"])
        for item in session.get("/api/ingredients?low_stock=all").json()
    }
    for row in rows:
        cells = [field for field in row if field != "classes"]
        assert cells == ["name", "quantity", "minimum", "status"], (
            f"row {row.get('name')!r} has the cells {cells}, not the pinned four in order"
        )
        badges = BADGE_RE.findall(row["status"])
        assert len(badges) == 1, f"exactly one badge per status cell, found {badges!r}"
        badge_class, badge_text = badges[0]
        is_low = "is-low" in row["classes"]
        assert is_low == low_by_name[row["name"]], (
            f"the is-low class for {row['name']!r} disagrees with the stored figures"
        )
        assert badge_class == ("low" if is_low else "ok"), (
            f"badge class for {row['name']!r} must follow the stored figures, got {badge_class!r}"
        )
        assert badge_text == ("Low stock" if is_low else "Enough"), (
            f"badge text for {row['name']!r}: {badge_text!r}"
        )


def test_the_filter_controls_and_the_movement_card_are_unchanged(session: TestClient):
    """FR-007: the name filter, the low-stock toggle, and the movement card keep their markup.

    The minimum card used to be pinned here too; it has left `/stock`
    (ingredient-minimum R3), and its absence is pinned by the test above.
    """
    page = session.get("/stock").text

    filter_tag = STOCK_FILTER_RE.search(page)
    assert filter_tag is not None, "the #stock-filter control is gone"
    tag = filter_tag.group(0)
    assert 'type="search"' in tag, f"the name filter must stay a search input: {tag}"
    assert "name=" not in tag, f"the filter must never become a write field: {tag}"
    low_only = LOW_ONLY_RE.search(page)
    assert low_only is not None, "the low-stock toggle is gone"
    assert 'type="checkbox"' in low_only.group(0) and "name=" not in low_only.group(0), (
        f"the toggle must stay a nameless checkbox: {low_only.group(0)}"
    )

    cards = MOVEMENT_CARD_RE.findall(page)
    assert len(cards) == 1, "exactly one movement-entry card"
    body = cards[0]
    assert '<select id="movement-ingredient"' in body and '<select id="movement-type"' in body, (
        "the movement card lost its ingredient/type pickers"
    )
    type_select = TYPE_SELECT_RE.search(body)
    assert type_select is not None, "the movement card lost its type select"
    assert TYPE_OPTION_RE.findall(type_select.group(1)) == ["receipts", "waste", "corrections"], (
        "the movement kinds changed"
    )
    groups = FIELD_GROUP_RE.findall(body)
    assert [kind for kind, _ in groups] == ["receipts", "waste", "corrections"], f"field groups: {groups}"
    for kind, inner in groups:
        assert set(INPUT_RE.findall(inner)) == CONTRACT_FIELDS[kind], (
            f"the {kind} field group no longer carries exactly the endpoint payload keys"
        )
    assert "Record movement" in SUBMIT_RE.findall(body), "the movement card lost its submit button"


def test_the_collapsed_log_holds_its_history_in_the_markup_for_expand_and_collapse(session: TestClient):
    """FR-007 / scenario 3 at the DOM level: no `open` hides the list, the rows in the markup reveal it."""
    butter_id = next(i["id"] for i in session.get("/api/ingredients?low_stock=all").json() if i["name"] == "Butter")
    movement_id = _record(session, "receipts", butter_id, {"quantity": "1.000", "total_cost": "5.00"})

    page = session.get("/stock").text
    tag = DETAILS_TAG_RE.search(page)
    assert tag is not None, "the log is a <details> directly after <h2>Movement log</h2>"
    assert not re.search(r"\bopen\b", tag.group(1)), (
        f"the log must be collapsed by default — no `open`: <details{tag.group(1)}>"
    )
    section = MOVEMENT_LOG_RE.search(page)
    assert section is not None, "the movement log section is gone"
    history = HISTORY_RE.search(section.group(1))
    assert history is not None, "the collapsed log dropped its ol.history from the markup"
    printed = MOVEMENT_RE.findall(history.group(1))
    assert printed, "expanding must reveal movement rows; the collapsed DOM holds none"
    assert movement_id in {int(move_id) for move_id, _, _ in printed}, (
        "the recorded movement must sit in the collapsed log's DOM so expanding reveals it"
    )


# --- ui-display-language task 1.1 (F9): the heading levels run unbroken ---

HEADING_RE = re.compile(r"<h([1-6])[^>]*>(.*?)</h\1>", re.DOTALL)


def _headings(page: str) -> list[tuple[int, str]]:
    """The page's headings as `(level, text)` pairs in document order."""
    return [(int(level), TAG_RE.sub("", text).strip()) for level, text in HEADING_RE.findall(page)]


def test_the_stock_page_headings_run_in_unbroken_level_order(session: TestClient):
    """F9: the stock page's headings must never skip a level.

    The page opens at h1 "Stock overview"; the add-ingredient form, the
    movement card and the movement log are its sections and open at h2. The
    form used to open at h3 — an h1 → h3 skip that reads as a missing level
    to assistive technology and to any outline reader.
    """
    headings = _headings(session.get("/stock").text)
    assert headings == [
        (1, "Stock overview"),
        (2, "Add an ingredient"),
        (2, "Record a movement"),
        (2, "Movement log"),
    ], f"the rendered heading levels are not the pinned sequence: {headings}"
    for (prev_level, _), (level, text) in itertools.pairwise(headings):
        assert level <= prev_level + 1, f"heading skip: h{prev_level} followed by h{level} ({text!r})"
