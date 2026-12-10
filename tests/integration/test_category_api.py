"""The dish-category API: manager-gated create, rename, reorder, and guarded retire
(dish-categories 2.1).

The dish-categories spec delta and design pin the contract these tests encode:

* "Categories are managed by managers. Managers SHALL be able to create, rename,
  and reorder categories. Each category SHALL have a unique name and a
  manager-chosen display order." (spec R1)
* "A category cannot be retired while dishes reference it. Managers SHALL be able
  to retire a category. A category whose dishes still reference it SHALL NOT be
  retired until those dishes are moved to another category or left uncategorized."
  (spec R4)
* "A retired category cannot be assigned to a dish. A retired category SHALL NOT
  be selectable when assigning a dish to a category." (spec R5)
* Design D1: "`name` is trimmed and unique; `sort_order` is an integer the
  manager controls" — and new categories "append at the end (`sort_order` =
  max+1)" (the design's Risks).
* Design D3: "Retiring sets `hidden`; the API refuses to hide a category while
  any `Recipe.category_id` still references it, and a hidden category is not
  offered when assigning a dish" — the deliberate divergence from the modifier
  catalog's soft-hide, which lets dishes keep referencing a hidden group.

The tests pin:

* a manager creates a category — the answer row is exactly
  `{id, name, sort_order, hidden}`, the name is trimmed, and new categories
  append at the end (`sort_order` grows);
* a duplicate name is refused at create and at rename, while renaming to its
  own name is not a collision;
* a manager renames and reorders — one PATCH carries `name` and/or
  `sort_order`, the new display order is recorded in the database, and an
  empty PATCH is refused;
* retire (`POST /api/categories/{id}/hide`): an empty category is retired —
  the row stays, `hidden` is true, hiding twice is idempotent — and retiring
  a category a dish references is refused (400), leaving the category visible
  and the dish's reference intact (the D3 guard the risk register pins);
* a retired category is not assignable: `assignable_category` answers the row
  for a visible category and refuses a hidden one (`VALIDATION_ERROR`) or an
  unknown one (`NOT_FOUND`) — pinned as a service function because design D7
  gives categories no attach endpoint: the recipe save path (3.2) is the only
  assignment, and it will call this guard;
* a non-manager is refused at every endpoint with `VALIDATION_ERROR`, leaving
  no state behind, and unknown entries are 404s.

RED until `src/app/api/categories.py` and `src/app/services/categories.py`
(dish-categories 2.2) exist: the implementation task must provide
`create_categories_router()` — an `APIRouter` on prefix `/api/categories`,
mounted by `app.main.create_app` — with `POST /api/categories` (create, 201),
`PATCH /api/categories/{id}` (rename and/or reorder, 200), and
`POST /api/categories/{id}/hide` (guarded retire, 200), every endpoint
manager-gated; and `assignable_category(session, category_id) -> Category` on
`app.services.categories`: the row for a visible category, `DomainError`
`NOT_FOUND` when the category is missing, `DomainError` `VALIDATION_ERROR`
when it is hidden.
"""

from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from helpers import ORIGIN
from sqlalchemy import select

from app.db import build_engine, session_factory
from app.errors import NOT_FOUND, VALIDATION_ERROR, DomainError
from app.models.category import Category
from app.models.recipe import Recipe
from app.services.categories import assignable_category

DISH = "Crêpe Classique"  # the dish the quickstart demo seeds


@contextmanager
def db(db_path: Path):
    """A session over the test database; the engine is disposed afterwards."""
    engine = build_engine(db_path)
    try:
        with session_factory(engine)() as session:
            yield session
    finally:
        engine.dispose()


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


def dish_in_category(db_path: Path, category_id: int) -> int:
    """The seeded dish references the category, written straight to the database
    as fixture setup — the `category_id` column exists since 1.2; assignment
    over the wire is the recipe save path's, task 3.2."""
    with db(db_path) as session:
        recipe = session.scalar(select(Recipe).where(Recipe.name == DISH))
        assert recipe is not None, f"no dish named {DISH!r}"
        recipe.category_id = category_id
        session.commit()
        return recipe.id


