"""Integration coverage for the manager-only catalog screen (shared-topping-catalog 5.1).

`GET /catalog` is the screen a manager curates the shared customization catalog
from: list, create, edit and hide groups and options. The tests drive it the way
the repo's UI tests drive every screen — parse the rendered markup's hooks and
post to the form's own `action` — so what is proven is that the screen's forms
point at the manager-gated endpoints (2.1) with the endpoints' payload keys, and
that hiding an entry removes it from the order-intake picker while it persists
in the catalog (D4: soft-hide drops it from new orders, never deletes it).

The payloads posted here are exactly the JSON `/static/app.js` builds from the
same forms (`catalogPayload`): scalar fields by name, `price_delta_cents` as a
whole number, and `is_substitution` as a boolean whether ticked or not.
"""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.cli import seed_demo
from app.db import build_engine, session_factory
from app.main import create_app
from app.models.modifier import ModifierGroup, ModifierOption
from app.models.user import User, UserRole, hash_password

BASE_URL = "http://testserver"  # TestClient's own host: the Origin the guard accepts
ORIGIN = {"Origin": BASE_URL}
HTML_ACCEPT = {"Accept": "text/html"}
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"
MANAGER_LOGIN = "manager"
MANAGER_PASSWORD = "manager-demo-password"
DISH = "Crêpe Classique"

