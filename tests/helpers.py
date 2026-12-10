"""The shared test-setup pieces the per-file fixture copies duplicated.

One source of truth for the standard setup (consolidate-test-fixtures D1):
the HTTP-tier constants every file re-derived, the `login` POST helper the
test bodies call, the `add_manager` manager-row writer, and the client and
seeding factories the shared fixtures are built from (D2).
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.cli import seed_demo
from app.db import build_engine, session_factory
from app.main import create_app
from app.models import create_schema
from app.models.user import User, UserRole, hash_password

BASE_URL = "http://testserver"  # TestClient's own host: the Origin the guard accepts
ORIGIN = {"Origin": BASE_URL}
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"
TEST_SECRET_KEY = "test-secret-key"  # the one shared test secret (design D2)


def login(client: TestClient, login_name: str, password: str) -> None:
    """Sign in over the client, asserting the 200 with its failure message.

    The login overwrites the client's cookie in place, so a second identity
    replaces the first session on the same client.
    """
    response = client.post(
        "/auth/login", json={"login_name": login_name, "password": password}, headers=ORIGIN
    )
    assert response.status_code == 200, f"login as {login_name!r} failed: {response.status_code} {response.text}"


def add_manager(db_path: Path, login_name: str, password: str) -> None:
    """Write a MANAGER `User` row straight to the database.

    No API path creates accounts, so the manager gates are testable only by
    writing the row directly. The schema is created idempotently, so this runs
    whether or not the demo seed has happened yet.
    """
    engine = build_engine(db_path)
    create_schema(engine)
    try:
        with session_factory(engine)() as session:
            session.add(
                User(
                    login_name=login_name,
                    display_name="Manager",
                    password_hash=hash_password(password),
                    role=UserRole.MANAGER,
                )
            )
            session.commit()
    finally:
        engine.dispose()


def make_client(db_path: Path, monkeypatch: pytest.MonkeyPatch, **env_overrides: str) -> TestClient:
    """An app over the throwaway database, carrying the four standard `CREPOS_*`
    env vars; keyword overrides replace any of them (D2).

    The returned client must be used as a context manager so the app's
    lifespan runs (the engine is disposed on exit).
    """
    env = {
        "CREPOS_DB": str(db_path),
        "CREPOS_BASE_URL": BASE_URL,
        "CREPOS_CURRENCY": "EUR",
        "CREPOS_SECRET_KEY": TEST_SECRET_KEY,
    }
    env.update(env_overrides)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    return TestClient(create_app())


def seed_and_login(db_path: Path, client: TestClient) -> TestClient:
    """Seed the quickstart demo and sign the demo chef in over the client —
    the standard logged-in session body (D3). The seeded account carries the
    model's default role, a clerk.
    """
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    login(client, DEMO_LOGIN, DEMO_PASSWORD)
    return client