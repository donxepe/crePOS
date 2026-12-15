"""Integration coverage for the production entry page (T037; FR-008, FR-003, SC-002).

Everything here is asserted through the HTTP boundary — no service call, no SQL —
on the two things the page can be held to at that boundary:

* the page writes through the API. `GET /production` requires a staff session and
  its form posts JSON to `POST /api/production` (INV-1: there is no page-only write
  route), so the run is validated by the same V-1 check that refuses an API client
  (spec US3 scenario 2);
* what the page prints is what was stored. Every quantity, unit cost, line cost and
  total on the log comes from `services/production.py::production_row` — the
  renderer `GET /api/production` uses — and the on-hand strip from
  `services/stock.py::list_stock`, the rows `GET /api/ingredients` returns, so a
  screen figure cannot "quietly differ" from the booked movement (INV-1, INV-5,
  INV-6, SC-002). The round-up residue of a fractional batch is printed, not
  truncated (Scenario H).

T012 (feature 003) adds two checks on the same boundary:

* research R13 / contracts/pages.md §5: "plate counts stay `type="number" min="1"`" —
  the plate field keeps its number semantics through the responsive rewrite;
* FR-014 / FR-012 / contracts/pages.md §4: "see the ingredient quantities that will
  be deducted before it is recorded" and "MUST NOT present a figure computed in the
  browser". The deduction preview is therefore markup in the `GET /production`
  response itself — `TestClient` runs no JavaScript, so a preview assembled by the
  page's script would not appear here at all — and its figures are the stored
  recipe-line quantities the API reports, never a browser-side derivation.

Isolation (Principle III): every test gets its own database in `tmp_path`.

Provided by the rewrite (T013): `tr.preview-line[data-recipe-id][data-ingredient-id]`
rows with `td.name` and `td.quantity` cells, one per line of every dish's current
version, rendered server-side from `services/recipes.py::recipe_catalog` (whose
`lines` carry `name`, `unit_of_measure` and `quantity_per_batch` exactly as
`GET /api/recipes` reports them) and printed on the page before any submit.
The page now extends `base.html` and carries no inline `<style>`/`<script>`
(contracts/pages.md §2): submission, the shortfall list and the unit a shortfall
row is quoted in are owned by `/static/app.js`, which reads the unit from the
on-hand strip's printed text — so the page-level assertions below pin the markup
hooks, not a page-specific script constant.
"""

import re
from typing import TypedDict

from fastapi.testclient import TestClient

from app.ui.display import human_time, iso_time

BASE_URL = "http://testserver"  # TestClient's own host: the Origin the guard accepts
ORIGIN = {"Origin": BASE_URL}
# The machine hook every printed timestamp must carry (ui-display-language).
TIME_HOOK_RE = re.compile(r'<time[^>]*datetime="([^"]+)"[^>]*>([^<]+)</time>')
CREPE_NAME = "Crêpe Classique"
# quickstart Scenario B: 30 plates of the seeded 20-plate recipe (1.5 batches) at the
# seeded prices — the quantities as they printed on the page, unit included.
CREPE_PLATES = 30
SCENARIO_B_TOTAL = "3.06"
SCENARIO_B_LINES = {"Flour": "1.500 kg", "Milk": "0.600 L", "Butter": "0.300 kg", "Sugar": "0.150 kg"}

FORM_RE = re.compile(r'<form class="production" action="([^"]+)" data-method="([A-Z]+)">(.*?)</form>', re.DOTALL)
OPTION_RE = re.compile(r'<option value="(\d+)" data-batch="(\d+)">(.*?)</option>', re.DOTALL)
BALANCE_RE = re.compile(r'<tr class="balance-row[^"]*" data-ingredient-id="(\d+)">(.*?)</tr>', re.DOTALL)
RUN_RE = re.compile(r'<article class="run" data-entry-id="(\d+)">(.*?)</article>', re.DOTALL)
RUN_HEAD_RE = re.compile(r"<h3>(\d+) plate\(s\) of (.*?)</h3>.*?against version (\d+) of the recipe.*?total cost <strong>(.*?)</strong>", re.DOTALL)
RUN_LINE_RE = re.compile(
    # Attribute-order agnostic: the rewrite adds presentation-only
    # `data-label` to cells (contracts/pages.md §4, research R5).
    r'<tr class="run-line" data-ingredient-id="\d+">\s*<td[^>]*class="name"[^>]*>(.*?)</td>\s*'
    r'<td[^>]*class="quantity"[^>]*>(.*?)</td>\s*<td[^>]*class="money"[^>]*>(.*?)</td>\s*<td[^>]*class="money"[^>]*>(.*?)</td>',
    re.DOTALL,
)
FULL_LOG_LINK_RE = re.compile(r'<a href="/api/production">full log</a>')
PLATES_INPUT_RE = re.compile(r'<input[^>]*name="plates"[^>]*>')
# Attribute-order agnostic: the rewrite may put the data-* ids before or after class.
PREVIEW_ROW_RE = re.compile(r'<tr([^>]*class="preview-line"[^>]*)>(.*?)</tr>', re.DOTALL)


