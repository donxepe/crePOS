"""The customization catalog API (shared-topping-catalog task 2.1).

Manager-gated create, edit, and soft-hide of catalog groups and options, asserted at
the HTTP boundary over a throwaway database:

* a manager creates a group and options — global rows (no version anchor), whole-cent
  deltas, a substitution flag, and consumption rows resolved through the recipe save's
  own converter;
* names are unique (groups among catalog groups, options within a group), an unknown
  field is refused by name, and an unknown ingredient is a 404;
* edits are live: a rename, a new delta, or a new option reaches every referencing
  dish for new orders without any dish edit — read back through the same
  `recipe_toppings` service the picker screen renders from;
* soft-hide (D4): a hidden entry stays in the database but drops from
  `recipe_toppings`, so new orders stop offering it while the row itself remains;
* a non-manager is refused at every endpoint with `VALIDATION_ERROR`, and a refused
  request leaves no state behind.

The dish↔group reference is written straight to the database (the recipe-level join,
D2) as fixture setup — the reference endpoint over the wire is task 2.2's own file;
the catalog endpoints themselves are exercised over the wire.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.cli import seed_demo
from app.db import build_engine, session_factory
from app.main import create_app
from app.models.ingredient import Ingredient
from app.models.modifier import ModifierGroup, ModifierOption, ModifierOptionIngredient
from app.models.recipe import Recipe, RecipeModifierGroup
from app.models.user import User, UserRole, hash_password
from app.services.recipes import recipe_toppings

BASE_URL = "http://testserver"  # TestClient's own host: the Origin the guard accepts
ORIGIN = {"Origin": BASE_URL}
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"
MANAGER_LOGIN = "manager"
MANAGER_PASSWORD = "manager-demo-password"
DISH = "Crêpe Classique"


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "catalog.db"
    monkeypatch.setenv("CREPOS_DB", str(path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", "modifier-catalog-test-secret")
    return path


@pytest.fixture()
def client(db_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app()) as client:
        yield client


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
def session(client: TestClient, db_path: Path) -> TestClient:
    """A logged-in clerk: the seeded account's default role (D3) — every catalog
    endpoint is manager territory, so this is the refusing side."""
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    response = client.post(
        "/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN
    )
    assert response.status_code == 200, response.text
    return client


@pytest.fixture()
def manager_session(client: TestClient, db_path: Path) -> TestClient:
    """A logged-in manager: every catalog endpoint is manager territory. Never mixed
    with `session` in one test — the login overwrites the cookie of the same client."""
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    add_manager(db_path, MANAGER_LOGIN, MANAGER_PASSWORD)
    response = client.post(
        "/auth/login", json={"login_name": MANAGER_LOGIN, "password": MANAGER_PASSWORD}, headers=ORIGIN
    )
    assert response.status_code == 200, response.text
    return client


def envelope(response, code: str) -> dict:
    """Every refused request is `{"error": {"code", "message", "details"}}` at its status."""
    status = {"VALIDATION_ERROR": 400, "NOT_FOUND": 404}[code]
    assert response.status_code == status, f"expected {status} for {code}, got {response.status_code}: {response.text}"
    body = response.json()
    assert set(body) == {"error"}, f"refusal is not the envelope: {body}"
    assert body["error"]["code"] == code, f"expected {code}: {body}"
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]
    assert isinstance(body["error"]["details"], list)
    return body


def dish_id(db_path: Path, name: str = DISH) -> int:
    with db(db_path) as session:
        recipe_id = session.scalar(select(Recipe.id).where(Recipe.name == name))
    assert recipe_id is not None, f"no dish named {name!r}"
    return recipe_id


def ingredient_id(db_path: Path, name: str) -> int:
    with db(db_path) as session:
        found = session.scalar(select(Ingredient.id).where(Ingredient.name == name))
    assert found is not None, f"no ingredient named {name!r}"
    return found


def reference_group(db_path: Path, recipe_id: int, group_id: int) -> None:
    """The dish references the catalog group through the recipe-level join (D2) —
    written straight to the database as fixture setup; the endpoint over the wire is task 2.2's own file."""
    with db(db_path) as session:
        session.add(RecipeModifierGroup(recipe_id=recipe_id, modifier_group_id=group_id))
        session.commit()


def toppings(db_path: Path) -> dict:
    """What the picker offers, read through the same service the screen renders from."""
    with db(db_path) as session:
        return recipe_toppings(session)


