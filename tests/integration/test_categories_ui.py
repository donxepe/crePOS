"""Integration coverage for the manager-only categories screen and the recipe
pages' category picker (dish-categories 4.1).

The dish-categories spec delta and design pin the contract these tests encode:

* "Managers SHALL be able to create, rename, and reorder categories. Each
  category SHALL have a unique name and a manager-chosen display order." (spec
  R1) — and design D6 gives them the screen: "A new manager-only categories
  screen, parallel to `ui/catalog.py`. Manager-gated create / rename / reorder
  / retire, mirroring how the toppings catalog screen is gated."
* "A category whose dishes still reference it SHALL NOT be retired until those
  dishes are moved to another category or left uncategorized." (spec R4) —
  design D3: "Retiring sets `hidden`; the API refuses to hide a category while
  any `Recipe.category_id` still references it, and a hidden category is not
  offered when assigning a dish." The screen drives the guarded retire endpoint
  and keeps the endpoint's own refusal.
* Design D4: "The recipe editor's category picker offers 'uncategorized' as a
  real choice, so a manager can move dishes out of a category before retiring
  it. Without this, a referenced category could never be retired."
* Design D7: "`POST /api/recipes` (new dish) and `PUT /api/recipes/{id}`
  (editor save) accept `category_id`; both forms gain a picker listing
  non-retired categories plus 'uncategorized'."
* The catalog screen's gate (shared-topping-catalog 5.1), which D6 mirrors:
  manager territory end to end — a clerk's navigation gets the refusal page in
  words, every other caller the endpoints' own refusal, and the nav link is
  manager-only.

The tests pin:

* the gate: an anonymous navigation is sent to sign-in and an API-shaped
  request keeps the 401 envelope; a clerk is refused the screen in words and,
  API-shaped, with the endpoints' `manager_refusal` vocabulary; the nav link
  is manager-only;
* the listing: `category_listing` answers every category in display order —
  retired ones included with `hidden` true — each row exactly
  `{id, name, sort_order, hidden, referenced_by}` with the referencing dish
  names, and the screen renders those rows in the same order, badged;
* CRUD through the screen's own forms (INV-1: the endpoints are the only write
  path): the new-category form creates, the rename form renames live, the
  reorder form records the new display order — `sort_order` carried as a whole
  number, which the endpoint refuses as a string (2.1) — and the page
  re-renders in the new order; retiring an empty category hides it while the
  row stays;
* the guard through the screen: retiring a category a dish references is
  refused — 400 in the endpoint's own terms, naming the references — leaving
  the category visible and the dish's reference intact;
* the picker on both recipe forms: "Uncategorized" first, then the non-retired
  categories in display order, the dish's current category `selected`, and no
  retired category offered; a save built from the picker assigns the dish, and
  the editor's "Uncategorized" moves it out with an explicit
  `category_id: null` — an omitted key would leave the category alone (3.2) —
  which is what lets the category be retired next.

RED until dish-categories 4.2 and 4.3 exist: 4.2 must provide
`src/app/ui/categories.py` with `category_listing(session) -> list[dict]` —
the rows above, ordered by `sort_order` — and `create_categories_ui_router()
-> APIRouter` serving `GET /categories`, mounted by `app.main.create_app`,
with `categories.html` and `categories_forbidden.html` and the manager-only
`href="/categories"` nav link in `base.html`; 4.3 must put a
`<select name="category_id">` inside the `form.recipe` of both `/recipes` (the
new-dish form) and `/recipes/{id}` (the editor): `<option
value="">Uncategorized</option>` first, then one `<option value="{id}">` per
non-retired category in display order, the dish's current category carrying
`selected`. Both screens post through `/static/app.js`, which must send
`sort_order` as a whole number (beside `NUMERIC_FIELDS`) and an empty
`category_id` select as an explicit `null` — the unblock path D4 needs.
"""

import re
from contextlib import contextmanager
from pathlib import Path