class RunCard(TypedDict):
    entry_id: int
    plates: int
    dish: str
    version: int
    total_cost: str
    lines: list[tuple[str, str, str, str]]  # (name, quantity, unit cost, line cost)


def _form_body(page: str) -> str:
    form = FORM_RE.search(page)
    assert form is not None, "the production page renders no run form"
    return form.group(3)


def _picker(page: str) -> dict[int, str]:
    """The dish picker as `{recipe_id: option text}`."""
    return {int(recipe_id): " ".join(text.split()) for recipe_id, _, text in OPTION_RE.findall(page)}


def _balances(page: str) -> dict[int, tuple[str, str]]:
    """The on-hand strip as `{ingredient_id: ("8.500 kg", badge)}`."""
    rows = {}
    for ingredient_id, body in BALANCE_RE.findall(page):
        quantity = re.search(r'<td[^>]*class="quantity"[^>]*>(.*?)</td>', body).group(1)
        badge = re.search(r'<span class="badge (\w+)">', body).group(1)
        rows[int(ingredient_id)] = (quantity, badge)
    return rows


def _preview(page: str) -> dict[tuple[int, int], tuple[str, str]]:
    """The deduction preview as `{(recipe_id, ingredient_id): (name, "0.500 kg")}`."""
    rows = {}
    for attrs, body in PREVIEW_ROW_RE.findall(page):
        recipe_id = int(re.search(r'data-recipe-id="(\d+)"', attrs).group(1))
        ingredient_id = int(re.search(r'data-ingredient-id="(\d+)"', attrs).group(1))
        cells = dict(re.findall(r'<td[^>]*class="(\w+)"[^>]*>(.*?)</td>', body, re.DOTALL))
        rows[(recipe_id, ingredient_id)] = (
            " ".join(cells["name"].split()),
            " ".join(cells["quantity"].split()),
        )
    return rows


def _runs(page: str) -> list[RunCard]:
    """Every log card, in the order the page prints them."""
    cards = []
    for entry_id, body in RUN_RE.findall(page):
        head = RUN_HEAD_RE.search(body)
        cards.append(
            {
                "entry_id": int(entry_id),
                "plates": int(head.group(1)),
                "dish": head.group(2),
                "version": int(head.group(3)),
                "total_cost": head.group(4),
                "lines": RUN_LINE_RE.findall(body),
            }
        )
    return cards


def _recipe_id(session: TestClient, name: str = CREPE_NAME) -> int:
    return next(dish["id"] for dish in session.get("/api/recipes").json() if dish["name"] == name)


def _ingredient_id(session: TestClient, name: str) -> int:
    return next(item["id"] for item in session.get("/api/ingredients?low_stock=all").json() if item["name"] == name)


def _log_page(session: TestClient) -> str:
    return session.get("/production").text


# --- the page and its write path (INV-1, FR-003) ---

def test_the_production_page_is_not_public(client: TestClient):
    response = client.get("/production")
    assert response.status_code == 401, response.text
    assert response.json()["error"]["code"] == "UNAUTHORIZED", response.text


def test_the_page_is_an_html_screen_with_a_dish_and_a_plate_count(session: TestClient):
    response = session.get("/production")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/html"), response.headers["content-type"]

    body = _form_body(response.text)
    assert 'name="recipe_id"' in body, "the form must let the cook pick the dish"
    assert 'name="plates"' in body, "the form must take the plate count"
    assert CREPE_NAME in response.text, "the seeded dish is in the picker"
    assert "20 plate(s) per batch" in response.text, "the batch size the plates are divided by is shown"


def test_the_form_posts_to_the_production_api_and_no_page_write_route(session: TestClient):
    page = session.get("/production").text
    action, method = FORM_RE.search(page).group(1), FORM_RE.search(page).group(2)
    assert (action, method) == ("/api/production", "POST"), (
        f"the page writes through {action} {method}; the contract's endpoint is POST /api/production (INV-1)"
    )
    assert "action=\"/production\"" not in page, "the page has no page-only write route"


