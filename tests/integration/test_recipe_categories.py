"""The recipe saves carry the dish's category; the catalog reports it (dish-categories 3.1).

The dish-categories spec delta and design pin the contract these tests encode:

* "The recipe catalog reports each dish's category. The recipe catalog SHALL
  report each dish's category, so a consumer can present dishes grouped by
  category." — WHEN the recipe catalog is read THEN each dish's entry reports
  its category, or none when uncategorized. (spec R6)
* "A retired category cannot be assigned to a dish. A retired category SHALL NOT
  be selectable when assigning a dish to a category." (spec R5) — and design D7
  gives categories no attach/detach endpoints: "a single FK on the recipe, so no
  attach/detach endpoints like `/{recipe_id}/modifier-groups`". The recipe save
  path is the only assignment, so the guard rides on the saves.
* Design D5: "`recipe_catalog` carries the category per dish: `category` =
  `{id, name, sort_order}` or `null`. Additive key; the contract tests assert
  the catalog header by subset (`<= set(header)`), so adding it is safe.
  Carrying `sort_order` lets the intake grid order sections without a second
  read."
* Design D7: "`POST /api/recipes` (new dish) and `PUT /api/recipes/{id}` (editor
  save) accept `category_id`."
* Design D4: the picker "offers 'uncategorized' as a real choice, so a manager
  can move dishes out of a category before retiring it. Without this, a
  referenced category could never be retired." — an explicit `category_id: null`
  is that choice.

The tests pin:

* a new dish can be created in a category (`POST` with `category_id`), and an
  uncategorized dish — the seeded one, or one created without `category_id` —
  reports `"category": null` on its catalog row (spec R6's "or none");
* a save moves a dish to a category (`PUT` with `category_id`) and can move it
  out again (`PUT` with `category_id: null`, D4's unblock path);
* the catalog row's `category` is exactly `{id, name, sort_order}` — the
  category's live row, so a rename is reflected on every dish's entry — and
  the key is additive: the header's contract keys all remain (D5);
* the retired-category guard rides on the saves (R5 through D7): both saves
  refuse a retired category in the guard's own terms — the refusal names the
  retired category, not an unknown field — leaving no dish behind from the
  `POST` and the dish's category untouched by the `PUT`; an unknown category
  is `NOT_FOUND`, the guard's own vocabulary (pinned at the service level in
  2.1).

RED until dish-categories 3.2 exists: the save path must accept `category_id`
in the recipe save payload (no longer refused as an unknown field), resolve a
non-null id through `app.services.categories.assignable_category(session,
category_id) -> Category` (retired → `VALIDATION_ERROR`, unknown →
`NOT_FOUND`), set `Recipe.category_id` — an explicit `null` means
uncategorized — and every `recipe_header`/`recipe_catalog` row must carry an
additive `category` key: `{id, name, sort_order}` of the category's live row,
or `null` when the dish is uncategorized.
"""

from fastapi.testclient import TestClient
from helpers import ORIGIN

DISH = "Crêpe Classique"  # the dish the quickstart demo seeds
NEW_DISH = "Café con Leche"  # a dish name the demo seed never uses
UNKNOWN_CATEGORY_ID = 999_999

# The seeded dish's own lines, restated so the PUT saves below re-save the dish
# as it stands (quickstart.md §Demo seed data).
CREPE_LINES = (("Flour", "1.000"), ("Milk", "0.400"), ("Butter", "0.200"), ("Sugar", "0.100"))
# The catalog header's keys before the change — design D5: the `category` key
# is additive, so all of them must remain.
HEADER_KEYS = {
    "id",
    "name",
    "version",
    "created_at",
    "plates_per_batch",
    "selling_price",
    "cost_per_batch",
    "cost_per_plate",
    "margin",
    "lines",
}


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


def create_category(client: TestClient, name: str) -> dict:
    response = client.post("/api/categories", json={"name": name}, headers=ORIGIN)
    assert response.status_code == 201, response.text
    return response.json()


def retire_category(client: TestClient, category: dict) -> None:
    response = client.post(f"/api/categories/{category['id']}/hide", headers=ORIGIN)
    assert response.status_code == 200, response.text
    assert response.json()["hidden"] is True


def ingredient_id(session: TestClient, name: str) -> int:
    response = session.get("/api/ingredients?low_stock=all")
    assert response.status_code == 200, response.text
    matches = [item for item in response.json() if item["name"] == name]
    assert matches, f"no ingredient named {name!r}"
    return matches[0]["id"]


