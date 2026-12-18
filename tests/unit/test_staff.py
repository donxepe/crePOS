"""RED tests for the staff-accounts change (task 2.1): the shared staff service.

Pins the staff-accounts delta's service-level rules at the storage boundary —
the account rows, roles, and password hashes read back from the database,
never from a surface's output (constitution Principle II):

* "Staff accounts are manageable from the host without the server" — listing
  shows every account's login name, display name, and role; adding requires
  login name, display name, password, and role; a duplicate login name is
  refused naming the existing account, with nothing created;
* "Every account holds exactly one valid role" — a role input is accepted only
  as the spec's values `clerk` and `manager`, never the internal enum member
  names (design D4); anything else is refused naming the accepted values and
  the stored role is unchanged;
* "No supported path leaves the kitchen without a manager" — a role change
  whose result would leave zero `manager` accounts is refused naming the
  situation, while adding an account with the `manager` role is never blocked,
  so a clerk-only kitchen recovers (design D2);
* "Passwords exist only as salted hashes" — a reset password is stored only as
  the project's PBKDF2 hash; the new password authenticates and the old one
  is rejected.

These tests are RED against the current code: the shared service
(`app/services/staff.py`, design D1) does not exist yet, so every test fails
at import. Task 2.2 implements the module reusing the existing password
helpers; these then go green.
"""

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.errors import NOT_FOUND, VALIDATION_ERROR, DomainError
from app.models.user import User, UserRole, verify_password
from app.services.staff import add_staff, list_staff, reset_password, set_role


def _stored(session: Session, login_name: str) -> User:
    """The stored account row — the recorded state every assertion reads."""
    user = session.scalar(select(User).where(User.login_name == login_name))
    assert user is not None, f"no account {login_name!r} stored"
    return user


def _row(listed: list[dict[str, object]], login_name: str) -> dict[str, object]:
    """The listed row for `login_name`."""
    for row in listed:
        if row["login_name"] == login_name:
            return row
    raise AssertionError(f"no listed row for {login_name!r} in {listed}")


def _count(session: Session, login_name: str) -> int:
    return session.scalar(
        select(func.count()).select_from(User).where(User.login_name == login_name)
    )


def test_list_staff_shows_login_display_and_role(session: Session) -> None:
    """Spec: every account is shown with its login name, display name, and
    role — the role as the spec's value (`clerk`/`manager`), and the id the
    mutation surfaces target (design D4)."""
    assert list_staff(session) == [], "a fresh kitchen lists no accounts"
    add_staff(session, login_name="alice", display_name="Alice", password="alice-password", role="manager")
    add_staff(session, login_name="bob", display_name="Bob the Baker", password="bob-password", role="clerk")

    listed = list_staff(session)
    alice, bob = _row(listed, "alice"), _row(listed, "bob")
    assert (alice["login_name"], alice["display_name"], alice["role"]) == ("alice", "Alice", "manager")
    assert (bob["login_name"], bob["display_name"], bob["role"]) == ("bob", "Bob the Baker", "clerk")
    assert alice["id"] == _stored(session, "alice").id
    assert bob["id"] == _stored(session, "bob").id


def test_add_staff_stores_the_role_and_password_and_returns_the_row(session: Session) -> None:
    """The add path stores the chosen role and the PBKDF2 hash of the chosen
    password, and hands the new account's row back to the caller."""
    row = add_staff(session, login_name="carol", display_name="Carol", password="carol-password", role="clerk")

    user = _stored(session, "carol")
    assert user.role is UserRole.CLERK
    assert verify_password("carol-password", user.password_hash)
    assert row["id"] == user.id
    assert (row["login_name"], row["display_name"], row["role"]) == ("carol", "Carol", "clerk")


def test_add_staff_refuses_a_duplicate_login_name_naming_it(session: Session) -> None:
    """Spec: a duplicate login name is refused naming the existing account and
    nothing is created — the attribution key stays one row per name (FR-003)."""
    add_staff(session, login_name="chef", display_name="First Chef", password="first-password", role="clerk")

    with pytest.raises(DomainError) as exc:
        add_staff(session, login_name="chef", display_name="Second Chef", password="second-password", role="manager")
    assert exc.value.code == VALIDATION_ERROR
    assert "chef" in str(exc.value), "the refusal must name the existing account"
    assert _count(session, "chef") == 1, "the duplicate add created a second account"
    assert _stored(session, "chef").display_name == "First Chef", "the duplicate add overwrote the existing account"