def test_the_picker_prints_the_api_current_version_field_by_field(session: TestClient):
    picker = _picker(session.get("/production").text)
    api = session.get("/api/recipes").json()

    assert set(picker) == {dish["id"] for dish in api}, "every dish in the API is in the picker"
    for dish in api:
        text = picker[dish["id"]]
        assert text.startswith(dish["name"])
        assert f"version {dish['version']}" in text
        assert f"{dish['plates_per_batch']} plate(s) per batch" in text
        assert f"{dish['cost_per_plate']} EUR per plate" in text, f"{dish['name']}: {text!r} vs API {dish['cost_per_plate']}"


def test_the_on_hand_strip_prints_the_api_balances(session: TestClient):
    printed = _balances(session.get("/production").text)
    api = session.get("/api/ingredients?low_stock=all").json()

    assert set(printed) == {item["id"] for item in api}, "every ingredient the API lists is on the strip"
    for item in api:
        quantity, badge = printed[item["id"]]
        assert quantity == f"{item['quantity']} {item['unit_of_measure']}", f"{item['name']}: {quantity!r} vs {item['quantity']!r}"
        assert badge == ("low" if item["is_low_stock"] else "ok")


# --- the run, as the page prints it (FR-008, INV-5, SC-002) ---

def test_nothing_logged_yet_until_a_run_exists(session: TestClient):
    page = session.get("/production").text
    assert "Nothing logged yet" in page
    assert not _runs(page)


def test_a_logged_run_is_printed_field_by_field_like_the_api_entry(session: TestClient):
    recipe_id = _recipe_id(session)
    logged = session.post(
        "/api/production", json={"recipe_id": recipe_id, "plates": CREPE_PLATES}, headers=ORIGIN
    )
    assert logged.status_code == 201, logged.text

    entry = logged.json()
    card = _runs(_log_page(session))[0]
    assert card["entry_id"] == entry["id"]
    assert card["plates"] == entry["plates"]
    assert card["dish"] == entry["recipe_name"]
    assert card["version"] == entry["version"]
    assert card["total_cost"] == f"{SCENARIO_B_TOTAL} EUR", (
        f"page {card['total_cost']} vs API {entry['total_cost']} (Scenario B's hand-calculated total)"
    )

    printed = {name: (quantity, unit_cost, line_cost) for name, quantity, unit_cost, line_cost in card["lines"]}
    for line in entry["lines"]:
        quantity, unit_cost, line_cost = printed[line["name"]]
        assert quantity == f"{line['quantity_used']} {line['unit_of_measure']}"
        assert unit_cost == f"{line['unit_cost']} EUR"
        assert line_cost == f"{line['line_cost']} EUR"
    assert {name: quantity for name, quantity, _, _ in card["lines"]} == SCENARIO_B_LINES

    # The total on screen is the sum of the printed line costs, not a separate figure.
    cents = sum(int(line_cost.split()[0].replace(".", "")) for _, _, _, line_cost in card["lines"])
    assert cents == int(entry["total_cost"].replace(".", ""))


def test_the_logged_instant_carries_its_machine_hook(session: TestClient):
    """ui-display-language "Staff screens render timestamps in kitchen language":
    the production log's logged instant prints in kitchen form *and* travels in a
    `<time datetime>` hook, so a reader's browser can re-print it in their own zone."""
    recipe_id = _recipe_id(session)
    logged = session.post(
        "/api/production", json={"recipe_id": recipe_id, "plates": CREPE_PLATES}, headers=ORIGIN
    )
    assert logged.status_code == 201, logged.text
    entry = logged.json()
    hook = TIME_HOOK_RE.search(_log_page(session))
    assert hook is not None, "the logged instant carries no <time datetime> hook"
    assert hook.group(1) == iso_time(entry["created_at"]), (
        f"the hook carries {hook.group(1)!r}, the API's instant is {entry['created_at']!r}"
    )
    assert hook.group(2) == human_time(entry["created_at"]), (
        f"the text reads {hook.group(2)!r}, not the kitchen form of {entry['created_at']!r}"
    )


