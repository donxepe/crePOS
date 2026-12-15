"""Integration coverage for the recipe editor and its version history (T030).

SC-004: "A new dish can be added by data entry alone, with no developer contact."
At the HTTP boundary that means every field SC-004 names — dish name, plates per
batch, selling price, ingredient lines — is on a server-rendered page, and the only
thing the page does on submit is call the recipe endpoints themselves:

* `GET /recipes` lists each dish with the current version's cost and margin, and
  `GET /recipes/{id}` shows that dish's editable fields plus its whole version
  history with the in-force version marked (FR-006, FR-010, FR-011);
* every figure printed is the API's own, from `services/recipes.py::version_summary`
  and `recipe_header`, so screen and JSON cannot disagree (SC-002);
* a save through the editor appends version N+1 and never edits version N: the page
  still prints version N's quantities, and marks the newest as current (INV-3);
* each historical version is costed at its own `created_at`, so a later price change
  moves only the catalog row (research R4);
* an ingredient nobody has ever bought is refused before anything is written, and
  the picker says so in its label, naming the ingredient (FR-014).

T014 (feature 003) adds one check on the same boundary, pinning the data-model
validation table row verbatim:

* "Unknown recipe id | `NOT_FOUND` 404 | For an HTML request the page still must not
  show a raw envelope: states the dish is unknown and links back to the catalogue"
  (specs/003-responsive-ui/data-model.md; contracts/pages.md §1: "unknown id → page
  states the dish is unknown"). A browser navigation sends `Accept: text/html` and
  gets that page; the envelope path is unchanged for everything else — research R2
  pins the no-`Accept` request (`TestClient` sends none) to the `404` `NOT_FOUND`
  envelope, one of the five assertions that must stay green.

Isolation (Principle III): every test gets its own database in `tmp_path`.

RED until T016 exists: `src/app/ui/recipes.py::recipe_editor` must answer
`GET /recipes/{recipe_id}` with `Accept: text/html` and an id that has no stored dish
with a `200` `text/html` page that states the dish is unknown and carries a link to
`/recipes`; the same request without `Accept` keeps raising `DomainError(NOT_FOUND)`,
rendered as the `404` envelope exactly as today.
"""

import re
from typing import TypedDict

from fastapi.testclient import TestClient

from app.ui.display import human_time, iso_time

BASE_URL = "http://testserver"  # TestClient's own host: the Origin the guard accepts
ORIGIN = {"Origin": BASE_URL}

# The machine hook every printed timestamp must carry (ui-display-language).
TIME_HOOK_RE = re.compile(r'<time[^>]*datetime="([^"]+)"[^>]*>([^<]+)</time>')

# The rendered shapes, addressable by class so the test reads values rather than
# free text: a catalog row, a version card, a form, an ingredient line.
DISH_RE = re.compile(r'<tr class="dish" data-recipe-id="(\d+)">(.*?)</tr>', re.DOTALL)
VERSION_RE = re.compile(r'<article class="version([^"]*)" data-version="(\d+)">(.*?)</article>', re.DOTALL)
FORM_RE = re.compile(r'<form class="recipe" action="([^"]+)" data-method="(POST|PUT)">(.*?)</form>', re.DOTALL)
LINE_RE = re.compile(r'<div class="line">(.*?)</div>', re.DOTALL)
SELECTED_RE = re.compile(r'<option value="(\d+)"[^>]*selected>')
QUANTITY_RE = re.compile(r'<input name="quantity"[^>]*value="([^"]*)"')
HISTORY_LINE_RE = re.compile(r'<li class="line-qty">(.*?) — (.*?) (\w+) per batch</li>')
CURRENT_HEAD_RE = re.compile(r"Version (\d+) is current — (\d+) plate\(s\) per batch")
FIGURES_RE = re.compile(
    r"(\d+) plate\(s\) per batch · (.*?) per plate ·\s*cost (.*?) per batch, (.*?) per plate ·\s*margin (.*?)\n"
)


class VersionCard(TypedDict):
    version: int
    is_current: bool
    badge: str
    plates_per_batch: int
    selling_price: str
    cost_per_batch: str
    cost_per_plate: str
    margin: str
    lines: list[tuple[str, str, str]]