def create_group(client: TestClient, name: str) -> dict:
    response = client.post("/api/modifier-groups", json={"name": name}, headers=ORIGIN)
    assert response.status_code == 201, response.text
    return response.json()


def add_option(client: TestClient, group_id: int, payload: dict) -> dict:
    response = client.post(f"/api/modifier-groups/{group_id}/options", json=payload, headers=ORIGIN)
    assert response.status_code == 201, response.text
    return response.json()


def test_a_manager_creates_a_group(manager_session: TestClient, db_path: Path) -> None:
    group = create_group(manager_session, "Toppings")
    assert set(group) == {"id", "name", "hidden", "options"}
    assert group["name"] == "Toppings"
    assert group["hidden"] is False
    assert group["options"] == []
    # D1: the group is global — no version anchor, every referencing dish offers it.
    with db(db_path) as session:
        row = session.get(ModifierGroup, group["id"])
    assert row is not None
    assert row.recipe_version_id is None
    assert row.name == "Toppings"
    assert row.hidden is False


def test_group_names_are_unique_among_catalog_groups(manager_session: TestClient, db_path: Path) -> None:
    toppings_group = create_group(manager_session, "Toppings")
    duplicate = manager_session.post("/api/modifier-groups", json={"name": "Toppings"}, headers=ORIGIN)
    assert "already exists" in envelope(duplicate, "VALIDATION_ERROR")["error"]["message"]
    syrups = create_group(manager_session, "Syrups")
    collision = manager_session.patch(
        f"/api/modifier-groups/{toppings_group['id']}", json={"name": "Syrups"}, headers=ORIGIN
    )
    assert "already named" in envelope(collision, "VALIDATION_ERROR")["error"]["message"]
    # Renaming to its own name is not a collision.
    same = manager_session.patch(f"/api/modifier-groups/{syrups['id']}", json={"name": "Syrups"}, headers=ORIGIN)
    assert same.status_code == 200, same.text