def test_the_run_shows_the_balance_it_left_on_the_shelf(session: TestClient):
    recipe_id = _recipe_id(session)
    session.post("/api/production", json={"recipe_id": recipe_id, "plates": CREPE_PLATES}, headers=ORIGIN)

    printed = _balances(_log_page(session))
    for name, expected in (("Flour", "8.500 kg"), ("Milk", "3.400 L"), ("Butter", "1.700 kg"), ("Sugar", "0.850 kg")):
        ingredient_id = _ingredient_id(session, name)
        assert printed[ingredient_id][0] == expected, f"{name}: page {printed[ingredient_id][0]!r} vs {expected}"
    # Butter (1.700 against a 1.500 minimum) is still above it; nothing is misbadged
    # because of the run.
    assert printed[_ingredient_id(session, "Butter")][1] == "ok"


def test_a_fractional_batch_prints_the_rounded_up_quantity_not_the_truncated_share(session: TestClient):
    # Scenario H: 1 plate of a 3-plate batch. ceil(100 g / 3) = 33.334 g, ceil(0.400 L / 3)
    # = 0.134 L. A truncated share would print 33.333 / 0.133 — the page prints the
    # quantity the movement booked (INV-6).
    created = session.post(
        "/api/recipes",
        json={
            "name": "Single plate",
            "plates_per_batch": 3,
            "selling_price": "3.00",
            "lines": [
                {"ingredient_id": _ingredient_id(session, "Flour"), "quantity_per_batch": "0.100"},
                {"ingredient_id": _ingredient_id(session, "Milk"), "quantity_per_batch": "0.400"},
            ],
        },
        headers=ORIGIN,
    )
    assert created.status_code == 201, created.text
    recipe_id = created.json()["id"]

    session.post("/api/production", json={"recipe_id": recipe_id, "plates": 1}, headers=ORIGIN)
    quantities = {name: quantity for name, quantity, _, _ in _runs(_log_page(session))[0]["lines"]}
    assert quantities["Flour"] == "0.033 kg", quantities["Flour"]  # 33 334 mg: the 3 dp rendering
    assert quantities["Milk"] == "0.134 L", quantities["Milk"]

    # The ledger behind the same run carries the identical quantity, in minor units.
    milk = _ingredient_id(session, "Milk")
    movements = session.get(f"/api/ingredients/{milk}/movements").json()
    booked = [row for row in movements if row["type"] == "PRODUCTION_USAGE"]
    assert len(booked) == 1
    assert booked[0]["quantity_signed"] == "-0.134"


def test_the_log_prints_newest_first(session: TestClient):
    recipe_id = _recipe_id(session)
    for plates in (10, 20):
        session.post("/api/production", json={"recipe_id": recipe_id, "plates": plates}, headers=ORIGIN)

    cards = _runs(_log_page(session))
    assert [card["plates"] for card in cards] == [20, 10], [card["plates"] for card in cards]
    assert [card["entry_id"] for card in cards] == sorted((card["entry_id"] for card in cards), reverse=True)


def test_an_old_run_stays_printed_with_the_version_and_prices_it_was_logged_at(session: TestClient):
    recipe_id = _recipe_id(session)
    session.post("/api/production", json={"recipe_id": recipe_id, "plates": 20}, headers=ORIGIN)
    # Butter goes up: the old entry must still print the price it was booked at.
    session.post(
        f"/api/ingredients/{_ingredient_id(session, 'Butter')}/receipts",
        json={"quantity": "1.000", "unit_cost": "10.00"},
        headers=ORIGIN,
    )
    # And the recipe moves on to a second version: the entry keeps version 1.
    session.post(
        f"/api/recipes/{recipe_id}",
        json={
            "name": CREPE_NAME,
            "plates_per_batch": 20,
            "selling_price": "3.00",
            "lines": [{"ingredient_id": _ingredient_id(session, "Flour"), "quantity_per_batch": "1.200"}],
        },
        headers=ORIGIN,
    )

    card = _runs(_log_page(session))[-1]
    assert card["version"] == 1
    butter_line = next(line for line in card["lines"] if line[0] == "Butter")
    assert butter_line[1] == "0.200 kg"
    assert butter_line[2] == "5.00 EUR", f"the printed unit cost moved: {butter_line}"
    assert butter_line[3] == "1.00 EUR"


def test_the_cap_links_the_older_runs_instead_of_dropping_them(session: TestClient):
    recipe_id = _recipe_id(session)
    runs = 21
    for _ in range(runs):
        session.post("/api/production", json={"recipe_id": recipe_id, "plates": 1}, headers=ORIGIN)

    page = _log_page(session)
    cards = _runs(page)
    assert len(cards) == 20, f"the page prints {len(cards)} of {runs} runs"
    assert f"{runs - len(cards)} older run(s)" in page, "the older runs are named, not hidden"
    assert FULL_LOG_LINK_RE.search(page), "the full log is one link away"
    assert len(session.get("/api/production").json()) == runs