from app.ui.categories import category_listing
from fastapi.testclient import TestClient
from helpers import ORIGIN

from app.db import build_engine, session_factory
from app.models.category import Category

HTML_ACCEPT = {"Accept": "text/html"}
DISH = "Crêpe Classique"  # the dish the quickstart demo seeds
NEW_DISH = "Café con Leche"  # a dish name the demo seed never uses

# The seeded dish's own lines, restated so the PUT saves below re-save the dish
# as it stands (quickstart.md §Demo seed data).
CREPE_LINES = (("Flour", "1.000"), ("Milk", "0.400"), ("Butter", "0.200"), ("Sugar", "0.100"))

# The rendered shapes, addressable by class so the test reads values rather
# than free text: a category article, the article's name, a category form, the
# picker's options inside the recipe form.
CATEGORY_RE = re.compile(r'<article class="category([^"]*)" data-category-id="(\d+)">(.*?)</article>', re.DOTALL)
NAME_RE = re.compile(r"<h2>\s*(.*?)\s*(?:<span|</h2>)", re.DOTALL)
FORM_RE = re.compile(r'<form class="category ([a-z-]+)" action="([^"]+)" data-method="([A-Z]+)">(.*?)</form>', re.DOTALL)
RECIPE_FORM_RE = re.compile(r'<form class="recipe" action="([^"]+)" data-method="(POST|PUT)">(.*?)</form>', re.DOTALL)
INPUT_RE = re.compile(r'<input name="([a-z_]+)"[^>]*value="([^"]*)"')
PICKER_RE = re.compile(r'<select name="category_id">(.*?)</select>', re.DOTALL)
OPTION_RE = re.compile(r'<option value="([^"]*)"( selected)?>([^<]*)</option>')


@contextmanager
def db(db_path: Path):
    """A session over the test database; the engine is disposed afterwards."""
    engine = build_engine(db_path)
    try:
        with session_factory(engine)() as session:
            yield session
    finally:
        engine.dispose()


def create_category(client: TestClient, name: str) -> dict:
    response = client.post("/api/categories", json={"name": name}, headers=ORIGIN)
    assert response.status_code == 201, response.text
    return response.json()


def retire_category(client: TestClient, category: dict) -> None:
    """Setup: retire through the API — only an empty category retires (spec R4)."""
    response = client.post(f"/api/categories/{category['id']}/hide", headers=ORIGIN)
    assert response.status_code == 200, response.text
    assert response.json()["hidden"] is True


def recipe_id(client: TestClient, name: str = DISH) -> int:
    rows = client.get("/api/recipes").json()
    return next(dish["id"] for dish in rows if dish["name"] == name)


def catalog_row(client: TestClient, name: str) -> dict:
    rows = client.get("/api/recipes").json()
    matches = [dish for dish in rows if dish["name"] == name]
    assert matches, f"the catalog must carry {name!r}"
    return matches[0]


def ingredient_id(client: TestClient, name: str) -> int:
    response = client.get("/api/ingredients?low_stock=all")
    assert response.status_code == 200, response.text
    matches = [item for item in response.json() if item["name"] == name]
    assert matches, f"the demo seed must carry {name!r}"
    return matches[0]["id"]


def crepe_lines(client: TestClient) -> list[dict]:
    """The seeded dish's lines as a save payload — a PUT re-saves the dish as it stands."""
    return [
        {"ingredient_id": ingredient_id(client, name), "quantity_per_batch": quantity}
        for name, quantity in CREPE_LINES
    ]


def assign(client: TestClient, recipe: int, category: dict) -> None:
    """Setup: the dish references the category over the wire — D7's PUT is the
    only assignment, so a referenced category can only be built through it."""
    saved = client.put(
        f"/api/recipes/{recipe}",
        json={
            "plates_per_batch": "20",
            "selling_price": "3.00",
            "lines": crepe_lines(client),
            "category_id": category["id"],
        },
        headers=ORIGIN,
    )
    assert saved.status_code == 201, saved.text