@pytest.mark.parametrize("role", ["owner", "CLERK", "ADMIN", "root"])
def test_set_role_refuses_anything_but_the_accepted_values_naming_them(
    session: Session, manager: User, role: str
) -> None:
    """Spec: an attempt to set a role outside `clerk` and `manager` is refused
    naming the accepted values, and the stored role is unchanged. The internal
    enum member names are never accepted as inputs (design D4), so `CLERK` is
    refused too."""
    with pytest.raises(DomainError) as exc:
        set_role(session, manager.id, role)
    assert exc.value.code == VALIDATION_ERROR
    message = str(exc.value)
    assert "clerk" in message and "manager" in message, "the refusal must name the accepted values"
    assert manager.role is UserRole.MANAGER, "the refusal left the stored role changed"


@pytest.mark.parametrize("role", ["owner", "CLERK", "ADMIN"])
def test_add_staff_refuses_an_invalid_role_naming_the_accepted_values(
    session: Session, role: str
) -> None:
    """The same role rule guards the add path: no account is ever created
    holding a role outside `clerk` and `manager` (spec: every account holds
    exactly one valid role)."""
    with pytest.raises(DomainError) as exc:
        add_staff(session, login_name="dave", display_name="Dave", password="dave-password", role=role)
    assert exc.value.code == VALIDATION_ERROR
    message = str(exc.value)
    assert "clerk" in message and "manager" in message, "the refusal must name the accepted values"
    assert _count(session, "dave") == 0, "the refused add created an account"


def test_set_role_accepts_clerk_and_manager(session: Session, manager: User) -> None:
    """Spec: a valid role change takes effect — both directions — and the
    updated account's row comes back to the caller."""
    add_staff(session, login_name="erin", display_name="Erin", password="erin-password", role="clerk")
    erin = _stored(session, "erin")

    row = set_role(session, erin.id, "manager")
    assert _stored(session, "erin").role is UserRole.MANAGER
    assert row["role"] == "manager"

    # With a second manager in place, demoting one is allowed.
    row = set_role(session, manager.id, "clerk")
    assert _stored(session, "manager").role is UserRole.CLERK
    assert row["role"] == "clerk"


def test_set_role_refuses_a_change_that_would_leave_zero_managers(session: Session, manager: User) -> None:
    """Spec: a role change that would leave the kitchen with no `manager`
    account is refused naming the situation (design D2); the stored role is
    unchanged."""
    with pytest.raises(DomainError) as exc:
        set_role(session, manager.id, "clerk")
    assert exc.value.code == VALIDATION_ERROR
    assert "manager" in str(exc.value), "the refusal must name the situation"
    assert manager.role is UserRole.MANAGER, "the refusal left the stored role changed"


def test_add_staff_with_the_manager_role_recovers_a_clerk_only_kitchen(
    session: Session, clerk: User
) -> None:
    """Spec: adding an account with the `manager` role remains available even
    with zero managers, so a pre-change clerk-only kitchen recovers (design
    D2) — the last-manager guard never blocks an add."""
    assert clerk.role is UserRole.CLERK, "the fixture kitchen has zero managers"

    row = add_staff(session, login_name="frank", display_name="Frank", password="frank-password", role="manager")
    assert row["role"] == "manager"
    assert _stored(session, "frank").role is UserRole.MANAGER


def test_reset_password_stores_only_the_pbkdf2_hash_and_replaces_the_old_one(
    session: Session
) -> None:
    """Spec: a reset password is stored only as the project's PBKDF2 hash; the
    new password authenticates immediately and the old one is rejected."""
    add_staff(session, login_name="grace", display_name="Grace", password="old-password", role="clerk")
    grace = _stored(session, "grace")
    old_hash = grace.password_hash

    reset_password(session, grace.id, "new-password")

    user = _stored(session, "grace")
    assert user.password_hash.startswith("pbkdf2_sha256$"), "the stored value must be the project's PBKDF2 hash"
    assert user.password_hash != old_hash, "the reset left the old hash in place"
    assert "new-password" not in user.password_hash, "the stored value is not a hash"
    assert verify_password("new-password", user.password_hash), "the new password does not authenticate"
    assert not verify_password("old-password", user.password_hash), "the old password still authenticates"


def test_mutations_refuse_an_unknown_account(session: Session) -> None:
    """The house refusal shape (stock, categories, recipes): an operation on an
    account that does not exist is refused as NOT_FOUND, changing nothing."""
    with pytest.raises(DomainError) as exc:
        set_role(session, 9999, "manager")
    assert exc.value.code == NOT_FOUND
    with pytest.raises(DomainError) as exc:
        reset_password(session, 9999, "whatever-password")
    assert exc.value.code == NOT_FOUND
