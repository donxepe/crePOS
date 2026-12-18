"""RED tests for the staff-accounts change (task 1.1): the role `crepos init`
and `crepos seed-demo` actually store.

Pins the "Init produces an operable manager account" requirement at the
storage boundary: the role is read back from the database, never from the
command's output (constitution Principle II — externally observable state),
because today init prints "admin account" while storing the column default
`clerk`.

These tests are RED against the current code: `_get_or_create_user` creates
accounts without a role, so the stored role is the `clerk` default and the
manager-role assertions fail (task 1.2 passes the role explicitly through the
account-creation path). The seed-demo test passes now and must stay passing:
the demo account keeps its clerk role when init's account becomes a manager
(design decision 5).
"""

from pathlib import Path

from sqlalchemy import select

from app.cli import DEFAULT_ADMIN_LOGIN, DEMO_LOGIN, main
from app.db import build_engine, session_factory
from app.models.user import User, UserRole, verify_password


def _stored_account(db_path: Path, login_name: str) -> tuple[UserRole, str]:
    """The (role, password hash) stored for `login_name` — the recorded state
    every assertion below reads, never the command's output."""
    engine = build_engine(db_path)
    try:
        with session_factory(engine)() as session:
            user = session.scalar(select(User).where(User.login_name == login_name))
            assert user is not None, f"no account {login_name!r} stored in {db_path}"
            return user.role, user.password_hash
    finally:
        engine.dispose()


def test_init_creates_its_account_with_the_manager_role(db_path: Path) -> None:
    """Spec: `crepos init` SHALL create its account with the `manager` role.
    The stored role is the assertion — not the printed words."""
    assert main(["init", "--db", str(db_path), "--password", "kitchen-init-password"]) == 0
    role, _ = _stored_account(db_path, DEFAULT_ADMIN_LOGIN)
    assert role is UserRole.MANAGER, f"init stored the role {role!r}; the init account must be a manager"


def test_rerunning_init_changes_neither_role_nor_password(db_path: Path) -> None:
    """Spec: re-running init over an existing database SHALL NOT change any
    existing account's role or password."""
    assert main(["init", "--db", str(db_path), "--password", "first-password"]) == 0
    role_before, hash_before = _stored_account(db_path, DEFAULT_ADMIN_LOGIN)
    assert role_before is UserRole.MANAGER

    # A second run with different credentials must leave both untouched.
    assert main(["init", "--db", str(db_path), "--password", "second-password"]) == 0
    role_after, hash_after = _stored_account(db_path, DEFAULT_ADMIN_LOGIN)
    assert role_after is role_before
    assert hash_after == hash_before
    assert verify_password("first-password", hash_after), "re-running init replaced the stored password"
    assert not verify_password("second-password", hash_after), "re-running init accepted the new password"


def test_seed_demo_account_stays_clerk(db_path: Path) -> None:
    """The demo account is not the init account: `seed-demo` keeps its clerk
    role when init's account becomes a manager (design decision 5)."""
    assert main(["seed-demo", "--db", str(db_path)]) == 0
    role, _ = _stored_account(db_path, DEMO_LOGIN)
    assert role is UserRole.CLERK, f"seed-demo stored the role {role!r}; the demo account must stay a clerk"