def category_rows(page: str) -> list[tuple[str, str, str]]:
    """Every category article as `(classes, category_id, body)`, page order."""
    return CATEGORY_RE.findall(page)


def row_name(body: str) -> str:
    match = NAME_RE.search(body)
    assert match, "the article carries its name in its heading"
    return match.group(1)


def forms(page: str) -> list[tuple[str, str, str, str]]:
    """Every category form as `(kind, action, method, body)`, DOM order."""
    return FORM_RE.findall(page)


def form(page: str, kind: str, nth: int = 0) -> tuple[str, str, str]:
    """One category form as `(action, method, body)`, by its class."""
    matches = [match for match in forms(page) if match[0] == kind]
    assert len(matches) > nth, f"the page carries no {kind} form #{nth}"
    _, action, method, body = matches[nth]
    return action, method, body


def payload(body: str) -> dict:
    """The JSON `/static/app.js` builds from a category form: scalar fields by
    name, and `sort_order` as a whole number — the endpoint refuses a string
    (2.1's `_sort_order`), so the script converts it beside `price_delta_cents`."""
    values = {name: value for name, value in INPUT_RE.findall(body)}
    if "sort_order" in values:
        values["sort_order"] = int(values["sort_order"])
    return values


def editor_page(client: TestClient, recipe: int) -> str:
    response = client.get(f"/recipes/{recipe}", headers=HTML_ACCEPT)
    assert response.status_code == 200, response.text
    return response.text


def picker(page: str) -> list[tuple[str, bool, str]]:
    """The category picker's options as `(value, selected, label)`, DOM order —
    read from inside the page's `form.recipe`, so the picker is the save's own
    (D7: both forms gain it)."""
    recipe_form = RECIPE_FORM_RE.search(page)
    assert recipe_form, "the page carries the recipe form"
    picker_block = PICKER_RE.search(recipe_form.group(3))
    assert picker_block, "the recipe form carries the category picker (D7)"
    return [(value, bool(selected), label) for value, selected, label in OPTION_RE.findall(picker_block.group(1))]


# --- the gate (D6, mirroring the catalog screen's 5.1) ---


def test_the_categories_page_is_not_public(client: TestClient):
    # No session: an HTML navigation is sent to sign-in, an API-shaped request
    # keeps the 401 envelope (contracts/pages.md §1, the pages' own rule).
    html = client.get("/categories", headers=HTML_ACCEPT, follow_redirects=False)
    assert html.status_code == 303, html.text
    assert html.headers["location"] == "/signin?next=%2Fcategories"
    anonymous = client.get("/categories")
    assert anonymous.status_code == 401, anonymous.text
    assert anonymous.json()["error"]["code"] == "UNAUTHORIZED", anonymous.text


def test_a_clerk_is_refused_the_screen_in_words(clerk: TestClient):
    page = clerk.get("/categories", headers=HTML_ACCEPT)
    assert page.status_code == 200, page.text
    assert "requires a manager" in page.text, "the page states the refusal in words"
    assert 'href="/"' in page.text, "the page links back"

    refused = clerk.get("/categories")
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["code"] == "VALIDATION_ERROR", refused.text
    assert "requires a manager" in refused.json()["error"]["message"], "the refusal the endpoints give"

    # The clerk is never offered the screen: the nav link is manager-only.
    assert 'href="/categories"' not in clerk.get("/recipes").text


def test_a_manager_is_offered_the_screen(manager: TestClient):
    assert 'href="/categories"' in manager.get("/recipes").text, "a manager's nav carries the categories link"
    page = manager.get("/categories")
    assert page.status_code == 200, page.text


# --- the listing: what the screen shows a manager ---