# The rendered shapes, addressable by class so the test reads values rather than
# free text: a group article, an option row, a catalog form, a picker check.
GROUP_RE = re.compile(r'<article class="catalog-group([^"]*)" data-group-id="(\d+)">(.*?)</article>', re.DOTALL)
OPTION_RE = re.compile(r'<li class="catalog-option([^"]*)" data-option-id="(\d+)">(.*?)</li>', re.DOTALL)
FORM_RE = re.compile(
    r'<form class="catalog ([a-z-]+)" action="([^"]+)" data-method="([A-Z]+)">(.*?)</form>', re.DOTALL
)
INPUT_RE = re.compile(r'<input name="([a-z_]+)"[^>]*value="([^"]*)"')
CHECKBOX_RE = re.compile(r'<input type="checkbox" name="is_substitution"([^>]*)>')
TOPPING_OPTION_RE = re.compile(
    r'<input type="checkbox" class="order-topping" value="(\d+)">\s*(.+?)\s*\(([^)]*)\)\s*</label>', re.DOTALL
)


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "catalog-ui.db"
    monkeypatch.setenv("CREPOS_DB", str(path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", "catalog-ui-test-secret")
    return path


@pytest.fixture()
def client(db_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app()) as test_client:
        yield test_client


@contextmanager
def db(db_path: Path):
    """A session over the test database; the engine is disposed afterwards."""
    engine = build_engine(db_path)
    try:
        with session_factory(engine)() as session:
            yield session
    finally:
        engine.dispose()


def add_manager(db_path: Path, login_name: str, password: str) -> None:
    """A staff account with the manager role (D3), written straight to the database —
    no API path creates accounts."""
    with db(db_path) as session:
        session.add(
            User(
                login_name=login_name,
                display_name="Manager",
                password_hash=hash_password(password),
                role=UserRole.MANAGER,
            )
        )
        session.commit()


@pytest.fixture()
def manager(client: TestClient, db_path: Path) -> TestClient:
    """A logged-in manager: the screen's own audience (D5). Never mixed with a
    clerk login on the same client — the login overwrites the cookie."""
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    add_manager(db_path, MANAGER_LOGIN, MANAGER_PASSWORD)
    response = client.post(
        "/auth/login", json={"login_name": MANAGER_LOGIN, "password": MANAGER_PASSWORD}, headers=ORIGIN
    )
    assert response.status_code == 200, response.text
    return client


def dish_id(client: TestClient, name: str = DISH) -> int:
    return next(dish["id"] for dish in client.get("/api/recipes").json() if dish["name"] == name)


def ingredient_id(client: TestClient, name: str) -> int:
    return next(item["id"] for item in client.get("/api/ingredients?low_stock=all").json() if item["name"] == name)


def attach_group(client: TestClient, recipe_id: int, group_id: int) -> None:
    """The dish references the catalog group through the recipe-level join (D2) —
    the attach endpoint any signed-in staff member may use (2.2)."""
    response = client.post(
        f"/api/recipes/{recipe_id}/modifier-groups", json={"modifier_group_id": group_id}, headers=ORIGIN
    )
    assert response.status_code == 201, response.text


def groups(page: str) -> list[tuple[str, str, str]]:
    """Every catalog group article as `(classes, group_id, body)`, page order."""
    return GROUP_RE.findall(page)


def options(article: str) -> list[tuple[str, str, str]]:
    """Every option row of one group article as `(classes, option_id, row)``."""
    return OPTION_RE.findall(article)


def forms(page: str) -> list[tuple[str, str, str, str]]:
    """Every catalog form as `(kind, action, method, body)`, DOM order."""
    return FORM_RE.findall(page)


def form(page: str, kind: str, nth: int = 0) -> tuple[str, str, str]:
    """One catalog form as `(action, method, body)`, by its class."""
    matches = [entry for entry in forms(page) if entry[0] == kind]
    assert matches, f"the page renders no {kind} form"
    _, action, method, body = matches[nth]
    return action, method, body


def payload(body: str) -> dict:
    """The JSON `/static/app.js` builds from a catalog form: scalar fields by name,
    the whole-cent delta as a whole number, and the substitution check as a
    boolean — present even unticked, so a save can clear the marker."""
    values = {name: value for name, value in INPUT_RE.findall(body)}
    if "price_delta_cents" in values:
        values["price_delta_cents"] = int(values["price_delta_cents"])
    check = CHECKBOX_RE.search(body)
    if check:
        values["is_substitution"] = "checked" in check.group(1)
    return values


def picker_options(page: str) -> list[tuple[str, str, str]]:
    """The intake picker's topping checks as `(option_id, name, delta)``."""
    return TOPPING_OPTION_RE.findall(page)


def create_group(client: TestClient, name: str) -> int:
    response = client.post("/api/modifier-groups", json={"name": name}, headers=ORIGIN)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def add_option(client: TestClient, group_id: int, payload_: dict) -> int:
    response = client.post(f"/api/modifier-groups/{group_id}/options", json=payload_, headers=ORIGIN)
    assert response.status_code == 201, response.text
    return response.json()["id"]


# --- the gate (D5: the screen is manager territory end to end) ---


def test_the_catalog_page_is_not_public(client: TestClient):
    # No session: an HTML navigation is sent to sign-in, an API-shaped request
    # keeps the 401 envelope (contracts/pages.md §1, the pages' own rule).
    html = client.get("/catalog", headers=HTML_ACCEPT, follow_redirects=False)
    assert html.status_code == 303, html.text
    assert html.headers["location"] == "/signin?next=%2Fcatalog"
    anonymous = client.get("/catalog")
    assert anonymous.status_code == 401, anonymous.text
    assert anonymous.json()["error"]["code"] == "UNAUTHORIZED", anonymous.text


def test_a_clerk_is_refused_the_screen_in_words(client: TestClient, db_path: Path):
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    login = client.post(
        "/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN
    )
    assert login.status_code == 200, login.text

    page = client.get("/catalog", headers=HTML_ACCEPT)
    assert page.status_code == 200, page.text
    assert "requires a manager" in page.text, "the page states the refusal in words"
    assert 'href="/"' in page.text, "the page links back"

    refused = client.get("/catalog")
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["code"] == "VALIDATION_ERROR", refused.text
    assert "requires a manager" in refused.json()["error"]["message"], "the refusal the endpoints give"

    # The clerk is never offered the screen: the nav link is manager-only.
    assert 'href="/catalog"' not in client.get("/recipes").text


def test_a_manager_is_offered_the_screen_and_the_live_edit_label(manager: TestClient):
    assert 'href="/catalog"' in manager.get("/recipes").text, "a manager's nav carries the catalog link"
    page = manager.get("/catalog")
    assert page.status_code == 200, page.text
    # The shared catalog's reach, labelled so a manager is not surprised (design's risk note).
    assert "applies live to every referencing dish" in page.text


# --- listing: what the screen shows a manager ---


def test_the_screen_lists_groups_and_options_with_their_state(manager: TestClient):
    group_id = create_group(manager, "Toppings")
    add_option(manager, group_id, {"name": "Extra cheese", "price_delta_cents": 100})

    articles = groups(manager.get("/catalog").text)
    assert len(articles) == 1
    classes, listed_id, article = articles[0]
    assert listed_id == str(group_id)
    assert "Toppings" in article
    assert "hidden" not in classes, "a visible group carries no hidden marker"

    rows = options(article)
    assert len(rows) == 1
    option_classes, _option_id, row = rows[0]
    assert "Extra cheese" in row
    assert "+1.00" in row, "the delta prints signed, the way the picker prints it"
    assert "hidden" not in option_classes


def test_the_screen_shows_what_an_option_consumes_and_which_dishes_reference_it(manager: TestClient):
    flour = ingredient_id(manager, "Flour")
    group_id = create_group(manager, "Extras")
    add_option(
        manager,
        group_id,
        {
            "name": "Extra flour",
            "price_delta_cents": 0,
            "ingredients": [{"ingredient_id": flour, "quantity_per_batch": "0.050"}],
        },
    )
    attach_group(manager, dish_id(manager), group_id)

    article = groups(manager.get("/catalog").text)[0][2]
    assert f"Referenced by {DISH}" in article, "the screen names what an edit will reach"
    row = options(article)[0][2]
    assert "consumes" in row and "0.050 kg of Flour" in row, "the consumption prints as the endpoint renders it"


# --- CRUD through the screen's own forms (INV-1: the endpoint is the only write path) ---


def test_the_new_group_form_creates_a_group_by_data_entry_alone(manager: TestClient):
    page = manager.get("/catalog").text
    action, method, body = form(page, "catalog-group-new")
    assert action == "/api/modifier-groups" and method == "POST"
    assert 'name="name"' in body, "the form carries the endpoint's field"

    created = manager.post(action, json={"name": "Toppings"}, headers=ORIGIN)
    assert created.status_code == 201, created.text
    group_id = created.json()["id"]
    assert f'<article class="catalog-group" data-group-id="{group_id}">' in manager.get("/catalog").text


def test_the_option_form_creates_options_with_the_substitution_rides_as_a_boolean(manager: TestClient):
    group_id = create_group(manager, "Toppings")
    page = manager.get("/catalog").text
    action, method, body = form(page, "catalog-option-new")
    assert action == f"/api/modifier-groups/{group_id}/options" and method == "POST"
    assert 'name="name"' in body and 'name="price_delta_cents"' in body
    assert 'name="is_substitution"' in body

    # Unticked: the script posts the boolean `false`, not the string a flat
    # capture would carry (the endpoint refuses anything but a boolean).
    plain = manager.post(action, json={"name": "Extra cheese", "price_delta_cents": 100, "is_substitution": False}, headers=ORIGIN)
    assert plain.status_code == 201, plain.text
    assert plain.json()["is_substitution"] is False

    ticked = manager.post(action, json={"name": "Almond milk", "price_delta_cents": 25, "is_substitution": True}, headers=ORIGIN)
    assert ticked.status_code == 201, ticked.text
    assert ticked.json()["is_substitution"] is True


def test_the_rename_form_renames_the_group_live(manager: TestClient):
    group_id = create_group(manager, "Toppings")
    add_option(manager, group_id, {"name": "Extra cheese", "price_delta_cents": 100})
    attach_group(manager, dish_id(manager), group_id)

    page = manager.get("/catalog").text
    action, method, body = form(page, "catalog-group-rename")
    assert action == f"/api/modifier-groups/{group_id}" and method == "PATCH"
    typed = payload(body)
    typed["name"] = "Extras"  # the name the manager types into the form
    renamed = manager.patch(action, json=typed, headers=ORIGIN)
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Extras"

    # Live (D4): every referencing dish sees the new name for new orders — the
    # intake picker renders the renamed group, with no dish edit.
    assert "<legend>Extras</legend>" in manager.get("/orders").text


def test_the_option_edit_form_edits_live_and_can_clear_the_substitution_marker(manager: TestClient):
    group_id = create_group(manager, "Milk")
    option_id = add_option(manager, group_id, {"name": "Almond milk", "price_delta_cents": 25, "is_substitution": True})
    attach_group(manager, dish_id(manager), group_id)

    page = manager.get("/catalog").text
    action, method, body = form(page, "catalog-option-edit")
    assert action == f"/api/modifier-groups/{group_id}/options/{option_id}" and method == "PATCH"
    saved = payload(body)
    assert saved["is_substitution"] is True, "the form reopens with the marker ticked"
    saved["name"] = "Almond milk (large)"
    saved["price_delta_cents"] = 50
    edited = manager.patch(action, json=saved, headers=ORIGIN)
    assert edited.status_code == 200, edited.text
    assert edited.json()["name"] == "Almond milk (large)"
    assert "+0.50" in manager.get("/orders").text, "the picker shows the edited option for new orders"

    # Unticking the check clears the marker: the form posts `false`.
    page = manager.get("/catalog").text
    action, method, body = form(page, "catalog-option-edit")
    saved = payload(body)
    saved["is_substitution"] = False
    cleared = manager.patch(action, json=saved, headers=ORIGIN)
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["is_substitution"] is False


# --- soft-hide: out of the picker, still in the catalog (D4) ---


def test_hiding_an_option_removes_it_from_the_picker_but_keeps_it_in_the_catalog(manager: TestClient, db_path: Path):
    group_id = create_group(manager, "Toppings")
    first = add_option(manager, group_id, {"name": "No onions", "price_delta_cents": 0})
    second = add_option(manager, group_id, {"name": "Extra cheese", "price_delta_cents": 100})
    attach_group(manager, dish_id(manager), group_id)

    assert len(picker_options(manager.get("/orders").text)) == 2, "both options are offered before the hide"

    page = manager.get("/catalog").text
    action, method, body = form(page, "catalog-option-hide")  # the first option's hide form
    assert action == f"/api/modifier-groups/{group_id}/options/{first}/hide" and method == "POST"
    hidden = manager.post(action, json=payload(body), headers=ORIGIN)
    assert hidden.status_code == 200, hidden.text
    assert hidden.json()["hidden"] is True

    # The intake picker drops the option for new orders.
    assert [option[0] for option in picker_options(manager.get("/orders").text)] == [str(second)]

    # It persists in the catalog: still listed, badged hidden, row intact.
    rows = options(groups(manager.get("/catalog").text)[0][2])
    assert len(rows) == 2
    hidden_row = next(row for row in rows if row[1] == str(first))
    assert "hidden" in hidden_row[0], "the hidden option is listed, badged"
    with db(db_path) as session:
        stored = session.get(ModifierOption, first)
        assert stored is not None and stored.hidden is True, "the row stays — soft-hide never deletes"


def test_hiding_a_group_drops_it_whole_from_the_picker_and_stays_in_the_catalog(manager: TestClient, db_path: Path):
    group_id = create_group(manager, "Toppings")
    add_option(manager, group_id, {"name": "Extra cheese", "price_delta_cents": 100})
    attach_group(manager, dish_id(manager), group_id)

    page = manager.get("/catalog").text
    action, method, body = form(page, "catalog-group-hide")
    assert action == f"/api/modifier-groups/{group_id}/hide" and method == "POST"
    hidden = manager.post(action, json=payload(body), headers=ORIGIN)
    assert hidden.status_code == 200, hidden.text
    assert hidden.json()["hidden"] is True

    # The whole group drops out of the picker for new orders.
    assert picker_options(manager.get("/orders").text) == []

    # It persists in the catalog: listed, badged hidden, and its own hide form
    # is gone — there is nothing left to hide.
    catalog = manager.get("/catalog").text
    classes, _group_id, article = groups(catalog)[0]
    assert "is-hidden" in classes
    assert "hidden" in article, "the badge names the state"
    assert not [entry for entry in forms(catalog) if entry[0] == "catalog-group-hide"]
    with db(db_path) as session:
        stored = session.get(ModifierGroup, group_id)
        assert stored is not None and stored.hidden is True, "the row stays — soft-hide never deletes"