def test_a_manager_creates_a_category(manager: TestClient, db_path: Path) -> None:
    category = create_category(manager, "Bebidas")
    assert set(category) == {"id", "name", "sort_order", "hidden"}
    assert category["name"] == "Bebidas"
    assert category["hidden"] is False
    assert isinstance(category["sort_order"], int)
    # The answer is what the database holds: a real category row (D1).
    with db(db_path) as session:
        row = session.get(Category, category["id"])
    assert row is not None
    assert row.name == "Bebidas"
    assert row.hidden is False
    assert row.sort_order == category["sort_order"]


def test_new_categories_append_at_the_end(manager: TestClient) -> None:
    # The design's Risks: a new category appends at the end (sort_order =
    # max + 1), so the manager's curated order starts as the creation order.
    first = create_category(manager, "Entrantes")
    second = create_category(manager, "Bebidas")
    assert second["sort_order"] > first["sort_order"]


def test_a_category_name_is_trimmed_and_never_blank(manager: TestClient, db_path: Path) -> None:
    # D1: "name is trimmed and unique" — the catalog names' own rule.
    category = create_category(manager, "  Bebidas  ")
    assert category["name"] == "Bebidas"
    with db(db_path) as session:
        row = session.get(Category, category["id"])
    assert row is not None
    assert row.name == "Bebidas"
    blank = manager.post("/api/categories", json={"name": "   "}, headers=ORIGIN)
    envelope(blank, "VALIDATION_ERROR")


def test_duplicate_category_names_are_refused(manager: TestClient, db_path: Path) -> None:
    bebidas = create_category(manager, "Bebidas")
    duplicate = manager.post("/api/categories", json={"name": "Bebidas"}, headers=ORIGIN)
    assert "already exists" in envelope(duplicate, "VALIDATION_ERROR")["error"]["message"]
    postres = create_category(manager, "Postres")
    collision = manager.patch(f"/api/categories/{bebidas['id']}", json={"name": "Postres"}, headers=ORIGIN)
    assert "already named" in envelope(collision, "VALIDATION_ERROR")["error"]["message"]
    # Renaming to its own name is not a collision.
    same = manager.patch(f"/api/categories/{postres['id']}", json={"name": "Postres"}, headers=ORIGIN)
    assert same.status_code == 200, same.text
    # A refused create leaves no row behind.
    with db(db_path) as session:
        assert sorted(session.scalars(select(Category.name)).all()) == ["Bebidas", "Postres"]


def test_a_manager_renames_and_reorders_a_category(manager: TestClient, db_path: Path) -> None:
    category = create_category(manager, "Bebidas")
    renamed = manager.patch(f"/api/categories/{category['id']}", json={"name": "Bebidas frías"}, headers=ORIGIN)
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Bebidas frías"
    reordered = manager.patch(f"/api/categories/{category['id']}", json={"sort_order": 5}, headers=ORIGIN)
    assert reordered.status_code == 200, reordered.text
    assert reordered.json()["sort_order"] == 5
    # R1: "the new display order is recorded" — in the database, not just the answer.
    with db(db_path) as session:
        row = session.get(Category, category["id"])
    assert row is not None
    assert row.name == "Bebidas frías"
    assert row.sort_order == 5


def test_a_patch_carries_name_and_sort_order_together(manager: TestClient) -> None:
    category = create_category(manager, "Bebidas")
    both = manager.patch(
        f"/api/categories/{category['id']}", json={"name": "Postres", "sort_order": 2}, headers=ORIGIN
    )
    assert both.status_code == 200, both.text
    assert both.json() == {"id": category["id"], "name": "Postres", "sort_order": 2, "hidden": False}


def test_an_empty_patch_is_refused(manager: TestClient) -> None:
    category = create_category(manager, "Bebidas")
    empty = manager.patch(f"/api/categories/{category['id']}", json={}, headers=ORIGIN)
    assert "needs" in envelope(empty, "VALIDATION_ERROR")["error"]["message"]


