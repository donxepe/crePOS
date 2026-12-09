"""Integration coverage for the recipe page's topping-groups section (shared-topping-catalog 6.1).

`GET /recipes/{recipe_id}` grows a "topping groups" section: every catalog group
with its hidden badge and visible option count, marked with whether the dish
references it, and a toggle that attaches or detaches the group. The tests drive
the screen the way the repo's UI tests drive every screen — parse the rendered
markup's hooks and post to the form's own `action` — so what is proven is the
task's own verification: toggling a group on the page changes the dish's
`recipe_toppings` (read through the same service the picker renders from), and
the order-intake picker reflects it.

The payloads posted here are exactly the JSON `/static/app.js` builds from the
same forms (`groupReferencePayload`): the attach form posts `modifier_group_id`
as a whole number from its `data-group-id`; the detach form carries the group id
in its URL and posts no fields.
"""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.cli import seed_demo
from app.db import build_engine, session_factory
from app.main import create_app
from app.models.recipe import RecipeModifierGroup
from app.models.user import User, UserRole, hash_password
from app.services.recipes import recipe_toppings

BASE_URL = "http://testserver"  # TestClient's own host: the Origin the guard accepts
ORIGIN = {"Origin": BASE_URL}
HTML_ACCEPT = {"Accept": "text/html"}
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"
MANAGER_LOGIN = "manager"
MANAGER_PASSWORD = "manager-demo-password"
DISH = "Crêpe Classique"