def _catalog_rows(page: str) -> dict[int, dict[str, str]]:
    """The catalog table as `{recipe_id: {field: text}}`, keyed by dish id."""
    rows = {}
    for recipe_id, cells in DISH_RE.findall(page):
        # Attribute-order agnostic: the rewrite adds presentation-only
        # `data-label` to cells (contracts/pages.md §4, research R5).
        counts = [text.strip() for text in re.findall(r'<td[^>]*class="count"[^>]*>(.*?)</td>', cells)]
        money = [text.strip() for text in re.findall(r'<td[^>]*class="money"[^>]*>(.*?)</td>', cells)]
        name = re.search(r'<a href="/recipes/\d+">(.*?)</a>', cells).group(1)
        rows[int(recipe_id)] = {
            "name": name,
            "version": counts[0],
            "plates_per_batch": counts[1],
            "selling_price": money[0],
            "cost_per_batch": money[1],
            "cost_per_plate": money[2],
            "margin": money[3],
        }
    return rows


def _history(page: str) -> list[VersionCard]:
    """Every version card, newest first, with its badge and printed figures."""
    cards = []
    for classes, version, body in VERSION_RE.findall(page):
        figures = FIGURES_RE.search(body)
        cards.append(
            {
                "version": int(version),
                "is_current": "is-current" in classes,
                "badge": "current" if "current" in classes else "older",
                "plates_per_batch": int(figures.group(1)),
                "selling_price": figures.group(2),
                "cost_per_batch": figures.group(3),
                "cost_per_plate": figures.group(4),
                "margin": figures.group(5),
                "lines": HISTORY_LINE_RE.findall(body),
            }
        )
    return cards


def _editor_form(page: str) -> tuple[str, str, str]:
    """The recipe form as `(action, method, body)`: the catalog page holds the create
    form, the editor page the save form."""
    form = FORM_RE.search(page)
    assert form is not None, "no recipe form rendered"
    return form.group(1), form.group(2), form.group(3)


def _editor_lines(page: str) -> list[dict[str, str]]:
    """The editable lines as the page renders them: chosen ingredient, printed quantity."""
    return [
        {"ingredient_id": SELECTED_RE.search(body).group(1), "quantity": QUANTITY_RE.search(body).group(1)}
        for body in LINE_RE.findall(_editor_form(page)[2])
    ]


def _recipe_id(session: TestClient, name: str = "Crêpe Classique") -> int:
    return next(dish["id"] for dish in session.get("/api/recipes").json() if dish["name"] == name)


def _ingredient_id(session: TestClient, name: str) -> int:
    return next(item["id"] for item in session.get("/api/ingredients?low_stock=all").json() if item["name"] == name)


# --- the catalog (FR-006, FR-010, FR-011, SC-002) ---

def test_recipe_pages_are_not_public(client: TestClient):
    response = client.get("/recipes")
    assert response.status_code == 401, response.text
    assert response.json()["error"]["code"] == "UNAUTHORIZED", response.text


def test_the_catalog_is_an_html_page_for_a_signed_in_cook(session: TestClient):
    page = session.get("/recipes")
    assert page.status_code == 200, page.text
    assert page.headers["content-type"].startswith("text/html"), page.headers["content-type"]
    assert "Crêpe Classique" in page.text, "the seeded dish is on the catalog"
    assert "New dish" in page.text, "the catalog carries the add-a-dish form (SC-004)"


def test_every_catalog_row_matches_the_api_current_version_field_by_field(session: TestClient):
    rows = _catalog_rows(session.get("/recipes").text)
    api = session.get("/api/recipes").json()

    assert set(rows) == {dish["id"] for dish in api}, "the page lists every dish the API reports"
    for dish in api:
        row = rows[dish["id"]]
        assert row["name"] == dish["name"]
        assert row["version"] == str(dish["version"])
        assert row["plates_per_batch"] == str(dish["plates_per_batch"])
        assert row["selling_price"] == f"{dish['selling_price']} EUR"
        assert row["cost_per_batch"] == f"{dish['cost_per_batch']} EUR"
        assert row["cost_per_plate"] == f"{dish['cost_per_plate']} EUR"
        assert row["margin"] == f"{dish['margin']} EUR", (
            f"{dish['name']}: page margin {row['margin']!r} vs API {dish['margin']!r}"
        )


def test_an_unknown_dish_is_the_404_envelope_not_a_blank_page(session: TestClient):
    # No `Accept` header (research R2): an API-shaped request keeps the envelope.
    response = session.get("/recipes/4242")
    assert response.status_code == 404, response.text
    assert response.json()["error"]["code"] == "NOT_FOUND", response.text


def test_an_unknown_dish_with_html_accept_is_a_page_not_an_envelope(session: TestClient):
    # data-model validation table: "For an HTML request the page still must not show
    # a raw envelope: states the dish is unknown and links back to the catalogue".
    response = session.get("/recipes/4242", headers={"Accept": "text/html"})
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/html"), response.headers["content-type"]
    assert "unknown" in response.text.lower(), "the page states the dish is unknown"
    assert 'href="/recipes"' in response.text, "the page links back to the catalogue"