def test_a_manager_retires_an_empty_category(manager: TestClient, db_path: Path) -> None:
    # R4's success scenario: a category no dish belongs to is retired. The row
    # stays (soft-hide, D3) — `hidden` is true, the category is not deleted.
    category = create_category(manager, "Temporal")
    retired = manager.post(f"/api/categories/{category['id']}/hide", headers=ORIGIN)
    assert retired.status_code == 200, retired.text
    assert retired.json()["hidden"] is True
    # Idempotent — hiding twice is still hidden (the modifier catalog's own rule).
    again = manager.post(f"/api/categories/{category['id']}/hide", headers=ORIGIN)
    assert again.status_code == 200 and again.json()["hidden"] is True
    with db(db_path) as session:
        row = session.get(Category, category["id"])
    assert row is not None and row.hidden is True


def test_retiring_a_referenced_category_is_refused(manager: TestClient, db_path: Path) -> None:
    # The D3 guard the risk register pins: unlike the modifier catalog's
    # soft-hide, a category whose dishes still reference it cannot be retired —
    # the refusal leaves the category visible and the dish's reference intact.
    category = create_category(manager, "Bebidas")
    dish_in_category(db_path, category["id"])
    refused = manager.post(f"/api/categories/{category['id']}/hide", headers=ORIGIN)
    assert "reference" in envelope(refused, "VALIDATION_ERROR")["error"]["message"]
    with db(db_path) as session:
        row = session.get(Category, category["id"])
        recipe = session.scalar(select(Recipe).where(Recipe.name == DISH))
    assert row is not None and row.hidden is False
    assert recipe is not None and recipe.category_id == category["id"]


def test_a_retired_category_is_not_assignable(manager: TestClient, db_path: Path) -> None:
    # R5 + D3: assignment refuses a retired category. The guard is a service
    # function because D7 gives categories no attach endpoint — the recipe save
    # path (3.2) is the only assignment, and it calls this.
    visible = create_category(manager, "Bebidas")
    retired = create_category(manager, "Postres")
    hidden = manager.post(f"/api/categories/{retired['id']}/hide", headers=ORIGIN)
    assert hidden.status_code == 200, hidden.text
    with db(db_path) as session:
        assert assignable_category(session, visible["id"]).id == visible["id"]
        with pytest.raises(DomainError) as refused:
            assignable_category(session, retired["id"])
        assert refused.value.code == VALIDATION_ERROR
        with pytest.raises(DomainError) as missing:
            assignable_category(session, 999)
        assert missing.value.code == NOT_FOUND


def test_a_non_manager_is_refused_everywhere(clerk: TestClient, db_path: Path) -> None:
    create = clerk.post("/api/categories", json={"name": "Bebidas"}, headers=ORIGIN)
    assert "requires a manager" in envelope(create, "VALIDATION_ERROR")["error"]["message"]
    rename = clerk.patch("/api/categories/1", json={"name": "Postres"}, headers=ORIGIN)
    envelope(rename, "VALIDATION_ERROR")
    hide = clerk.post("/api/categories/1/hide", headers=ORIGIN)
    envelope(hide, "VALIDATION_ERROR")
    # A refused request leaves no state behind: nothing was created.
    with db(db_path) as session:
        assert session.scalars(select(Category.id)).all() == []


def test_unknown_entries_are_404(manager: TestClient) -> None:
    missing_patch = manager.patch("/api/categories/999", json={"name": "Postres"}, headers=ORIGIN)
    envelope(missing_patch, "NOT_FOUND")
    missing_hide = manager.post("/api/categories/999/hide", headers=ORIGIN)
    envelope(missing_hide, "NOT_FOUND")


def test_unknown_fields_are_refused_by_name(manager: TestClient) -> None:
    create = manager.post("/api/categories", json={"name": "Bebidas", "colour": "red"}, headers=ORIGIN)
    assert "colour" in envelope(create, "VALIDATION_ERROR")["error"]["message"]
    category = create_category(manager, "Syrups")
    patch = manager.patch(
        f"/api/categories/{category['id']}", json={"name": "Postres", "colour": "red"}, headers=ORIGIN
    )
    assert "colour" in envelope(patch, "VALIDATION_ERROR")["error"]["message"]