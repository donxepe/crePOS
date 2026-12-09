"""Recipe-level dish group references (shared-topping-catalog task 2.2).

Attach/detach of catalog groups to a dish over the wire, asserted on the join and
on `recipe_toppings` — the read the intake picker renders from:

* attaching a group makes its options appear in `recipe_toppings`, keyed by the
  dish, with signed deltas, and the endpoint answers with the dish's reference
  set;
* the reference is recipe-level and mutable: saving a recipe version — price,
  lines — appends a version and cannot touch the join, and the save's own
  `modifier_groups` field upserts references in place without ever stripping one,
  so the references survive every save (the carry-forward trap stays fixed, D2/D5);
* detaching drops the group from the picker and is idempotent: a group the dish
  never referenced is still success, the reference simply is not there to remove;
* a duplicate attach is refused and leaves one reference, an unknown recipe or
  group is a 404, an unknown field is refused by name, and a non-whole
  `modifier_group_id` is refused in the request's own terms;
* any signed-in staff member may manage references — the recipe save's own gate;
  the catalog entries are manager territory (2.1), the dish's references are the
  recipe screen's.

The catalog groups and options are created over the wire through the manager
endpoints (2.1); the dish↔group join is what these tests exercise.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.cli import seed_demo
from app.db import build_engine, session_factory
from app.main import create_app
from app.models.ingredient import Ingredient
from app.models.recipe import Recipe, RecipeModifierGroup, RecipeVersion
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
    path = tmp_path / "references.db"
    monkeypatch.setenv("CREPOS_DB", str(path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", "dish-reference-test-secret")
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


@pytest.fixture()
def manager_session(client: TestClient, db_path: Path) -> TestClient:
    """A logged-in manager — the catalog groups are manager territory (2.1), so the
    tests create their groups through this client. References themselves are not
    manager territory, so the test about the gate re-logs in as the clerk."""
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    with db(db_path) as session:
        session.add(
            User(
                login_name=MANAGER_LOGIN,
                display_name="Manager",
                password_hash=hash_password(MANAGER_PASSWORD),
                role=UserRole.MANAGER,
            )
        )
        session.commit()
    response = client.post(
        "/auth/login", json={"login_name": MANAGER_LOGIN, "password": MANAGER_PASSWORD}, headers=ORIGIN
    )
    assert response.status_code == 200, response.text
    return client


def login(client: TestClient, login_name: str, password: str) -> None:
    """Swap the client's session — the login overwrites the cookie of the same client."""
    response = client.post(
        "/auth/login", json={"login_name": login_name, "password": password}, headers=ORIGIN
    )
    assert response.status_code == 200, response.text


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


def references(db_path: Path, recipe_id: int) -> list[int]:
    """The join rows as the database holds them: the groups this dish references."""
    with db(db_path) as session:
        return list(
            session.scalars(
                select(RecipeModifierGroup.modifier_group_id)
                .where(RecipeModifierGroup.recipe_id == recipe_id)
                .order_by(RecipeModifierGroup.modifier_group_id)
            ).all()
        )


def toppings(db_path: Path) -> dict:
    """What the picker offers, read through the same service the screen renders from."""
    with db(db_path) as session:
        return recipe_toppings(session)


def versions(db_path: Path, recipe_id: int) -> int:
    """How many versions the recipe carries — every save appends one."""
    with db(db_path) as session:
        return session.scalar(
            select(func.count()).select_from(RecipeVersion).where(RecipeVersion.recipe_id == recipe_id)
        )


def create_group(client: TestClient, name: str) -> dict:
    response = client.post("/api/modifier-groups", json={"name": name}, headers=ORIGIN)
    assert response.status_code == 201, response.text
    return response.json()


def add_option(client: TestClient, group_id: int, payload: dict) -> dict:
    response = client.post(f"/api/modifier-groups/{group_id}/options", json=payload, headers=ORIGIN)
    assert response.status_code == 201, response.text
    return response.json()


def attach(client: TestClient, recipe_id: int, group_id: int):
    return client.post(
        f"/api/recipes/{recipe_id}/modifier-groups", json={"modifier_group_id": group_id}, headers=ORIGIN
    )


def detach(client: TestClient, recipe_id: int, group_id: int):
    return client.delete(f"/api/recipes/{recipe_id}/modifier-groups/{group_id}", headers=ORIGIN)