def test_the_listing_reads_every_category_in_display_order_with_its_references(manager: TestClient, db_path: Path):
    create_category(manager, "Bebidas")
    postres = create_category(manager, "Postres")
    combos = create_category(manager, "Combos")
    temporal = create_category(manager, "Temporal")
    reordered = manager.patch(f"/api/categories/{combos['id']}", json={"sort_order": 0}, headers=ORIGIN)
    assert reordered.status_code == 200, reordered.text
    assign(manager, recipe_id(manager), postres)
    retire_category(manager, temporal)

    with db(db_path) as session:
        rows = category_listing(session)

    assert [(row["name"], row["sort_order"], row["hidden"]) for row in rows] == [
        ("Combos", 0, False),
        ("Bebidas", 1, False),
        ("Postres", 2, False),
        ("Temporal", 4, True),
    ], "the listing reads in the manager's display order, retired entries included"
    assert all(set(row) == {"id", "name", "sort_order", "hidden", "referenced_by"} for row in rows)
    referenced = next(row for row in rows if row["name"] == "Postres")
    assert referenced["referenced_by"] == [DISH], "the listing names what a retirement will reach"
    unreferenced = next(row for row in rows if row["name"] == "Bebidas")
    assert unreferenced["referenced_by"] == []


def test_the_screen_lists_the_categories_in_display_order_badged_and_named(manager: TestClient):
    bebidas = create_category(manager, "Bebidas")
    postres = create_category(manager, "Postres")
    combos = create_category(manager, "Combos")
    temporal = create_category(manager, "Temporal")
    manager.patch(f"/api/categories/{combos['id']}", json={"sort_order": 0}, headers=ORIGIN)
    assign(manager, recipe_id(manager), postres)
    retire_category(manager, temporal)

    rows = category_rows(manager.get("/categories").text)
    by_id = {int(category_id): (classes, body) for classes, category_id, body in rows}
    assert [row_name(body) for _, _, body in rows] == ["Combos", "Bebidas", "Postres", "Temporal"], (
        "the page renders in the manager's display order"
    )
    retired_classes, retired_body = by_id[temporal["id"]]
    assert "is-retired" in retired_classes, "the retired category is badged by class"
    assert '<span class="badge retired">retired</span>' in retired_body
    assert DISH in by_id[postres["id"]][1], "the screen names the dish a category references"
    assert "No dish references this category yet." in by_id[bebidas["id"]][1]


# --- CRUD through the screen's own forms (INV-1: the endpoint is the only write path) ---


def test_the_new_category_form_creates_a_category_by_data_entry_alone(manager: TestClient, db_path: Path):
    page = manager.get("/categories").text
    action, method, body = form(page, "category-new")
    assert action == "/api/categories" and method == "POST"
    assert 'name="name"' in body, "the form carries the endpoint's field"

    created = manager.post(action, json={"name": "Bebidas"}, headers=ORIGIN)
    assert created.status_code == 201, created.text
    category_id = created.json()["id"]
    assert f'<article class="category" data-category-id="{category_id}">' in manager.get("/categories").text
    with db(db_path) as session:
        stored = session.get(Category, category_id)
        assert stored is not None and stored.name == "Bebidas" and stored.hidden is False


def test_the_rename_form_renames_the_category_live(manager: TestClient):
    category = create_category(manager, "Bebidas")
    assign(manager, recipe_id(manager), category)

    page = manager.get("/categories").text
    action, method, body = form(page, "category-rename")
    assert action == f"/api/categories/{category['id']}" and method == "PATCH"
    typed = payload(body)
    assert typed["name"] == "Bebidas", "the form pre-fills the current name"
    typed["name"] = "Bebidas Frías"  # the name the manager types into the form
    renamed = manager.patch(action, json=typed, headers=ORIGIN)
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Bebidas Frías"

    # Live (D5): the dish's catalog entry reports the category's live row.
    row = catalog_row(manager, DISH)
    assert row["category"]["name"] == "Bebidas Frías", f"the catalog must report the live name: {row!r}"


