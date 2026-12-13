"""Catalog group creation on a kitchen that predates the topping-catalog rewire
(catalog-group-creation-fix 1.2).

The defect is not in the endpoint but in the database an upgraded kitchen carries:
`modifier_group.recipe_version_id` is still `NOT NULL` there, so the global group the
catalog screen's form posts is refused and "Create group" answers 500 while the screen
lists "0 group(s) on file". The unit file (`tests/unit/test_modifier_group_migration.py`)
proves the startup migration heals that schema; this file proves a healed kitchen works
through the surface its manager actually uses (constitution Principle III).

The fixture builds that database the honest way round: the full schema and the demo seed
are created first, then `modifier_group` is put back into the shape an upgraded kitchen
carries — `recipe_version_id NOT NULL`, `hidden` present because the ADD COLUMN step
already ran, `recipe_modifier_group` referencing it — and only then is the app started.
So `create_schema` at startup is what has to heal it, exactly as it does on the kitchen
host when the fix is deployed. The helper asserts the legacy shape really is in place
beforehand, so this test cannot pass by accident on a fresh database.

What is proven, on that database:

* `POST /api/modifier-groups {"name": "Toppings"}` — the endpoint the catalog screen's
  own group-new form posts to — answers 201 with the group row, where the legacy
  `NOT NULL` currently produces a 500;
* the group is listed on `/catalog`, which reads only global groups
  (`recipe_version_id IS NULL`), so appearing there is the proof that the row created
  is a global catalog group and not a version snapshot.
"""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from helpers import DEMO_LOGIN, DEMO_PASSWORD, add_manager, login, make_client
from sqlalchemy import text

from app.cli import seed_demo
from app.db import build_engine

BASE_URL = "http://testserver"  # TestClient's own host: the Origin the guard accepts
ORIGIN = {"Origin": BASE_URL}
MANAGER_LOGIN = "manager"
MANAGER_PASSWORD = "manager-demo-password"
NEW_GROUP = "Toppings"

# The rendered shape the catalog screen's listing is read from: one article per group,
# addressed by its id (the repo's UI-test convention — values, not free text).
GROUP_RE = re.compile(
    r'<article class="catalog-group([^"]*)" data-group-id="(\d+)">(.*?)</article>', re.DOTALL
)

# The pre-rewire `modifier_group` (5a3743d) as an upgraded kitchen's `sqlite_master`
# holds it: the anchor still `NOT NULL`, and `hidden` appended mid-list by the ADD
# COLUMN migration that ran while the detach never did.
LEGACY_MODIFIER_GROUP = """CREATE TABLE modifier_group_legacy (
    id INTEGER NOT NULL,
    recipe_version_id INTEGER NOT NULL,
    name VARCHAR NOT NULL, hidden BOOLEAN NOT NULL DEFAULT 0,
    PRIMARY KEY (id),
    UNIQUE (recipe_version_id, name),
    FOREIGN KEY(recipe_version_id) REFERENCES recipe_version (id)
)"""


def _make_the_kitchen_legacy(db_path: Path) -> None:
    """Put `modifier_group` back into the shape an upgraded kitchen carries.

    The rows are copied with their ids so the rest of the kitchen keeps reading
    exactly as it did — only the table's shape regresses. `PRAGMA foreign_keys` is
    switched off around the rebuild because the pragma is a no-op inside a
    transaction and `DROP TABLE` with it on runs an implicit `DELETE FROM` that
    would fire `recipe_modifier_group`'s reference to the table: the same dance the
    migration itself has to do (design D4).
    """
    engine = build_engine(db_path)
    try:
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
            connection.execute(text("DROP TABLE IF EXISTS modifier_group_legacy"))
            connection.execute(text(LEGACY_MODIFIER_GROUP))
            connection.execute(
                text(
                    "INSERT INTO modifier_group_legacy (id, recipe_version_id, name, hidden) "
                    "SELECT id, recipe_version_id, name, hidden FROM modifier_group"
                )
            )
            connection.execute(text("DROP TABLE modifier_group"))
            connection.execute(text("ALTER TABLE modifier_group_legacy RENAME TO modifier_group"))
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            # The fixture's own precondition: a database that never went legacy would
            # make this test pass without the migration having done anything.
            stored = {row[1]: row[3] for row in connection.execute(text("PRAGMA table_info(modifier_group)"))}
            assert stored.get("recipe_version_id"), (
                "the fixture failed to put the legacy NOT NULL back on "
                "modifier_group.recipe_version_id, so this test proves nothing"
            )
    finally:
        engine.dispose()


@pytest.fixture()
def upgraded_manager(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """A logged-in manager over a kitchen whose `modifier_group` is still legacy, with
    the app already started on it — so the startup migration has run before the first
    request, as it does on the kitchen host at deploy time.

    The manager-auth pattern is the shared one (seed the demo, write the manager row
    straight to the database — no API path creates accounts — then sign in).
    """
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    add_manager(db_path, MANAGER_LOGIN, MANAGER_PASSWORD)
    _make_the_kitchen_legacy(db_path)
    with make_client(db_path, monkeypatch) as client:
        login(client, MANAGER_LOGIN, MANAGER_PASSWORD)
        yield client


def test_the_catalog_screen_creates_a_group_on_an_upgraded_kitchen(upgraded_manager: TestClient) -> None:
    """The screen's "Create group" works on a kitchen that predates the rewire.

    Against the pre-fix code this is the defect: the endpoint raises
    `IntegrityError: NOT NULL constraint failed: modifier_group.recipe_version_id`
    and the request answers 500 with the internal-error envelope.
    """
    created = upgraded_manager.post("/api/modifier-groups", json={"name": NEW_GROUP}, headers=ORIGIN)
    assert created.status_code == 201, (
        f"creating a catalog group on an upgraded kitchen failed: "
        f"{created.status_code} {created.text}"
    )
    group = created.json()
    assert set(group) == {"id", "name", "hidden", "options"}
    assert group["name"] == NEW_GROUP
    assert group["hidden"] is False
    assert group["options"] == []

    # And it is a catalog group: the screen lists it, reading only global groups.
    page = upgraded_manager.get("/catalog").text
    articles = {group_id: body for _classes, group_id, body in GROUP_RE.findall(page)}
    assert str(group["id"]) in articles, f"the new group is not in the catalog listing: {page}"
    assert NEW_GROUP in articles[str(group["id"])]