def test_attaching_a_group_makes_its_options_appear_in_toppings(manager_session: TestClient, db_path: Path) -> None:
    """The task's first proof: attach over the wire, and the picker's read offers
    the group's options for the dish — with signed deltas."""
    group = create_group(manager_session, "Toppings")
    banana = add_option(manager_session, group["id"], {"name": "Banana", "price_delta_cents": 1000})
    strawberry = add_option(manager_session, group["id"], {"name": "Strawberry", "price_delta_cents": 1000})
    recipe_id = dish_id(db_path)

    response = attach(manager_session, recipe_id, group["id"])
    assert response.status_code == 201, response.text
    assert response.json() == {
        "recipe_id": recipe_id,
        "modifier_groups": [{"id": group["id"], "name": "Toppings", "hidden": False}],
    }
    assert references(db_path, recipe_id) == [group["id"]]
    assert toppings(db_path)[recipe_id] == [
        {
            "name": "Toppings",
            "options": [
                {"id": banana["id"], "name": "Banana", "price_delta": "+10.00"},
                {"id": strawberry["id"], "name": "Strawberry", "price_delta": "+10.00"},
            ],
        }
    ]


def test_any_signed_in_staff_may_attach_and_detach(manager_session: TestClient, db_path: Path) -> None:
    """The gate is the recipe save's own, not the catalog's: a clerk — the seeded
    account's default role — may manage the dish's references."""
    group = create_group(manager_session, "Toppings")
    add_option(manager_session, group["id"], {"name": "Banana", "price_delta_cents": 1000})
    recipe_id = dish_id(db_path)
    login(manager_session, DEMO_LOGIN, DEMO_PASSWORD)  # the clerk, on the same client

    attached = attach(manager_session, recipe_id, group["id"])
    assert attached.status_code == 201, attached.text
    assert references(db_path, recipe_id) == [group["id"]]

    detached = detach(manager_session, recipe_id, group["id"])
    assert detached.status_code == 200, detached.text
    assert references(db_path, recipe_id) == []
    assert recipe_id not in toppings(db_path)