def test_the_reorder_form_records_the_new_display_order(manager: TestClient):
    create_category(manager, "Bebidas")
    create_category(manager, "Postres")
    combos = create_category(manager, "Combos")

    page = manager.get("/categories").text
    action, method, body = form(page, "category-reorder", nth=2)
    assert action == f"/api/categories/{combos['id']}" and method == "PATCH"
    typed = payload(body)
    assert typed["sort_order"] == 3, "the form pre-fills the current display order, as a whole number"
    typed["sort_order"] = 0  # the manager moves Combos to the front
    reordered = manager.patch(action, json=typed, headers=ORIGIN)
    assert reordered.status_code == 200, reordered.text
    assert reordered.json()["sort_order"] == 0

    rows = category_rows(manager.get("/categories").text)
    assert [row_name(body) for _, _, body in rows] == ["Combos", "Bebidas", "Postres"], (
        "the page re-renders in the new display order"
    )


def test_retiring_an_empty_category_hides_it_and_the_page_badges_it(manager: TestClient, db_path: Path):
    category = create_category(manager, "Temporal")
    page = manager.get("/categories").text
    action, method, _ = form(page, "category-retire")
    assert action == f"/api/categories/{category['id']}/hide" and method == "POST"

    retired = manager.post(action, headers=ORIGIN)
    assert retired.status_code == 200, retired.text
    assert retired.json()["hidden"] is True

    page = manager.get("/categories").text
    assert f'<article class="category is-retired" data-category-id="{category["id"]}">' in page
    assert '<span class="badge retired">retired</span>' in page
    with db(db_path) as session:
        stored = session.get(Category, category["id"])
        assert stored is not None and stored.hidden is True, "the row stays — retiring never deletes"


def test_retiring_a_referenced_category_is_refused_and_nothing_changes(manager: TestClient, db_path: Path):
    category = create_category(manager, "Bebidas")
    assign(manager, recipe_id(manager), category)
    action, _, _ = form(manager.get("/categories").text, "category-retire")

    refused = manager.post(action, headers=ORIGIN)
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["code"] == "VALIDATION_ERROR", refused.text
    assert "still referenced" in refused.json()["error"]["message"], (
        "the endpoint's own refusal, naming the references"
    )

    # Nothing changed: the category is still visible, the dish still references it.
    assert "is-retired" not in manager.get("/categories").text
    row = catalog_row(manager, DISH)
    assert row["category"] is not None and row["category"]["id"] == category["id"]
    with db(db_path) as session:
        stored = session.get(Category, category["id"])
        assert stored is not None and stored.hidden is False


# --- the picker on both recipe forms (D4, D7) ---


def test_the_editor_picker_offers_the_visible_categories_in_display_order_and_no_retired_ones(manager: TestClient):
    bebidas = create_category(manager, "Bebidas")
    postres = create_category(manager, "Postres")
    temporal = create_category(manager, "Temporal")
    retire_category(manager, temporal)

    options = picker(editor_page(manager, recipe_id(manager)))
    assert options == [
        ("", False, "Uncategorized"),
        (str(bebidas["id"]), False, "Bebidas"),
        (str(postres["id"]), False, "Postres"),
    ], "the picker offers the non-retired categories in display order, plus Uncategorized"


def test_the_editor_picker_marks_the_dishes_current_category(manager: TestClient):
    category = create_category(manager, "Bebidas")
    postres = create_category(manager, "Postres")
    assign(manager, recipe_id(manager), category)

    options = picker(editor_page(manager, recipe_id(manager)))
    assert options == [
        ("", False, "Uncategorized"),
        (str(category["id"]), True, "Bebidas"),
        (str(postres["id"]), False, "Postres"),
    ], "the dish's current category is the selected option"


def test_the_picker_offers_uncategorized_even_before_any_category_exists(manager: TestClient):
    options = picker(editor_page(manager, recipe_id(manager)))
    assert options == [("", False, "Uncategorized")], "the picker is there from the first dish"


