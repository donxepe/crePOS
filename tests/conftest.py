"""The shared HTTP fixtures both HTTP tiers inherit (consolidate-test-fixtures D1).

One source of truth for the standard setup the ~33 integration/contract files
duplicated: the `db_path` → `client` → `session` triad, plus `seeded_client`
and the `manager`/`clerk` role fixtures, all built from `tests/helpers.py`
(D2's one secret, D3's exact `session` behavior and role shapes). Per-file
fixtures with the same names override these; files whose fixtures diverge
behaviorally (D4) keep their local ones.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from helpers import (
    DEMO_LOGIN,
    DEMO_PASSWORD,
    add_manager,
    login,
    make_client,
    seed_and_login,
)

from app.cli import seed_demo

# The standard manager credentials (D3): the identity the common role fixtures
# log in with. Files whose tests depend on their own manager identity keep it.
MANAGER_LOGIN = "manager"
MANAGER_PASSWORD = "manager-demo-password"


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    """A throwaway database for this test (constitution Principle III)."""
    return tmp_path / "kitchen.db"


@pytest.fixture()
def client(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """An app over the throwaway database, configured for `BASE_URL` with the
    one shared test secret (D2); `make_client` takes overrides for the rare
    test that needs a different one."""
    with make_client(db_path, monkeypatch) as test_client:
        yield test_client


@pytest.fixture()
def session(client: TestClient, db_path: Path) -> TestClient:
    """A logged-in client over the quickstart demo (D3): the seeded chef, whose
    default role is a clerk. The login's 200 assert and failure message stay."""
    return seed_and_login(db_path, client)


@pytest.fixture()
def seeded_client(client: TestClient, db_path: Path) -> TestClient:
    """The same client over the quickstart fixture, so a staff account exists —
    seeded but not logged in."""
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    return client


@pytest.fixture()
def clerk(client: TestClient, db_path: Path) -> TestClient:
    """A logged-in clerk on the fixture's own client: the seeded demo account's
    default role (D3)."""
    return seed_and_login(db_path, client)


@pytest.fixture()
def manager(client: TestClient, db_path: Path) -> TestClient:
    """A logged-in manager on the fixture's own client, over the quickstart demo
    (D3). Never mixed with a clerk login on the same client — a login overwrites
    that client's cookie."""
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    add_manager(db_path, MANAGER_LOGIN, MANAGER_PASSWORD)
    login(client, MANAGER_LOGIN, MANAGER_PASSWORD)
    return client