# --- the editor: name, batch size, price, lines (SC-004) ---

def test_the_editor_prints_the_fields_the_contract_names(session: TestClient):
    recipe_id = _recipe_id(session)
    page = session.get(f"/recipes/{recipe_id}").text
    header = CURRENT_HEAD_RE.search(page)

    assert header is not None, "the page states which version is in force"
    assert header.group(1) == "1" and header.group(2) == "20"

    action, method, body = _editor_form(page)
    assert action == f"/api/recipes/{recipe_id}", "the editor posts to the recipe endpoint, not a page-only route"
    assert method == "PUT"
    assert {"name", "plates_per_batch", "selling_price"} <= set(re.findall(r'<input name="([a-z_]+)"', body))
    assert {"ingredient", "quantity"} <= set(re.findall(r'<(?:select|input) name="([a-z_]+)"', body))

    fields = dict(re.findall(r'<input name="([a-z_]+)"[^>]*value="([^"]*)"', body))
    assert fields["name"] == "Crêpe Classique"
    assert fields["plates_per_batch"] == "20"
    assert fields["selling_price"] == "3.00"
    dish = next(d for d in session.get("/api/recipes").json() if d["id"] == recipe_id)
    assert _editor_lines(page) == [
        {"ingredient_id": str(line["ingredient_id"]), "quantity": line["quantity_per_batch"]}
        for line in dish["lines"]
    ]


def test_the_new_dish_form_creates_a_dish_at_version_1_by_data_entry_alone(session: TestClient):
    page = session.get("/recipes").text
    action, method, body = _editor_form(page)
    assert action == "/api/recipes" and method == "POST", "the catalog form creates the dish"
    assert "ingredient" in body and "quantity" in body, "the new-dish form has ingredient lines"

    created = session.post(
        "/api/recipes",
        json={
            "name": "Lemon galette",
            "plates_per_batch": "8",
            "selling_price": "4.50",
            "lines": [{"ingredient_id": _ingredient_id(session, "Flour"), "quantity_per_batch": "0.250"}],
        },
        headers=ORIGIN,
    )
    assert created.status_code == 201, created.text
    new_id = created.json()["id"]

    editor = session.get(f"/recipes/{new_id}").text
    head = CURRENT_HEAD_RE.search(editor)
    assert head is not None and head.group(1) == "1", "a dish entered from the form starts at version 1"
    assert head.group(2) == "8"
    assert _history(editor)[0]["version"] == 1
    assert f'<a href="/recipes/{new_id}">Lemon galette</a>' in session.get("/recipes").text


def test_the_picker_shows_the_price_in_force_and_flags_unpriced_ingredients(session: TestClient):
    # `POST /api/ingredients` creates a balance row but no price row (FR-014).
    salt = session.post(
        "/api/ingredients",
        json={"name": "Salt", "unit_of_measure": "kg", "min_stock_quantity": "0.500"},
        headers=ORIGIN,
    )
    assert salt.status_code == 201, salt.text
    salt_id = salt.json()["id"]

    page = session.get("/recipes").text
    assert "no price recorded (FR-014)" in page, "the picker names an ingredient nobody has bought"
    assert f'<option value="{salt_id}" data-unit="kg">' in page
    assert "Flour, kg, 0.60 EUR/unit" in page, "the picker shows the unit cost the cook chooses against"


# --- a save appends a version; the page says which one is in force (FR-007, INV-3) ---

def test_editing_a_quantity_appends_a_version_and_the_page_marks_it_current(session: TestClient):
    recipe_id = _recipe_id(session)
    saved = session.put(
        f"/api/recipes/{recipe_id}",
        json={
            "name": "Crêpe Classique",
            "plates_per_batch": "20",
            "selling_price": "3.50",
            "lines": [
                {"ingredient_id": _ingredient_id(session, "Flour"), "quantity_per_batch": "1.200"},
                {"ingredient_id": _ingredient_id(session, "Milk"), "quantity_per_batch": "0.400"},
                {"ingredient_id": _ingredient_id(session, "Butter"), "quantity_per_batch": "0.200"},
                {"ingredient_id": _ingredient_id(session, "Sugar"), "quantity_per_batch": "0.100"},
            ],
        },
        headers=ORIGIN,
    )
    assert saved.status_code == 201, saved.text
    assert saved.json()["version"] == 2, "the save appended version 2"

    page = session.get(f"/recipes/{recipe_id}").text
    history = _history(page)
    assert [card["version"] for card in history] == [2, 1], "history reads newest first"
    assert history[0]["is_current"] and not history[1]["is_current"]
    assert history[0]["badge"] == "current" and history[1]["badge"] == "older"
    assert "Version 2 is current" in page
    assert history[0]["lines"][0][1] == "1.200"
    assert history[1]["lines"][0][1] == "1.000", "version 1's quantities are never rewritten"
    assert _editor_lines(page)[0]["quantity"] == "1.200", "the editor reopens on the version in force"