def test_saving_the_editor_with_a_chosen_category_moves_the_dish(manager: TestClient):
    create_category(manager, "Bebidas")
    postres = create_category(manager, "Postres")
    recipe = recipe_id(manager)

    chosen = next(option for option in picker(editor_page(manager, recipe)) if option[2] == "Postres")
    saved = manager.put(
        f"/api/recipes/{recipe}",
        json={
            "plates_per_batch": "20",
            "selling_price": "3.00",
            "lines": crepe_lines(manager),
            "category_id": chosen[0],  # the picker's own value, as the script sends it
        },
        headers=ORIGIN,
    )
    assert saved.status_code == 201, saved.text
    row = catalog_row(manager, DISH)
    assert row["category"] == {"id": postres["id"], "name": "Postres", "sort_order": postres["sort_order"]}, (
        f"the dish is in the chosen category: {row!r}"
    )


def test_the_editor_picker_can_move_the_dish_out_so_its_category_can_be_retired(manager: TestClient):
    """D4's unblock path, end to end through the screen's own forms."""
    category = create_category(manager, "Bebidas")
    recipe = recipe_id(manager)
    assign(manager, recipe, category)

    uncategorized = next(
        option for option in picker(editor_page(manager, recipe)) if option[2] == "Uncategorized"
    )
    assert uncategorized[0] == "", "Uncategorized is the picker's empty choice"
    # The script sends the empty choice as an explicit null: an omitted
    # `category_id` would leave the dish's category alone (3.2), and the
    # retirement below would be refused forever.
    moved_out = manager.put(
        f"/api/recipes/{recipe}",
        json={
            "plates_per_batch": "20",
            "selling_price": "3.00",
            "lines": crepe_lines(manager),
            "category_id": None if not uncategorized[0] else uncategorized[0],
        },
        headers=ORIGIN,
    )
    assert moved_out.status_code == 201, moved_out.text
    row = catalog_row(manager, DISH)
    assert row["category"] is None, f"the dish moved out of the category: {row!r}"

    # ... and now the category retires through the screen's own form.
    action, _, _ = form(manager.get("/categories").text, "category-retire")
    retired = manager.post(action, headers=ORIGIN)
    assert retired.status_code == 200, retired.text
    assert retired.json()["hidden"] is True


def test_the_new_dish_form_offers_the_picker_and_creates_the_dish_in_the_chosen_category(manager: TestClient):
    bebidas = create_category(manager, "Bebidas")
    postres = create_category(manager, "Postres")
    temporal = create_category(manager, "Temporal")
    retire_category(manager, temporal)

    options = picker(manager.get("/recipes").text)
    assert options == [
        ("", False, "Uncategorized"),
        (str(bebidas["id"]), False, "Bebidas"),
        (str(postres["id"]), False, "Postres"),
    ], "the new-dish form offers the non-retired categories in display order"

    # Data entry alone (SC-004 + D7): type the dish, choose its category, save.
    created = manager.post(
        "/api/recipes",
        json={
            "name": NEW_DISH,
            "plates_per_batch": "1",
            "selling_price": "4.00",
            "lines": [{"ingredient_id": ingredient_id(manager, "Flour"), "quantity_per_batch": "0.500"}],
            "category_id": str(bebidas["id"]),
        },
        headers=ORIGIN,
    )
    assert created.status_code == 201, created.text
    row = catalog_row(manager, NEW_DISH)
    assert row["category"]["id"] == bebidas["id"], f"the dish is created in the chosen category: {row!r}"

    # The empty choice creates it uncategorized: the explicit null the script
    # sends for "Uncategorized" leaves no category behind.
    uncategorized = manager.post(
        "/api/recipes",
        json={
            "name": "Lemon galette",
            "plates_per_batch": "1",
            "selling_price": "3.50",
            "lines": [{"ingredient_id": ingredient_id(manager, "Flour"), "quantity_per_batch": "0.500"}],
            "category_id": None,
        },
        headers=ORIGIN,
    )
    assert uncategorized.status_code == 201, uncategorized.text
    fresh = catalog_row(manager, "Lemon galette")
    assert fresh["category"] is None, f"the empty choice creates it uncategorized: {fresh!r}"