def crepe_lines(session: TestClient) -> list[dict]:
    """The seeded dish's lines as a save payload — a PUT re-saves the dish as it stands."""
    return [
        {"ingredient_id": ingredient_id(session, name), "quantity_per_batch": quantity}
        for name, quantity in CREPE_LINES
    ]


def catalog_row(session: TestClient, name: str) -> dict:
    """One dish's row from `GET /api/recipes` — the catalog the intake grid will read."""
    response = session.get("/api/recipes")
    assert response.status_code == 200, response.text
    matches = [row for row in response.json() if row["name"] == name]
    assert matches, f"no dish named {name!r} in the catalog"
    return matches[0]


def assert_reports_category(row: dict, category: dict) -> None:
    """D5's shape: the category's row, exactly `{id, name, sort_order}`."""
    reported = row["category"]
    assert isinstance(reported, dict), f"category must be reported as an object: {reported!r}"
    assert set(reported) == {"id", "name", "sort_order"}, f"category keys: {set(reported)!r}"
    assert isinstance(reported["id"], int) and reported["id"] == category["id"]
    assert reported["name"] == category["name"]
    assert isinstance(reported["sort_order"], int) and reported["sort_order"] == category["sort_order"]


def test_a_new_dish_can_be_created_in_a_category(manager: TestClient) -> None:
    # R2 + R6: a dish is assignable at creation (design D7's `POST`), and the
    # assignment is observable on the catalog, not merely accepted.
    category = create_category(manager, "Bebidas")
    created = manager.post(
        "/api/recipes",
        json={
            "name": NEW_DISH,
            "plates_per_batch": 10,
            "selling_price": "4.00",
            "lines": [{"ingredient_id": ingredient_id(manager, "Flour"), "quantity_per_batch": "0.500"}],
            "category_id": category["id"],
        },
        headers=ORIGIN,
    )
    assert created.status_code == 201, created.text
    assert_reports_category(catalog_row(manager, NEW_DISH), category)


def test_an_uncategorized_dish_reports_a_null_category(manager: TestClient) -> None:
    # R6's "or none when uncategorized": the seeded dish never had a category,
    # and a dish created without `category_id` is uncategorized (no backfill,
    # design D9) — both report the key with `null`, not a missing key.
    seeded = catalog_row(manager, DISH)
    assert "category" in seeded and seeded["category"] is None, (
        f"an uncategorized dish must carry the `category` key with null: {seeded!r}"
    )
    created = manager.post(
        "/api/recipes",
        json={
            "name": NEW_DISH,
            "plates_per_batch": 10,
            "selling_price": "4.00",
            "lines": [{"ingredient_id": ingredient_id(manager, "Flour"), "quantity_per_batch": "0.500"}],
        },
        headers=ORIGIN,
    )
    assert created.status_code == 201, created.text
    fresh = catalog_row(manager, NEW_DISH)
    assert "category" in fresh and fresh["category"] is None, (
        f"a dish created without `category_id` is uncategorized: {fresh!r}"
    )


def test_saving_a_dish_moves_it_to_a_category(manager: TestClient) -> None:
    # D7's `PUT` (the editor save): the assignment is observable on the catalog.
    category = create_category(manager, "Bebidas")
    recipe_id = catalog_row(manager, DISH)["id"]
    saved = manager.put(
        f"/api/recipes/{recipe_id}",
        json={
            "plates_per_batch": 20,
            "selling_price": "3.00",
            "lines": crepe_lines(manager),
            "category_id": category["id"],
        },
        headers=ORIGIN,
    )
    assert saved.status_code == 201, saved.text
    assert_reports_category(catalog_row(manager, DISH), category)


def test_saving_a_dish_can_move_it_out_of_its_category(manager: TestClient) -> None:
    # D4's unblock path: "uncategorized" is a real choice — an explicit
    # `category_id: null` moves the dish out, which is what lets a category be
    # retired once its dishes have moved.
    category = create_category(manager, "Bebidas")
    recipe_id = catalog_row(manager, DISH)["id"]
    assigned = manager.put(
        f"/api/recipes/{recipe_id}",
        json={
            "plates_per_batch": 20,
            "selling_price": "3.00",
            "lines": crepe_lines(manager),
            "category_id": category["id"],
        },
        headers=ORIGIN,
    )
    assert assigned.status_code == 201, assigned.text
    assert_reports_category(catalog_row(manager, DISH), category)

    moved_out = manager.put(
        f"/api/recipes/{recipe_id}",
        json={
            "plates_per_batch": 20,
            "selling_price": "3.00",
            "lines": crepe_lines(manager),
            "category_id": None,
        },
        headers=ORIGIN,
    )
    assert moved_out.status_code == 201, moved_out.text
    row = catalog_row(manager, DISH)
    assert "category" in row and row["category"] is None, f"the dish must be uncategorized again: {row!r}"