def test_each_history_row_is_costed_at_its_own_date_not_at_todays_price(session: TestClient):
    recipe_id = _recipe_id(session)
    butter = _ingredient_id(session, "Butter")
    session.put(
        f"/api/recipes/{recipe_id}",
        json={
            "name": "Crêpe Classique",
            "plates_per_batch": "25",
            "selling_price": "3.00",
            "lines": [
                {"ingredient_id": _ingredient_id(session, "Flour"), "quantity_per_batch": "1.000"},
                {"ingredient_id": butter, "quantity_per_batch": "0.200"},
            ],
        },
        headers=ORIGIN,
    )
    # Butter doubles after both versions were saved: only the catalog row moves (R4).
    receipt = session.post(
        f"/api/ingredients/{butter}/receipts",
        json={"quantity": "1.000", "unit_cost": "10.00"},
        headers=ORIGIN,
    )
    assert receipt.status_code == 201, receipt.text

    history = _history(session.get(f"/recipes/{recipe_id}").text)
    api_versions = session.get(f"/api/recipes/{recipe_id}/versions").json()
    for card, api in zip(history, reversed(api_versions), strict=True):
        assert card["version"] == api["version"]
        assert card["plates_per_batch"] == api["plates_per_batch"]
        assert card["cost_per_batch"] == f"{api['cost_per_batch']} EUR"
        assert card["cost_per_plate"] == f"{api['cost_per_plate']} EUR"
        assert card["margin"] == f"{api['margin']} EUR"

    catalog = _catalog_rows(session.get("/recipes").text)[recipe_id]
    assert catalog["version"] == "2"
    # Version 2 was saved with butter at 5.00: 1.000 kg flour (0.60) + 0.200 kg butter (1.00) = 1.60.
    assert history[0]["cost_per_batch"] == "1.60 EUR", "version 2 reads butter at the price it was saved with"
    assert catalog["cost_per_batch"] == "2.60 EUR", "the catalog row costs at today's butter price (10.00/kg)"


def test_every_version_card_carries_its_machine_hook(session: TestClient):
    """ui-display-language "Staff screens render timestamps in kitchen language":
    each version card's saved instant prints in kitchen form *and* travels in a
    `<time datetime>` hook, so a reader's browser can re-print it in their own
    zone instead of the server's UTC."""
    recipe_id = _recipe_id(session)
    page = session.get(f"/recipes/{recipe_id}").text
    api_versions = session.get(f"/api/recipes/{recipe_id}/versions").json()
    hooks = TIME_HOOK_RE.findall(page)
    assert len(hooks) == len(api_versions), (
        f"every version card must carry a <time datetime> hook: "
        f"{len(hooks)} hooks for {len(api_versions)} versions"
    )
    # The page prints newest first; the API lists oldest first.
    for (instant, text), api in zip(hooks, reversed(api_versions), strict=True):
        assert instant == iso_time(api["created_at"]), (
            f"version {api['version']}: the hook carries {instant!r}, "
            f"the API's instant is {api['created_at']!r}"
        )
        assert text == human_time(api["created_at"]), (
            f"version {api['version']}: the text reads {text!r}, "
            f"not the kitchen form of {api['created_at']!r}"
        )


def test_a_save_refused_for_a_priceless_ingredient_changes_nothing(session: TestClient):
    salt = session.post(
        "/api/ingredients",
        json={"name": "Salt", "unit_of_measure": "kg", "min_stock_quantity": "0.500"},
        headers=ORIGIN,
    ).json()["id"]
    recipe_id = _recipe_id(session)
    versions_before = len(session.get(f"/api/recipes/{recipe_id}/versions").json())

    refused = session.put(
        f"/api/recipes/{recipe_id}",
        json={
            "name": "Crêpe Classique",
            "plates_per_batch": "20",
            "selling_price": "3.00",
            "lines": [{"ingredient_id": salt, "quantity_per_batch": "0.010"}],
        },
        headers=ORIGIN,
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["code"] == "MISSING_PRICE", refused.text
    assert "Salt" in refused.json()["error"]["message"], "the refusal names the ingredient"

    assert len(session.get(f"/api/recipes/{recipe_id}/versions").json()) == versions_before, "no version appended"
    head = CURRENT_HEAD_RE.search(session.get(f"/recipes/{recipe_id}").text)
    assert head is not None and head.group(1) == "1", "the version in force is still version 1"