# The rendered shapes, addressable by class so the test reads values rather than
# free text: a group row, a toggle form, the intake picker's topping block.
GROUP_RE = re.compile(r'<article class="topping-group([^"]*)" data-group-id="(\d+)">(.*?)</article>', re.DOTALL)
FORM_RE = re.compile(
    r'<form class="recipe-groups ([a-z-]+)" action="([^"]+)" data-method="(POST|DELETE)"'
    r'(?: data-group-id="(\d+)")?>(.*?)</form>',
    re.DOTALL,
)
PICKER_BLOCK_RE = re.compile(r'<div class="order-toppings" data-recipe-id="(\d+)"[^>]*>(.*?)</div>', re.DOTALL)
FIELDSET_RE = re.compile(r'<fieldset class="topping-group">(.*?)</fieldset>', re.DOTALL)
LEGEND_RE = re.compile(r"<legend>(.*?)</legend>", re.DOTALL)
PICKER_OPTION_RE = re.compile(
    r'<input type="checkbox" class="order-topping" value="(\d+)">\s*(.+?)\s*\(([^)]*)\)\s*</label>', re.DOTALL
)


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "recipe-topping-groups.db"
    monkeypatch.setenv("CREPOS_DB", str(path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", "recipe-topping-groups-test-secret")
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


def login(client: TestClient, login_name: str, password: str) -> None:
    """Swap the client's session — the login overwrites the cookie of the same client."""
    response = client.post("/auth/login", json={"login_name": login_name, "password": password}, headers=ORIGIN)
    assert response.status_code == 200, response.text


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
    """A logged-in manager — the account that curates the catalog (2.1) this
    section toggles against. Never mixed with a clerk login on the same client:
    the login overwrites the cookie."""
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    add_manager(db_path, MANAGER_LOGIN, MANAGER_PASSWORD)
    login(client, MANAGER_LOGIN, MANAGER_PASSWORD)
    return client


def dish_id(client: TestClient, name: str = DISH) -> int:
    rows = client.get("/api/recipes").json()
    by_name = {row["name"]: row for row in rows}
    assert name in by_name, f"seeded dish {name!r} missing from the catalog"
    return by_name[name]["id"]


def create_group(client: TestClient, name: str) -> int:
    response = client.post("/api/modifier-groups", json={"name": name}, headers=ORIGIN)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def add_option(client: TestClient, group_id: int, name: str, delta_cents: int) -> int:
    response = client.post(
        f"/api/modifier-groups/{group_id}/options",
        json={"name": name, "price_delta_cents": delta_cents},
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def hide_group(client: TestClient, group_id: int) -> None:
    response = client.post(f"/api/modifier-groups/{group_id}/hide", headers=ORIGIN)
    assert response.status_code == 200, response.text


def attach_group(client: TestClient, recipe_id: int, group_id: int) -> None:
    """Setup only: the dish references the group over the wire (2.2) — the toggle
    tests drive the screen's own form, never this helper."""
    response = client.post(
        f"/api/recipes/{recipe_id}/modifier-groups", json={"modifier_group_id": group_id}, headers=ORIGIN
    )
    assert response.status_code == 201, response.text


def references(db_path: Path, recipe_id: int) -> list[int]:
    """The join rows as the database holds them: the groups this dish references."""
    with db(db_path) as session:
        return list(
            session.execute(
                select(RecipeModifierGroup.modifier_group_id)
                .where(RecipeModifierGroup.recipe_id == recipe_id)
                .order_by(RecipeModifierGroup.modifier_group_id)
            ).scalars()
        )


def toppings(db_path: Path) -> dict[int, list[dict[str, object]]]:
    """What the picker offers, read through the same service the screen renders from."""
    with db(db_path) as session:
        return recipe_toppings(session)


def editor_page(client: TestClient, recipe_id: int) -> str:
    response = client.get(f"/recipes/{recipe_id}", headers=HTML_ACCEPT)
    assert response.status_code == 200, response.text
    return response.text


def row_for_group(page: str, group_id: int) -> tuple[str, str]:
    """One group row as `(classes, body)`, by its group id."""
    for classes, row_id, body in GROUP_RE.findall(page):
        if int(row_id) == group_id:
            return classes, body
    raise AssertionError(f"group {group_id} is not listed on the recipe page")


def toggle_form(body: str) -> tuple[str, str, str, str | None]:
    """The row's toggle form as `(kind, action, method, data_group_id)``."""
    match = FORM_RE.search(body)
    assert match, f"no topping-group toggle form in the row: {body!r}"
    kind, action, method, data_group_id, _ = match.groups()
    return kind, action, method, data_group_id


def post_toggle(client: TestClient, kind: str, action: str, data_group_id: str | None):
    """Drive the toggle exactly the way `/static/app.js` does
    (`groupReferencePayload`): attach posts `modifier_group_id` as a whole number
    from the form's `data-group-id`; detach carries the group id in its URL and
    posts no fields."""
    if kind == "recipe-group-attach":
        return client.post(action, json={"modifier_group_id": int(data_group_id)}, headers=ORIGIN)
    return client.request("DELETE", action, json={}, headers=ORIGIN)


def picker_block(page: str, recipe_id: int) -> str | None:
    """The dish's topping block in the intake picker, or None when the dish
    offers nothing — the block is rendered only for topping-bearing dishes."""
    for block_id, body in PICKER_BLOCK_RE.findall(page):
        if int(block_id) == recipe_id:
            return body
    return None


def picker_groups(block: str) -> list[tuple[str, list[tuple[str, str, str]]]]:
    """The block's groups as `(legend, [(option_id, name, delta)])``."""
    return [
        (LEGEND_RE.search(fieldset).group(1), PICKER_OPTION_RE.findall(fieldset))
        for fieldset in FIELDSET_RE.findall(block)
    ]


# --- listing: what the section shows ---


def test_the_editor_lists_every_catalog_group_with_its_reference_state(manager: TestClient, db_path: Path) -> None:
    """The section lists the whole catalog in name order — not creation order —
    each with its reference state, and says so in words when none exists yet."""
    recipe_id = dish_id(manager)
    # No catalog groups yet: the section says so instead of listing nothing.
    page = editor_page(manager, recipe_id)
    assert "Topping groups" in page
    assert "No catalog groups yet" in page
    assert GROUP_RE.findall(page) == []

    toppings_group = create_group(manager, "Toppings")
    extras_group = create_group(manager, "Extras")  # created second, listed first: name order
    add_option(manager, toppings_group, "Extra cheese", 50)

    page = editor_page(manager, recipe_id)
    rows = GROUP_RE.findall(page)
    assert [int(row_id) for _, row_id, _ in rows] == [extras_group, toppings_group]
    for classes, row_id, body in rows:
        assert "is-hidden" not in classes
        kind, action, method, data_group_id = toggle_form(body)
        assert (kind, method) == ("recipe-group-attach", "POST")
        assert action == f"/api/recipes/{recipe_id}/modifier-groups"
        assert data_group_id == row_id


# --- the toggle: the task's own verification ---


def test_toggling_a_group_on_the_page_changes_toppings_and_the_picker(manager: TestClient, db_path: Path) -> None:
    """The task's verification, driven through the screen's own form: attaching a
    group changes the dish's `recipe_toppings`, and the intake picker reflects it;
    the page reloads to the detach control afterwards (FR-012)."""
    recipe_id = dish_id(manager)
    group_id = create_group(manager, "Toppings")
    cheese = add_option(manager, group_id, "Extra cheese", 50)
    onions = add_option(manager, group_id, "No onions", 0)

    _, body = row_for_group(editor_page(manager, recipe_id), group_id)
    kind, action, method, data_group_id = toggle_form(body)
    assert (kind, method, data_group_id) == ("recipe-group-attach", "POST", str(group_id))

    response = post_toggle(manager, kind, action, data_group_id)
    assert response.status_code == 201, response.text

    assert references(db_path, recipe_id) == [group_id]
    offered = toppings(db_path)[recipe_id]
    assert [entry["name"] for entry in offered] == ["Toppings"]
    assert [(entry["id"], entry["name"], entry["price_delta"]) for entry in offered[0]["options"]] == [
        (cheese, "Extra cheese", "+0.50"),
        (onions, "No onions", "+0.00"),
    ]

    # The page reloads after the write: the row now offers the detach control.
    _, body = row_for_group(editor_page(manager, recipe_id), group_id)
    kind, action, method, data_group_id = toggle_form(body)
    assert (kind, method) == ("recipe-group-detach", "DELETE")
    assert action == f"/api/recipes/{recipe_id}/modifier-groups/{group_id}"

    # The intake picker reflects it: the dish's block offers the group's options.
    block = picker_block(manager.get("/orders", headers=HTML_ACCEPT).text, recipe_id)
    assert block is not None
    assert picker_groups(block) == [
        ("Toppings", [(str(cheese), "Extra cheese", "+0.50"), (str(onions), "No onions", "+0.00")])
    ]


def test_toggling_a_group_off_the_page_drops_it_from_toppings_and_the_picker(
    manager: TestClient, db_path: Path
) -> None:
    """The other direction: detaching drops the group from `recipe_toppings` and
    from the picker; the reference is simply not there afterwards."""
    recipe_id = dish_id(manager)
    group_id = create_group(manager, "Toppings")
    add_option(manager, group_id, "Extra cheese", 50)
    attach_group(manager, recipe_id, group_id)  # setup over the wire (2.2)

    _, body = row_for_group(editor_page(manager, recipe_id), group_id)
    kind, action, method, data_group_id = toggle_form(body)
    assert (kind, method) == ("recipe-group-detach", "DELETE")

    response = post_toggle(manager, kind, action, data_group_id)
    assert response.status_code == 200, response.text

    assert references(db_path, recipe_id) == []
    assert recipe_id not in toppings(db_path)
    assert picker_block(manager.get("/orders", headers=HTML_ACCEPT).text, recipe_id) is None


# --- soft-hide through the section (D4) ---


def test_a_hidden_group_is_listed_badged_and_offers_nothing(manager: TestClient, db_path: Path) -> None:
    """D4 through the screen: a hidden group stays listed — badged, and its
    reference still removable — but offers nothing to new orders."""
    recipe_id = dish_id(manager)
    group_id = create_group(manager, "Milk")
    add_option(manager, group_id, "Dairy", 0)
    hide_group(manager, group_id)
    attach_group(manager, recipe_id, group_id)

    classes, body = row_for_group(editor_page(manager, recipe_id), group_id)
    assert "is-hidden" in classes
    assert '<span class="badge hidden">hidden</span>' in body
    kind, _action, method, _ = toggle_form(body)
    assert (kind, method) == ("recipe-group-detach", "DELETE"), "the reference stays removable while hidden"

    assert recipe_id not in toppings(db_path), "the hidden group drops out whole"
    assert picker_block(manager.get("/orders", headers=HTML_ACCEPT).text, recipe_id) is None


# --- the gate: the recipe save's own (2.2) ---


def test_a_clerk_can_toggle_a_group_too(client: TestClient, db_path: Path) -> None:
    """The toggle's gate is the recipe save's own — any signed-in staff member
    (2.2): a clerk curates the dish's references, while the catalog entries
    themselves stay manager territory."""
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    add_manager(db_path, MANAGER_LOGIN, MANAGER_PASSWORD)
    login(client, MANAGER_LOGIN, MANAGER_PASSWORD)
    group_id = create_group(client, "Toppings")
    add_option(client, group_id, "Extra cheese", 50)
    login(client, DEMO_LOGIN, DEMO_PASSWORD)  # swap the session to the clerk

    recipe_id = dish_id(client)
    _, body = row_for_group(editor_page(client, recipe_id), group_id)
    kind, action, _method, data_group_id = toggle_form(body)
    response = post_toggle(client, kind, action, data_group_id)
    assert response.status_code == 201, response.text
    assert references(db_path, recipe_id) == [group_id]