def test_a_manager_renames_a_group_live(manager_session: TestClient, db_path: Path) -> None:
    group = create_group(manager_session, "Toppings")
    option = add_option(manager_session, group["id"], {"name": "Banana", "price_delta_cents": 1000})
    recipe_id = dish_id(db_path)
    reference_group(db_path, recipe_id, group["id"])
    assert toppings(db_path)[recipe_id] == [
        {"name": "Toppings", "options": [{"id": option["id"], "name": "Banana", "price_delta": "+10.00"}]}
    ]
    renamed = manager_session.patch(
        f"/api/modifier-groups/{group['id']}", json={"name": "Extras"}, headers=ORIGIN
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Extras"
    # Live edit: the referencing dish sees the new name for new orders, no dish edit.
    assert toppings(db_path)[recipe_id][0]["name"] == "Extras"


def test_a_manager_creates_options(manager_session: TestClient, db_path: Path) -> None:
    group = create_group(manager_session, "Toppings")
    plain = add_option(manager_session, group["id"], {"name": "No onions", "price_delta_cents": 0})
    assert plain == {
        "id": plain["id"],
        "name": "No onions",
        "price_delta": "0.00",
        "is_substitution": False,
        "hidden": False,
        "ingredients": [],
    }
    flour = ingredient_id(db_path, "Flour")
    consuming = add_option(
        manager_session,
        group["id"],
        {
            "name": "Extra flour",
            "price_delta_cents": 50,
            "ingredients": [{"ingredient_id": flour, "quantity_per_batch": "0.050"}],
        },
    )
    assert consuming["price_delta"] == "0.50"
    assert consuming["ingredients"] == [{"ingredient_id": flour, "quantity": "0.050"}]
    substituting = add_option(
        manager_session, group["id"], {"name": "Almond milk", "price_delta_cents": 25, "is_substitution": True}
    )
    assert substituting["is_substitution"] is True
    # The consumption row is stored in minor units (kg -> mg).
    with db(db_path) as session:
        rows = session.scalars(
            select(ModifierOptionIngredient).where(ModifierOptionIngredient.modifier_option_id == consuming["id"])
        ).all()
    assert [(row.ingredient_id, row.quantity_per_batch) for row in rows] == [(flour, 50000)]


def test_an_option_needs_a_name_and_a_whole_cent_delta(manager_session: TestClient, db_path: Path) -> None:
    group = create_group(manager_session, "Toppings")
    for payload in (
        {},
        {"name": "  ", "price_delta_cents": 0},
        {"name": "Banana"},  # no delta
        {"name": "Banana", "price_delta_cents": 1.5},  # a float is not whole cents
        {"name": "Banana", "price_delta_cents": True},  # a bool is not a number
    ):
        response = manager_session.post(
            f"/api/modifier-groups/{group['id']}/options", json=payload, headers=ORIGIN
        )
        envelope(response, "VALIDATION_ERROR")
    # A refused request leaves no state behind.
    with db(db_path) as session:
        assert session.scalars(select(ModifierOption.id)).all() == []


def test_option_names_are_unique_within_a_group(manager_session: TestClient, db_path: Path) -> None:
    group = create_group(manager_session, "Toppings")
    add_option(manager_session, group["id"], {"name": "Banana", "price_delta_cents": 0})
    duplicate = manager_session.post(
        f"/api/modifier-groups/{group['id']}/options",
        json={"name": "Banana", "price_delta_cents": 100},
        headers=ORIGIN,
    )
    assert "already has an option named" in envelope(duplicate, "VALIDATION_ERROR")["error"]["message"]


def test_a_manager_edits_an_option_live(manager_session: TestClient, db_path: Path) -> None:
    group = create_group(manager_session, "Toppings")
    option = add_option(manager_session, group["id"], {"name": "Banana", "price_delta_cents": 1000})
    recipe_id = dish_id(db_path)
    reference_group(db_path, recipe_id, group["id"])
    assert toppings(db_path)[recipe_id][0]["options"][0]["price_delta"] == "+10.00"
    edited = manager_session.patch(
        f"/api/modifier-groups/{group['id']}/options/{option['id']}",
        json={"price_delta_cents": 1250},
        headers=ORIGIN,
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["price_delta"] == "12.50"
    # New orders use the new delta, without any dish edit.
    assert toppings(db_path)[recipe_id][0]["options"][0]["price_delta"] == "+12.50"
    renamed = manager_session.patch(
        f"/api/modifier-groups/{group['id']}/options/{option['id']}",
        json={"name": "Banana (large)", "is_substitution": True},
        headers=ORIGIN,
    )
    assert renamed.json()["name"] == "Banana (large)"
    assert renamed.json()["is_substitution"] is True
    assert toppings(db_path)[recipe_id][0]["options"][0]["name"] == "Banana (large)"


def test_option_ingredients_replace_wholesale(manager_session: TestClient, db_path: Path) -> None:
    group = create_group(manager_session, "Toppings")
    flour = ingredient_id(db_path, "Flour")
    milk = ingredient_id(db_path, "Milk")
    option = add_option(
        manager_session,
        group["id"],
        {
            "name": "Extra batter",
            "price_delta_cents": 100,
            "ingredients": [
                {"ingredient_id": flour, "quantity_per_batch": "0.050"},
                {"ingredient_id": milk, "quantity_per_batch": "0.100"},
            ],
        },
    )
    assert len(option["ingredients"]) == 2
    replaced = manager_session.patch(
        f"/api/modifier-groups/{group['id']}/options/{option['id']}",
        json={"ingredients": [{"ingredient_id": milk, "quantity_per_batch": "0.020"}]},
        headers=ORIGIN,
    )
    assert replaced.json()["ingredients"] == [{"ingredient_id": milk, "quantity": "0.020"}]
    with db(db_path) as session:
        rows = session.scalars(
            select(ModifierOptionIngredient).where(ModifierOptionIngredient.modifier_option_id == option["id"])
        ).all()
    assert [(row.ingredient_id, row.quantity_per_batch) for row in rows] == [(milk, 20)]  # L -> mL
    cleared = manager_session.patch(
        f"/api/modifier-groups/{group['id']}/options/{option['id']}", json={"ingredients": []}, headers=ORIGIN
    )
    assert cleared.json()["ingredients"] == []
    with db(db_path) as session:
        assert (
            session.scalars(
                select(ModifierOptionIngredient).where(ModifierOptionIngredient.modifier_option_id == option["id"])
            ).all()
            == []
        )


def test_a_patch_needs_something_to_change(manager_session: TestClient, db_path: Path) -> None:
    group = create_group(manager_session, "Toppings")
    option = add_option(manager_session, group["id"], {"name": "Banana", "price_delta_cents": 1000})
    empty_option = manager_session.patch(
        f"/api/modifier-groups/{group['id']}/options/{option['id']}", json={}, headers=ORIGIN
    )
    assert "at least one of" in envelope(empty_option, "VALIDATION_ERROR")["error"]["message"]
    empty_group = manager_session.patch(f"/api/modifier-groups/{group['id']}", json={}, headers=ORIGIN)
    assert "needs a name" in envelope(empty_group, "VALIDATION_ERROR")["error"]["message"]


def test_a_manager_hides_an_option(manager_session: TestClient, db_path: Path) -> None:
    group = create_group(manager_session, "Toppings")
    banana = add_option(manager_session, group["id"], {"name": "Banana", "price_delta_cents": 1000})
    add_option(manager_session, group["id"], {"name": "Whipped cream", "price_delta_cents": 750})
    recipe_id = dish_id(db_path)
    reference_group(db_path, recipe_id, group["id"])
    hidden = manager_session.post(f"/api/modifier-groups/{group['id']}/options/{banana['id']}/hide", headers=ORIGIN)
    assert hidden.status_code == 200, hidden.text
    assert hidden.json()["hidden"] is True
    # D4: soft-hide — the row stays in the database, never deleted.
    with db(db_path) as session:
        row = session.get(ModifierOption, banana["id"])
    assert row is not None and row.hidden is True and row.name == "Banana"
    # The picker drops it; the group and the other option remain.
    offered = toppings(db_path)[recipe_id][0]
    assert offered["name"] == "Toppings"
    assert [option["name"] for option in offered["options"]] == ["Whipped cream"]
    # Idempotent: hiding twice is still hidden.
    again = manager_session.post(f"/api/modifier-groups/{group['id']}/options/{banana['id']}/hide", headers=ORIGIN)
    assert again.status_code == 200 and again.json()["hidden"] is True


def test_a_manager_hides_a_group(manager_session: TestClient, db_path: Path) -> None:
    group = create_group(manager_session, "Toppings")
    add_option(manager_session, group["id"], {"name": "Banana", "price_delta_cents": 1000})
    recipe_id = dish_id(db_path)
    reference_group(db_path, recipe_id, group["id"])
    hidden = manager_session.post(f"/api/modifier-groups/{group['id']}/hide", headers=ORIGIN)
    assert hidden.status_code == 200, hidden.text
    assert hidden.json()["hidden"] is True
    # D4: soft-hide — the row stays in the database, never deleted.
    with db(db_path) as session:
        row = session.get(ModifierGroup, group["id"])
    assert row is not None and row.hidden is True
    # The group drops out whole: the dish offers nothing.
    assert recipe_id not in toppings(db_path)


def test_a_new_option_reaches_referencing_dishes_without_dish_edits(manager_session: TestClient, db_path: Path) -> None:
    # The spec's live-edit scenario: a dish references the group, and a new option
    # reaches it for new orders with no dish edit.
    group = create_group(manager_session, "Toppings")
    recipe_id = dish_id(db_path)
    reference_group(db_path, recipe_id, group["id"])
    assert recipe_id not in toppings(db_path)  # nothing to offer yet
    banana = add_option(manager_session, group["id"], {"name": "Banana", "price_delta_cents": 1000})
    assert toppings(db_path)[recipe_id] == [
        {"name": "Toppings", "options": [{"id": banana["id"], "name": "Banana", "price_delta": "+10.00"}]}
    ]


def test_a_non_manager_is_refused_everywhere(session: TestClient, db_path: Path) -> None:
    create = session.post("/api/modifier-groups", json={"name": "Toppings"}, headers=ORIGIN)
    assert "requires a manager" in envelope(create, "VALIDATION_ERROR")["error"]["message"]
    rename = session.patch("/api/modifier-groups/1", json={"name": "Extras"}, headers=ORIGIN)
    envelope(rename, "VALIDATION_ERROR")
    hide_group = session.post("/api/modifier-groups/1/hide", headers=ORIGIN)
    envelope(hide_group, "VALIDATION_ERROR")
    add = session.post(
        "/api/modifier-groups/1/options", json={"name": "Banana", "price_delta_cents": 1000}, headers=ORIGIN
    )
    envelope(add, "VALIDATION_ERROR")
    edit = session.patch("/api/modifier-groups/1/options/1", json={"price_delta_cents": 2000}, headers=ORIGIN)
    envelope(edit, "VALIDATION_ERROR")
    hide_option = session.post("/api/modifier-groups/1/options/1/hide", headers=ORIGIN)
    envelope(hide_option, "VALIDATION_ERROR")
    # A refused request leaves no state behind: nothing was created or changed.
    with db(db_path) as db_session:
        assert db_session.scalars(select(ModifierGroup.id)).all() == []
        assert db_session.scalars(select(ModifierOption.id)).all() == []


def test_unknown_entries_are_404(manager_session: TestClient, db_path: Path) -> None:
    missing_group = manager_session.patch("/api/modifier-groups/999", json={"name": "Extras"}, headers=ORIGIN)
    envelope(missing_group, "NOT_FOUND")
    missing_hide = manager_session.post("/api/modifier-groups/999/hide", headers=ORIGIN)
    envelope(missing_hide, "NOT_FOUND")
    group = create_group(manager_session, "Toppings")
    other = create_group(manager_session, "Syrups")
    option = add_option(manager_session, group["id"], {"name": "Banana", "price_delta_cents": 1000})
    # An option must belong to the group in the path.
    wrong_group = manager_session.patch(
        f"/api/modifier-groups/{other['id']}/options/{option['id']}",
        json={"price_delta_cents": 2000},
        headers=ORIGIN,
    )
    envelope(wrong_group, "NOT_FOUND")
    wrong_hide = manager_session.post(
        f"/api/modifier-groups/{other['id']}/options/{option['id']}/hide", headers=ORIGIN
    )
    envelope(wrong_hide, "NOT_FOUND")


def test_unknown_fields_are_refused_by_name(manager_session: TestClient, db_path: Path) -> None:
    response = manager_session.post(
        "/api/modifier-groups", json={"name": "Toppings", "colour": "red"}, headers=ORIGIN
    )
    assert "colour" in envelope(response, "VALIDATION_ERROR")["error"]["message"]
    group = create_group(manager_session, "Syrups")
    response = manager_session.post(
        f"/api/modifier-groups/{group['id']}/options",
        json={"name": "Banana", "price_delta_cents": 100, "units": "each"},
        headers=ORIGIN,
    )
    assert "units" in envelope(response, "VALIDATION_ERROR")["error"]["message"]


def test_an_unknown_ingredient_is_404(manager_session: TestClient, db_path: Path) -> None:
    group = create_group(manager_session, "Toppings")
    response = manager_session.post(
        f"/api/modifier-groups/{group['id']}/options",
        json={
            "name": "Banana",
            "price_delta_cents": 100,
            "ingredients": [{"ingredient_id": 999, "quantity_per_batch": "0.050"}],
        },
        headers=ORIGIN,
    )
    assert "which does not exist" in envelope(response, "NOT_FOUND")["error"]["message"]


def test_a_zero_quantity_consumption_row_is_refused(manager_session: TestClient, db_path: Path) -> None:
    """An option's consumption quantity is validated in the request's terms: a zero
    quantity is the request's mistake, refused naming the field, and the option is
    not written."""
    group = create_group(manager_session, "Toppings")
    flour = ingredient_id(db_path, "Flour")
    response = manager_session.post(
        f"/api/modifier-groups/{group['id']}/options",
        json={
            "name": "Extra flour",
            "price_delta_cents": 50,
            "ingredients": [{"ingredient_id": flour, "quantity_per_batch": "0.000"}],
        },
        headers=ORIGIN,
    )
    assert "quantity_per_batch" in envelope(response, "VALIDATION_ERROR")["error"]["message"]
    with db(db_path) as db_session:
        assert db_session.scalars(select(ModifierOption.id)).all() == []


@pytest.mark.parametrize("value", ["yes", 1])
def test_a_non_boolean_is_substitution_is_refused_without_writing(
    manager_session: TestClient, db_path: Path, value
) -> None:
    """The flag is a boolean in the request's terms — the save used to enforce it,
    and 3.1 moved the payload's own validation to the catalog: a non-boolean is
    refused naming the field, and the option is not written."""
    group = create_group(manager_session, "Toppings")
    response = manager_session.post(
        f"/api/modifier-groups/{group['id']}/options",
        json={"name": "Extra cheese", "price_delta_cents": 50, "is_substitution": value},
        headers=ORIGIN,
    )
    assert "is_substitution" in envelope(response, "VALIDATION_ERROR")["error"]["message"]
    with db(db_path) as db_session:
        assert db_session.scalars(select(ModifierOption.id)).all() == []