def test_a_version_save_does_not_change_the_references(manager_session: TestClient, db_path: Path) -> None:
    """The task's second proof, and the carry-forward trap (D2/D5): saving the dish
    again — a new price, new lines, the group named again — appends a version; the
    save's `modifier_groups` field upserts references in place and never strips one,
    so the join survives every save."""
    group = create_group(manager_session, "Toppings")
    add_option(manager_session, group["id"], {"name": "Banana", "price_delta_cents": 1000})
    recipe_id = dish_id(db_path)
    assert attach(manager_session, recipe_id, group["id"]).status_code == 201
    versions_before = versions(db_path, recipe_id)

    flour = ingredient_id(db_path, "Flour")
    milk = ingredient_id(db_path, "Milk")
    response = manager_session.put(
        f"/api/recipes/{recipe_id}",
        json={
            "plates_per_batch": 20,
            "selling_price": "3.50",
            "lines": [
                {"ingredient_id": flour, "quantity_per_batch": "1.000"},
                {"ingredient_id": milk, "quantity_per_batch": "0.400"},
            ],
            "modifier_groups": [group["id"]],
        },
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text
    assert versions(db_path, recipe_id) == versions_before + 1, "the save appended no version"

    assert references(db_path, recipe_id) == [group["id"]]
    # The picker still offers exactly the referenced group — the join survived the
    # save untouched, and the save wrote no snapshot rows of its own (3.1).
    assert [entry["name"] for entry in toppings(db_path)[recipe_id]] == ["Toppings"]


def test_the_save_upserts_references_in_place_and_never_strips(
    manager_session: TestClient, db_path: Path
) -> None:
    """D5's carry-forward from the save side: the save's `modifier_groups` field is
    the recipe screen's reference surface — it attaches what the dish does not
    reference yet, leaves what it already references alone, and a save that omits
    the field touches nothing. A reference leaves only by detaching."""
    first = create_group(manager_session, "Toppings")
    second = create_group(manager_session, "Syrups")
    add_option(manager_session, first["id"], {"name": "Banana", "price_delta_cents": 1000})
    add_option(manager_session, second["id"], {"name": "Caramel", "price_delta_cents": 500})
    recipe_id = dish_id(db_path)
    assert attach(manager_session, recipe_id, first["id"]).status_code == 201
    versions_before = versions(db_path, recipe_id)
    payload = {
        "plates_per_batch": 20,
        "selling_price": "3.50",
        "lines": [{"ingredient_id": ingredient_id(db_path, "Flour"), "quantity_per_batch": "1.000"}],
    }

    # The same id again: the reference is a set — one reference, one version appended.
    response = manager_session.put(
        f"/api/recipes/{recipe_id}", json={**payload, "modifier_groups": [first["id"]]}, headers=ORIGIN
    )
    assert response.status_code == 201, response.text
    assert references(db_path, recipe_id) == [first["id"]]

    # A second group rides along: both referenced, the first left alone.
    response = manager_session.put(
        f"/api/recipes/{recipe_id}", json={**payload, "modifier_groups": [first["id"], second["id"]]}, headers=ORIGIN
    )
    assert response.status_code == 201, response.text
    assert references(db_path, recipe_id) == [first["id"], second["id"]]
    assert sorted(entry["name"] for entry in toppings(db_path)[recipe_id]) == ["Syrups", "Toppings"]

    # A save that omits the field touches nothing: both references survive.
    response = manager_session.put(f"/api/recipes/{recipe_id}", json=payload, headers=ORIGIN)
    assert response.status_code == 201, response.text
    assert references(db_path, recipe_id) == [first["id"], second["id"]]
    assert versions(db_path, recipe_id) == versions_before + 3, "every save appended a version"


def test_detaching_a_group_drops_it_from_the_picker_and_is_idempotent(
    manager_session: TestClient, db_path: Path
) -> None:
    group = create_group(manager_session, "Toppings")
    add_option(manager_session, group["id"], {"name": "Banana", "price_delta_cents": 1000})
    recipe_id = dish_id(db_path)
    assert attach(manager_session, recipe_id, group["id"]).status_code == 201
    assert recipe_id in toppings(db_path)

    detached = detach(manager_session, recipe_id, group["id"])
    assert detached.status_code == 200, detached.text
    assert detached.json() == {"recipe_id": recipe_id, "modifier_groups": []}
    assert references(db_path, recipe_id) == []
    assert recipe_id not in toppings(db_path)

    again = detach(manager_session, recipe_id, group["id"])
    assert again.status_code == 200, again.text
    assert again.json() == {"recipe_id": recipe_id, "modifier_groups": []}
    assert references(db_path, recipe_id) == []


def test_attaching_the_same_group_twice_is_refused(manager_session: TestClient, db_path: Path) -> None:
    group = create_group(manager_session, "Toppings")
    recipe_id = dish_id(db_path)
    assert attach(manager_session, recipe_id, group["id"]).status_code == 201

    duplicate = attach(manager_session, recipe_id, group["id"])
    body = envelope(duplicate, "VALIDATION_ERROR")
    assert f"{DISH} already references modifier group {group['id']}" in body["error"]["message"]
    assert references(db_path, recipe_id) == [group["id"]]  # still one reference


def test_an_unknown_recipe_or_group_is_404(manager_session: TestClient, db_path: Path) -> None:
    group = create_group(manager_session, "Toppings")
    recipe_id = dish_id(db_path)

    unknown_recipe = attach(manager_session, 999, group["id"])
    assert "recipe 999 does not exist" in envelope(unknown_recipe, "NOT_FOUND")["error"]["message"]
    unknown_group = attach(manager_session, recipe_id, 999)
    assert "modifier group 999 does not exist" in envelope(unknown_group, "NOT_FOUND")["error"]["message"]

    envelope(detach(manager_session, 999, group["id"]), "NOT_FOUND")
    envelope(detach(manager_session, recipe_id, 999), "NOT_FOUND")

    assert references(db_path, recipe_id) == []  # nothing written by a refusal


def test_unknown_payload_fields_are_refused_by_name(manager_session: TestClient, db_path: Path) -> None:
    group = create_group(manager_session, "Toppings")
    recipe_id = dish_id(db_path)
    response = manager_session.post(
        f"/api/recipes/{recipe_id}/modifier-groups",
        json={"modifier_group_id": group["id"], "units": "kg"},
        headers=ORIGIN,
    )
    assert "units" in envelope(response, "VALIDATION_ERROR")["error"]["message"]
    assert references(db_path, recipe_id) == []


def test_the_group_id_must_be_a_whole_number(manager_session: TestClient, db_path: Path) -> None:
    create_group(manager_session, "Toppings")  # a real group exists; the sent id is what is wrong
    recipe_id = dish_id(db_path)
    for bad in ("banana", True, 1.5, 0):
        response = manager_session.post(
            f"/api/recipes/{recipe_id}/modifier-groups",
            json={"modifier_group_id": bad},
            headers=ORIGIN,
        )
        envelope(response, "VALIDATION_ERROR")
    assert references(db_path, recipe_id) == []


def test_a_dish_can_reference_more_than_one_group(manager_session: TestClient, db_path: Path) -> None:
    """References are a set, in group-id order: both groups ride the dish."""
    toppings_group = create_group(manager_session, "Toppings")
    extras = create_group(manager_session, "Extras")
    add_option(manager_session, toppings_group["id"], {"name": "Banana", "price_delta_cents": 1000})
    add_option(manager_session, extras["id"], {"name": "Whipped cream", "price_delta_cents": 750})
    recipe_id = dish_id(db_path)

    assert attach(manager_session, recipe_id, toppings_group["id"]).status_code == 201
    second = attach(manager_session, recipe_id, extras["id"])
    assert second.status_code == 201, second.text
    assert second.json()["modifier_groups"] == [
        {"id": toppings_group["id"], "name": "Toppings", "hidden": False},
        {"id": extras["id"], "name": "Extras", "hidden": False},
    ]

    assert references(db_path, recipe_id) == [toppings_group["id"], extras["id"]]
    assert [entry["name"] for entry in toppings(db_path)[recipe_id]] == ["Toppings", "Extras"]