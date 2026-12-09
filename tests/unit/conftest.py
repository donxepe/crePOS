"""The unit-tier fixtures the nearest-conftest scoping serves every unit test
(consolidate-test-fixtures D1).

The unit `session` is a SQLAlchemy `Session` over a fresh schema, not the HTTP
tier's logged-in `TestClient` — same name, different type, different tier.
Registering these here overrides the root conftest's same-named fixtures for
`tests/unit/` by directory scoping, so no test signature changes and the HTTP
tiers keep theirs; per-file fixtures still override both. The `session` body
is the one the ~15 unit files duplicated: `build_engine` + `create_schema` +
`session_factory`.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.db import build_engine, session_factory
from app.models import create_schema
from app.models.user import User, UserRole, hash_password


@pytest.fixture()
def engine(tmp_path: Path) -> Engine:
    """A throwaway engine for this test's database (constitution Principle III)."""
    return build_engine(tmp_path / "kitchen.db")


@pytest.fixture()
def session(engine: Engine) -> Iterator[Session]:
    """A session over a throwaway kitchen database with the full schema."""
    create_schema(engine)
    with session_factory(engine)() as session:
        yield session


@pytest.fixture()
def clerk(session: Session) -> User:
    """A clerk staff row — the model's default role — for tests that attribute
    intakes or movements to staff (FR-003)."""
    user = User(login_name="clerk", display_name="Clerk", password_hash=hash_password("kitchen-demo-password"))
    session.add(user)
    session.commit()
    return user


@pytest.fixture()
def manager(session: Session) -> User:
    """A staff account with the manager role (D3): the gate for the manager-only
    operations (cancelling an order at or after `fired`, comping)."""
    user = User(
        login_name="manager",
        display_name="Manager",
        password_hash=hash_password("kitchen-demo-password"),
        role=UserRole.MANAGER,
    )
    session.add(user)
    session.commit()
    return user