def test_the_409_returns_the_shortfall_rows_the_page_lists(session: TestClient):
    """The 409 the shared submit handler turns into the shortfall list (spec US3 scenario 2).

    The list is filled by `/static/app.js` from the contract's `details` rows, so
    what can be asserted at the HTTP boundary is the shape that script is written
    against: the `ul.shortfall` hook inside the form, one `details` row per short
    ingredient with `name`, `required` and `available`, and the ingredient's unit
    printed on its on-hand row — the text the script quotes the shortfall line in
    ("needs 10.000 kg, only 8.500 kg on hand").
    """
    recipe_id = _recipe_id(session)
    refused = session.post(
        "/api/production", json={"recipe_id": recipe_id, "plates": 201}, headers=ORIGIN
    )
    assert refused.status_code == 409, refused.text
    error = refused.json()["error"]
    assert error["code"] == "INSUFFICIENT_STOCK"

    page = _log_page(session)
    assert 'class="shortfall"' in _form_body(page), (
        "the form carries the ul.shortfall hook the shared script fills (contracts §4)"
    )
    printed_units = {
        int(ingredient_id): re.search(r'<td[^>]*class="quantity"[^>]*>(.*?)</td>', body).group(1)
        for ingredient_id, body in BALANCE_RE.findall(page)
    }
    for row in error["details"]:
        assert {"ingredient_id", "name", "available", "required"} <= set(row), row
        # `/static/app.js` quotes each shortfall row in the unit printed on the
        # ingredient's on-hand row; the values themselves are never reformatted.
        assert printed_units[row["ingredient_id"]].split()[-1] in ("kg", "L", "pieces"), row
    assert _runs(page) == [], "the refused run wrote nothing: the log is still empty"


# --- T012: the plate field and the server-rendered deduction preview (R13, FR-014, FR-012) ---

def test_the_plate_field_stays_a_number_field_with_a_minimum_of_one(session: TestClient):
    """R13 / pages.md §5: "plate counts stay `type="number" min="1"`" through the rewrite."""
    tag = PLATES_INPUT_RE.search(_form_body(session.get("/production").text))
    assert tag is not None, "the run form must take a plate count"
    attrs = tag.group(0)
    assert 'type="number"' in attrs, f"the plate field must stay a number field: {attrs}"
    assert 'min="1"' in attrs, f"the plate field must refuse zero plates: {attrs}"


def test_the_deduction_preview_is_markup_in_the_response_not_a_browser_computation(session: TestClient):
    """FR-014 / FR-012: the quantities that will be deducted are printed before submit.

    `TestClient` executes no JavaScript, so every figure asserted here is markup the
    server sent: a preview assembled by the page's script would not appear in the
    response at all. The figures must be the stored recipe-line quantities — the same
    ones `GET /api/recipes` reports from `recipe_catalog` — not a page-side derivation.
    """
    page = session.get("/production").text
    preview = _preview(page)
    api = session.get("/api/recipes").json()

    expected = {
        (dish["id"], line["ingredient_id"]): (
            line["name"],
            f"{line['quantity_per_batch']} {line['unit_of_measure']}",
        )
        for dish in api
        for line in dish["lines"]
    }
    assert preview, "the seeded recipe must contribute preview rows"
    assert preview == expected, f"preview {preview} vs API {expected}"


def test_every_dish_carries_a_server_rendered_preview_block(session: TestClient):
    """The preview is markup for every dish; `app.js` reveals only the selected one.

    The server renders every dish's lines (so a browser with no JS still sees them, and
    the figures are never computed client-side, FR-012). The per-dish `hidden` toggle is
    a presentation choice owned by the shared script.
    """
    page = session.get("/production").text
    api = session.get("/api/recipes").json()
    for dish in api:
        assert f'<article class="preview" data-recipe-id="{dish["id"]}"' in page, (
            f"dish {dish['id']} must carry a server-rendered preview block"
        )


def test_the_preview_reveal_is_owned_by_the_shared_script(session: TestClient):
    """One script for all pages (§2): the dish-change toggle lives in `/static/app.js`.

    It only flips `hidden` on the `article.preview[data-recipe-id]` blocks; no figure is
    computed there (FR-012).
    """
    script = session.get("/static/app.js").text
    assert "article.preview[data-recipe-id]" in script, "app.js must hide the non-selected dish's preview"
    assert 'select[name="recipe_id"]' in script, "app.js must react to the dish picker"
