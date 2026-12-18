"""Contract tests for the staff HTTP surface (staff-accounts task 5.1).

Pins `GET /api/staff`, `POST /api/staff`, `PUT /api/staff/{id}/role`, and
`PUT /api/staff/{id}/password` against the delta spec ("Staff endpoints are
authenticated and manager-gated", "Every account holds exactly one valid
role", "No supported path leaves the kitchen without a manager", "Passwords
exist only as salted hashes") and design D2/D4:

- a signed-in manager's operations succeed and the recorded state reflects
  them — the list matches the stored accounts, an added account authenticates
  with its chosen password, a role change is stored, a password reset stores
  only the PBKDF2 hash and the old password stops authenticating;
- anonymous callers are refused with the standard 401 `UNAUTHORIZED` envelope
  on every endpoint, and nothing is created;
- clerk callers are refused with the `VALIDATION_ERROR` envelope naming the
  manager gate (the shared `manager_refusal`, the same refusal the catalog and
  categories surfaces use), with no state change;
- a role outside `clerk`/`manager` — the internal enum member names included
  (D4) — is refused naming the accepted values, leaving the stored role
  unchanged;
- the last-manager rule holds through the API: demoting the only manager is
  refused naming the situation, while adding a second manager is never
  blocked and makes the demotion succeed (spec recovery scenario).

These tests are RED against the current code: no staff router exists and
`create_app` does not mount `/api/staff`, so every endpoint answers 404
(`NOT_FOUND`) — task 5.2 implements and mounts the router over the shared
service.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from fastapi.testclient import TestClient
from helpers import DEMO_PASSWORD, ORIGIN, login
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import build_engine, session_factory
from app.models.user import User, UserRole, verify_password

ADDED_PASSWORD = "staff-contract-password"
RESET_PASSWORD = "reset-staff-password"
NEW_ACCOUNT = "server"
ROW_KEYS = {"id", "login_name", "display_name", "role"}


def _error_envelope(response, code: str) -> dict:
    """Every refused request is `{"error": {"code", "message", "details"}}` at its status."""
    status = {"VALIDATION_ERROR": 400, "UNAUTHORIZED": 401}[code]
    assert response.status_code == status, f"expected {status} for {code}, got {response.status_code}: {response.text}"
    body = response.json()
    assert set(body) == {"error"}, f"refusal is not the envelope: {body}"
    error = body["error"]
    assert set(error) == {"code", "message", "details"}, f"error envelope keys: {error!r}"
    assert error["code"] == code, f"expected {code}: {error!r}"
    assert isinstance(error["message"], str) and error["message"]
    assert isinstance(error["details"], list)
    return error


@contextmanager
def db(db_path: Path) -> Iterator[Session]:
    """A session over the test database; the engine is disposed afterwards."""
    engine = build_engine(db_path)
    try:
        with session_factory(engine)() as session:
            yield session
    finally:
        engine.dispose()


def _stored(db_path: Path, user_id: int) -> User:
    """The stored account row — the recorded state every assertion reads."""
    with db(db_path) as session:
        user = session.get(User, user_id)
        assert user is not None, f"no account {user_id} stored in {db_path}"
        session.expunge(user)
        return user


def _count_by_login(db_path: Path, login_name: str) -> int:
    with db(db_path) as session:
        return session.scalar(
            select(func.count()).select_from(User).where(User.login_name == login_name)
        )


def _my_id(client: TestClient) -> int:
    """The logged-in account's id, from the session itself — no fixture
    credentials hardcoded into the test body."""
    response = client.get("/auth/me")
    assert response.status_code == 200, response.text
    return response.json()["user"]["id"]


def _add_account(client: TestClient, login_name: str, role: str, password: str = ADDED_PASSWORD):
    """`POST /api/staff` as the signed-in caller; returns the response."""
    return client.post(
        "/api/staff",
        json={"login_name": login_name, "display_name": login_name.title(), "password": password, "role": role},
        headers=ORIGIN,
    )


# --- GET /api/staff: the manager's list reflects the recorded state --------------------------------


def test_a_manager_lists_the_accounts_with_login_display_and_role(manager: TestClient, db_path: Path) -> None:
    """Spec: a signed-in manager lists accounts and the recorded state
    reflects it — every stored account is shown with its login name, display
    name, and role, and nothing else (never the password hash)."""
    response = manager.get("/api/staff")
    assert response.status_code == 200, response.text
    listed = response.json()
    assert isinstance(listed, list), f"the staff list is a list of rows: {listed!r}"
    with db(db_path) as session:
        stored = {user.id: user for user in session.scalars(select(User)).all()}
    assert {row["id"] for row in listed} == set(stored), "every stored account is listed, once"
    for row in listed:
        assert set(row) == ROW_KEYS, f"the row keys must be exactly {sorted(ROW_KEYS)}: {sorted(row)}"
        user = stored[row["id"]]
        assert row["login_name"] == user.login_name
        assert row["display_name"] == user.display_name
        assert row["role"] == user.role.value, "the role is shown as the spec's value"
    assert {row["role"] for row in listed} <= {"clerk", "manager"}, (
        "roles are shown as the spec's values, never the internal member names"
    )
    logged_in = manager.get("/auth/me").json()["user"]["id"]
    assert next(row["role"] for row in listed if row["id"] == logged_in) == "manager", (
        "the signed-in manager is recorded as a manager"
    )


# --- POST /api/staff: the added account authenticates with its password -----------------------------


def test_a_manager_adds_an_account_that_authenticates_with_its_chosen_password(
    manager: TestClient, db_path: Path
) -> None:
    """Spec: a manager adds an account — the recorded state reflects it —
    and the password exists only as the PBKDF2 hash: the new account
    authenticates at once, the response never echoes the plaintext."""
    response = _add_account(manager, NEW_ACCOUNT, "clerk")
    assert response.status_code == 201, response.text
    assert ADDED_PASSWORD not in response.text, "the response must never echo the password"
    row = response.json()
    assert set(row) == ROW_KEYS, f"the created row's keys must be exactly {sorted(ROW_KEYS)}: {sorted(row)}"
    assert row["login_name"] == NEW_ACCOUNT
    assert row["role"] == "clerk"
    user = _stored(db_path, row["id"])
    assert user.login_name == NEW_ACCOUNT
    assert user.role is UserRole.CLERK
    assert user.password_hash.startswith("pbkdf2_sha256$"), "the password is stored as the project's hash"
    assert verify_password(ADDED_PASSWORD, user.password_hash), (
        "the added account must authenticate with its chosen password"
    )
    # The recorded state is a working credential: sign in as the new account.
    login(manager, NEW_ACCOUNT, ADDED_PASSWORD)


# --- PUT /api/staff/{id}/role: the change takes effect ------------------------------------------------


def test_a_manager_changes_a_role_and_the_recorded_state_shows_it(
    manager: TestClient, db_path: Path
) -> None:
    """Spec: a valid role change takes effect — the stored role changes.
    Promoting and demoting the added clerk both succeed: the kitchen keeps a
    manager (the signed-in one) either way, so the last-manager guard never
    fires."""
    created = _add_account(manager, NEW_ACCOUNT, "clerk")
    assert created.status_code == 201, created.text
    account_id = created.json()["id"]

    promoted = manager.put(f"/api/staff/{account_id}/role", json={"role": "manager"}, headers=ORIGIN)
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["role"] == "manager"
    assert _stored(db_path, account_id).role is UserRole.MANAGER, "the stored role changed"

    demoted = manager.put(f"/api/staff/{account_id}/role", json={"role": "clerk"}, headers=ORIGIN)
    assert demoted.status_code == 200, demoted.text
    assert demoted.json()["role"] == "clerk"
    assert _stored(db_path, account_id).role is UserRole.CLERK, "the stored role changed back"


def test_an_invalid_role_is_refused_naming_the_accepted_values(
    manager: TestClient, db_path: Path
) -> None:
    """Spec: a role outside `clerk`/`manager` is refused naming the accepted
    values, and the stored role is unchanged. The internal enum member names
    (`MANAGER`) are not accepted inputs either (design D4)."""
    created = _add_account(manager, NEW_ACCOUNT, "clerk")
    assert created.status_code == 201, created.text
    account_id = created.json()["id"]
    for invalid in ("supervisor", "MANAGER"):
        refused = manager.put(f"/api/staff/{account_id}/role", json={"role": invalid}, headers=ORIGIN)
        error = _error_envelope(refused, "VALIDATION_ERROR")
        assert "clerk" in error["message"] and "manager" in error["message"], (
            f"the refusal must name the accepted values for {invalid!r}: {error['message']!r}"
        )
        assert _stored(db_path, account_id).role is UserRole.CLERK, (
            f"the refused role {invalid!r} must leave the stored role unchanged"
        )


# --- PUT /api/staff/{id}/password: reset replaces the old one ---------------------------------------


def test_a_manager_resets_a_password_the_old_one_is_rejected_and_the_new_one_authenticates(
    manager: TestClient, db_path: Path
) -> None:
    """Spec: a reset password replaces the old one — the stored value is only
    the PBKDF2 hash, the new password authenticates immediately, the old is
    rejected, and no response echoes the plaintext."""
    created = _add_account(manager, NEW_ACCOUNT, "clerk")
    assert created.status_code == 201, created.text
    account_id = created.json()["id"]

    reset = manager.put(f"/api/staff/{account_id}/password", json={"password": RESET_PASSWORD}, headers=ORIGIN)
    assert reset.status_code == 200, reset.text
    assert RESET_PASSWORD not in reset.text, "the response must never echo the password"
    user = _stored(db_path, account_id)
    assert user.password_hash.startswith("pbkdf2_sha256$"), "the reset password is stored as the project's hash"
    assert verify_password(RESET_PASSWORD, user.password_hash), "the new password authenticates"
    assert not verify_password(ADDED_PASSWORD, user.password_hash), "the old password no longer matches"

    old = manager.post(
        "/auth/login", json={"login_name": NEW_ACCOUNT, "password": ADDED_PASSWORD}, headers=ORIGIN
    )
    assert old.status_code == 401, f"the old password must be rejected: {old.status_code} {old.text}"
    login(manager, NEW_ACCOUNT, RESET_PASSWORD)


# --- anonymous and clerk refusals ----------------------------------------------------------------------


def test_anonymous_callers_get_the_unauthorized_envelope_and_create_nothing(client: TestClient, db_path: Path) -> None:
    """Spec: anonymous callers are refused with the standard unauthorized
    envelope on every staff endpoint, and no state changes."""
    _error_envelope(client.get("/api/staff"), "UNAUTHORIZED")
    _error_envelope(client.post("/api/staff", headers=ORIGIN, json={
        "login_name": NEW_ACCOUNT, "display_name": "Server", "password": ADDED_PASSWORD, "role": "clerk",
    }), "UNAUTHORIZED")
    _error_envelope(
        client.put("/api/staff/1/role", headers=ORIGIN, json={"role": "clerk"}), "UNAUTHORIZED"
    )
    _error_envelope(
        client.put("/api/staff/1/password", headers=ORIGIN, json={"password": ADDED_PASSWORD}),
        "UNAUTHORIZED",
    )
    assert _count_by_login(db_path, NEW_ACCOUNT) == 0, "no anonymous request may create state"


def test_clerks_get_the_validation_envelope_naming_the_manager_gate_with_no_state_change(
    clerk: TestClient, db_path: Path
) -> None:
    """Spec: clerk callers are refused with the validation envelope naming the
    manager gate — the same refusal the catalog and categories surfaces use —
    on every staff endpoint, and no state changes."""
    own_id = _my_id(clerk)
    for response in (
        clerk.get("/api/staff"),
        _add_account(clerk, NEW_ACCOUNT, "clerk"),
        clerk.put(f"/api/staff/{own_id}/role", json={"role": "manager"}, headers=ORIGIN),
        clerk.put(f"/api/staff/{own_id}/password", json={"password": RESET_PASSWORD}, headers=ORIGIN),
    ):
        error = _error_envelope(response, "VALIDATION_ERROR")
        assert "requires a manager" in error["message"], (
            f"the refusal must name the manager gate: {error['message']!r}"
        )
    assert _count_by_login(db_path, NEW_ACCOUNT) == 0, "no clerk request may create state"
    with db(db_path) as session:
        user = session.get(User, own_id)
        assert user is not None
        assert user.role is UserRole.CLERK, "the clerk's own role is unchanged"
        assert verify_password(DEMO_PASSWORD, user.password_hash), "the clerk's password is unchanged"


# --- the last-manager rule through the API -------------------------------------------------------------


def test_the_last_manager_cannot_be_demoted_through_the_api_naming_the_situation(
    manager: TestClient, db_path: Path
) -> None:
    """Spec: a role change that would leave the kitchen with no manager is
    refused naming the situation, as on the CLI and UI — and the role is
    unchanged."""
    manager_id = _my_id(manager)
    refused = manager.put(f"/api/staff/{manager_id}/role", json={"role": "clerk"}, headers=ORIGIN)
    error = _error_envelope(refused, "VALIDATION_ERROR")
    lowered = error["message"].lower()
    assert "manager" in lowered, f"the refusal must name the situation: {error['message']!r}"
    assert "need" in lowered, f"the refusal must say the kitchen needs a manager: {error['message']!r}"
    assert _stored(db_path, manager_id).role is UserRole.MANAGER, "the refused change leaves the role unchanged"


def test_adding_a_second_manager_makes_the_demotion_succeed(
    manager: TestClient, db_path: Path
) -> None:
    """Spec: a manager can create a second manager — adding with the `manager`
    role is never blocked — and with two managers the demotion succeeds: the
    guard fires only at zero managers (design D2)."""
    manager_id = _my_id(manager)
    second = _add_account(manager, "second-manager", "manager")
    assert second.status_code == 201, second.text
    assert _stored(db_path, second.json()["id"]).role is UserRole.MANAGER

    demoted = manager.put(f"/api/staff/{manager_id}/role", json={"role": "clerk"}, headers=ORIGIN)
    assert demoted.status_code == 200, demoted.text
    assert _stored(db_path, manager_id).role is UserRole.CLERK, "one manager remains: the change succeeds"