def test_the_catalog_reports_a_categories_current_name(manager: TestClient) -> None:
    # D5 carries the category's live row: renaming a category is reflected on
    # every dish's catalog entry — the name is not snapshotted at assignment.
    category = create_category(manager, "Bebidas")
    recipe_id = catalog_row(manager, DISH)["id"]
    assigned = manager.put(
        f"/api/recipes/{recipe_id}",
        json={
            "plates_per_batch": 20,
            "selling_price": "3.00",
            "lines": crepe_lines(manager),
            "category_id": category["id"],
        },
        headers=ORIGIN,
    )
    assert assigned.status_code == 201, assigned.text

    renamed = manager.patch(f"/api/categories/{category['id']}", json={"name": "Bebidas Frías"}, headers=ORIGIN)
    assert renamed.status_code == 200, renamed.text

    row = catalog_row(manager, DISH)
    reported = row["category"]
    assert set(reported) == {"id", "name", "sort_order"}, f"category keys: {set(reported)!r}"
    assert reported["id"] == category["id"] and reported["sort_order"] == category["sort_order"]
    assert reported["name"] == "Bebidas Frías", f"the catalog must report the live name: {reported!r}"


def test_the_category_key_is_additive_to_the_catalog_header(manager: TestClient) -> None:
    # D5's safety claim: the key is additive — the header's contract keys all
    # remain, so the subset-asserted catalog contract tests keep passing.
    row = catalog_row(manager, DISH)
    assert HEADER_KEYS <= set(row), f"catalog header keys {set(row)!r} must keep the contract keys"
    assert "category" in row, f"the catalog row must carry the `category` key: {row!r}"


def test_a_retired_category_is_refused_by_the_save_path(manager: TestClient) -> None:
    # R5 through D7: the saves are the only assignment, so the guard rides on
    # them. The refusal is the guard's — it names the retired category, not an
    # unknown field — and leaves nothing behind: no dish row from the `POST`,
    # the dish's category untouched by the `PUT`.
    retired = create_category(manager, "Temporal")
    retire_category(manager, retired)

    refused_post = manager.post(
        "/api/recipes",
        json={
            "name": NEW_DISH,
            "plates_per_batch": 10,
            "selling_price": "4.00",
            "lines": [{"ingredient_id": ingredient_id(manager, "Flour"), "quantity_per_batch": "0.500"}],
            "category_id": retired["id"],
        },
        headers=ORIGIN,
    )
    error = envelope(refused_post, "VALIDATION_ERROR")["error"]
    assert "retired" in error["message"], (
        f"the refusal must name the retired category, not reject the field: {error['message']!r}"
    )
    listed = manager.get("/api/recipes")
    assert listed.status_code == 200, listed.text
    assert all(row["name"] != NEW_DISH for row in listed.json()), "the refused create left a dish behind"

    refused_put = manager.put(
        f"/api/recipes/{catalog_row(manager, DISH)['id']}",
        json={
            "plates_per_batch": 20,
            "selling_price": "3.00",
            "lines": crepe_lines(manager),
            "category_id": retired["id"],
        },
        headers=ORIGIN,
    )
    error = envelope(refused_put, "VALIDATION_ERROR")["error"]
    assert "retired" in error["message"], f"the refusal must name the retired category: {error['message']!r}"
    row = catalog_row(manager, DISH)
    assert "category" in row and row["category"] is None, f"the refused save changed the dish's category: {row!r}"


def test_an_unknown_category_is_refused_by_both_saves(manager: TestClient) -> None:
    # The guard's own vocabulary rides on the saves: an unknown category is
    # `NOT_FOUND` — the refusal `assignable_category` answers (pinned at the
    # service level in 2.1) — on both endpoints.
    recipe_id = catalog_row(manager, DISH)["id"]
    refused_post = manager.post(
        "/api/recipes",
        json={
            "name": NEW_DISH,
            "plates_per_batch": 10,
            "selling_price": "4.00",
            "lines": [{"ingredient_id": ingredient_id(manager, "Flour"), "quantity_per_batch": "0.500"}],
            "category_id": UNKNOWN_CATEGORY_ID,
        },
        headers=ORIGIN,
    )
    envelope(refused_post, "NOT_FOUND")
    refused_put = manager.put(
        f"/api/recipes/{recipe_id}",
        json={
            "plates_per_batch": 20,
            "selling_price": "3.00",
            "lines": crepe_lines(manager),
            "category_id": UNKNOWN_CATEGORY_ID,
        },
        headers=ORIGIN,
    )
    envelope(refused_put, "NOT_FOUND")