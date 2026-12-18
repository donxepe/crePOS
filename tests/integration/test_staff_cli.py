"""RED tests for the staff-accounts change (task 4.1): the `crepos staff`
command family.

Pins the "Staff accounts are manageable from the host without the server"
requirement and its refusal scenarios at the CLI boundary. Every command runs
against the resolved database path (`--db`, or `CREPOS_DB` where noted) with
no server running — no TestClient, no app, just `main()` over the throwaway
database. Assertions read the externally observable state (the stored role
and password hash — constitution Principle II) and the operator-facing
output, never private state.

The behaviors pinned (delta spec staff-accounts):

* `staff list` shows every account with its login name, display name, and
  role;
* `staff add` creates an account that authenticates with the chosen password
  (the sign-in primitive `verify_password` accepts it) and stores the role;
  adding a `manager` is never blocked, so a clerk-only kitchen can recover;
* a duplicate login name is refused naming the existing account, with
  nothing created;
* `staff set-role` accepts `clerk`/`manager` and changes the stored role; an
  unaccepted role is refused naming the accepted values (the internal enum
  member names are not accepted inputs, design D4); a demotion that would
  leave zero managers is refused naming the situation, while a promotion is
  never blocked — so a clerk-only kitchen recovers through it (the recovery
  scenario);
* `staff reset-password` replaces the stored password: the new one
  authenticates, the old one is rejected, and the stored value is a hash;
* no surface output echoes a password.

These tests are RED against the current code: `app.cli` has no `staff`
subcommand family yet (task 4.2 implements them), so the parser rejects every
`staff` invocation with `SystemExit(2)` before any command runs.
"""

from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.cli import (
    DEFAULT_ADMIN_DISPLAY_NAME,
    DEFAULT_ADMIN_LOGIN,
    DEMO_LOGIN,
    DEMO_PASSWORD,
    main,
)
from app.db import build_engine, session_factory
from app.models.user import User, UserRole, verify_password

# The known plaintexts: none of them may ever reach a command's output.
INIT_PASSWORD = "kitchen-init-password"
ADDED_PASSWORD = "added-account-password"
IMPOSTOR_PASSWORD = "impostor-password"
FRESH_PASSWORD = "fresh-reset-password"
RESET_PASSWORD = "reset-account-password"


def _stored_account(db_path: Path, login_name: str) -> tuple[str, UserRole, str]:
    """The (display name, role, password hash) stored for `login_name` — the
    recorded state every assertion below reads, never a command's output."""
    engine = build_engine(db_path)
    try:
        with session_factory(engine)() as session:
            user = session.scalar(select(User).where(User.login_name == login_name))
            assert user is not None, f"no account {login_name!r} stored in {db_path}"
            return user.display_name, user.role, user.password_hash
    finally:
        engine.dispose()


def _account_count(db_path: Path, login_name: str) -> int:
    """How many rows carry `login_name` — the duplicate-refusal assertion."""
    engine = build_engine(db_path)
    try:
        with session_factory(engine)() as session:
            return session.scalar(
                select(func.count()).select_from(User).where(User.login_name == login_name)
            )
    finally:
        engine.dispose()


def _init(db_path: Path) -> None:
    """The starting kitchen: `crepos init`'s manager account."""
    assert main(["init", "--db", str(db_path), "--password", INIT_PASSWORD]) == 0


def _add(db_path: Path, login_name: str, display_name: str, password: str, role: str) -> int:
    """`crepos staff add` over the resolved database path."""
    return main([
        "staff", "add", "--db", str(db_path),
        "--login", login_name, "--display-name", display_name,
        "--password", password, "--role", role,
    ])


# --- staff list ------------------------------------------------------------------------------


def test_staff_list_shows_every_account_with_login_display_name_and_role(
    db_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """Spec: listing shows who can do what — every account with its login
    name, display name, and role. Runs against the resolved database path
    (`CREPOS_DB` here, no `--db` flag) with no server running."""
    assert main(["init", "--db", str(db_path), "--password", INIT_PASSWORD]) == 0
    assert main(["seed-demo", "--db", str(db_path)]) == 0
    monkeypatch.setenv("CREPOS_DB", str(db_path))
    assert main(["staff", "list"]) == 0
    captured = capsys.readouterr()
    text = captured.out + captured.err
    for expected in (
        DEFAULT_ADMIN_LOGIN,
        DEFAULT_ADMIN_DISPLAY_NAME,
        "manager",
        DEMO_LOGIN,
        "Chef",
        "clerk",
    ):
        assert expected in text, f"`staff list` must show {expected!r}: {text!r}"
    assert INIT_PASSWORD not in text and DEMO_PASSWORD not in text


# --- staff add -------------------------------------------------------------------------------


def test_staff_add_creates_an_account_that_authenticates_with_its_password(
    db_path: Path, capsys: pytest.CaptureFixture
) -> None:
    """Spec: a new account can sign in at once — it authenticates with the
    chosen password (the sign-in primitive `verify_password`) and its
    permissions match its role. Adding a `manager` is never blocked: the
    last-manager guard only guards role changes (spec, recovery scenario)."""
    _init(db_path)
    assert _add(db_path, "server", "Server", ADDED_PASSWORD, "manager") == 0
    display, role, password_hash = _stored_account(db_path, "server")
    assert display == "Server"
    assert role is UserRole.MANAGER
    assert verify_password(ADDED_PASSWORD, password_hash), (
        "the added account must authenticate with its chosen password"
    )
    assert password_hash != ADDED_PASSWORD, "the password must be stored as a hash"
    captured = capsys.readouterr()
    assert ADDED_PASSWORD not in captured.out + captured.err


def test_staff_add_refuses_a_duplicate_login_naming_the_existing_account(
    db_path: Path, capsys: pytest.CaptureFixture
) -> None:
    """Spec: a duplicate login name is refused naming the existing account
    and nothing is created (the attribution key stays one row per name,
    FR-003)."""
    _init(db_path)
    assert _add(db_path, "server", "Server", ADDED_PASSWORD, "clerk") == 0
    exit_code = _add(db_path, "server", "Impostor", IMPOSTOR_PASSWORD, "manager")
    assert exit_code != 0, "a duplicate login name must be refused"
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert "server" in text, f"the refusal must name the existing account: {text!r}"
    assert _account_count(db_path, "server") == 1, "the refused add must create nothing"
    display, role, password_hash = _stored_account(db_path, "server")
    assert display == "Server", "the refused add must not touch the existing account"
    assert role is UserRole.CLERK
    assert verify_password(ADDED_PASSWORD, password_hash), (
        "the existing account's password must be untouched"
    )


# --- staff set-role ---------------------------------------------------------------------------


def test_staff_set_role_changes_the_stored_role(db_path: Path) -> None:
    """Spec: a valid role change takes effect — the stored role changes.
    Promoting the added clerk and demoting it back both succeed here: the
    kitchen keeps a manager (the init account) either way, so the
    last-manager guard never fires."""
    _init(db_path)
    assert _add(db_path, "server", "Server", ADDED_PASSWORD, "clerk") == 0
    assert main(["staff", "set-role", "--db", str(db_path), "server", "manager"]) == 0
    assert _stored_account(db_path, "server")[1] is UserRole.MANAGER
    assert main(["staff", "set-role", "--db", str(db_path), "server", "clerk"]) == 0
    assert _stored_account(db_path, "server")[1] is UserRole.CLERK


def test_staff_set_role_refuses_an_unaccepted_role_naming_the_accepted_values(
    db_path: Path, capsys: pytest.CaptureFixture
) -> None:
    """Spec: an invalid role is refused naming the accepted values and the
    stored role is unchanged. The internal enum member names (`MANAGER`) are
    not accepted inputs either — the spec's values are `clerk`/`manager`
    (design D4)."""
    _init(db_path)
    assert _add(db_path, "server", "Server", ADDED_PASSWORD, "clerk") == 0
    for invalid in ("supervisor", "MANAGER"):
        exit_code = main(["staff", "set-role", "--db", str(db_path), "server", invalid])
        assert exit_code != 0, f"role {invalid!r} must be refused"
        captured = capsys.readouterr()
        text = captured.out + captured.err
        assert "clerk" in text and "manager" in text, (
            f"the refusal must name the accepted values for {invalid!r}: {text!r}"
        )
        assert _stored_account(db_path, "server")[1] is UserRole.CLERK, (
            f"the refused role {invalid!r} must leave the stored role unchanged"
        )


def test_staff_set_role_refuses_to_demote_the_last_manager_naming_the_situation(
    db_path: Path, capsys: pytest.CaptureFixture
) -> None:
    """Spec: the last manager cannot be demoted — the change is refused
    naming that the kitchen needs a manager, and the role is unchanged."""
    _init(db_path)  # the init account is the kitchen's only manager
    exit_code = main(["staff", "set-role", "--db", str(db_path), DEFAULT_ADMIN_LOGIN, "clerk"])
    assert exit_code != 0, "demoting the last manager must be refused"
    captured = capsys.readouterr()
    text = captured.out + captured.err
    lowered = text.lower()
    assert "manager" in lowered, f"the refusal must name the situation: {text!r}"
    assert "need" in lowered, f"the refusal must say the kitchen needs a manager: {text!r}"
    assert _stored_account(db_path, DEFAULT_ADMIN_LOGIN)[1] is UserRole.MANAGER


# --- the recovery scenario: a clerk-only kitchen -----------------------------------------------


def test_staff_set_role_recovers_a_clerk_only_kitchen(db_path: Path) -> None:
    """Spec: a pre-change clerk-only kitchen recovers — `seed-demo` over a
    fresh database leaves exactly one account, a clerk (the shape the old init
    left), and `crepos staff set-role` promotes it: the last-manager guard
    only guards demotions, so the promotion succeeds and the kitchen ends up
    with a manager account whose password authenticates — it can sign in and
    reach the manager-only surfaces."""
    assert main(["seed-demo", "--db", str(db_path)]) == 0
    assert _stored_account(db_path, DEMO_LOGIN)[1] is UserRole.CLERK, (
        "the starting kitchen is clerk-only: one account, zero managers"
    )
    assert main(["staff", "set-role", "--db", str(db_path), DEMO_LOGIN, "manager"]) == 0
    _, role, password_hash = _stored_account(db_path, DEMO_LOGIN)
    assert role is UserRole.MANAGER, "the promoted clerk is the kitchen's manager"
    assert verify_password(DEMO_PASSWORD, password_hash), (
        "the promoted account's password authenticates: it can sign in at the manager gates"
    )


# --- staff reset-password ---------------------------------------------------------------------


def test_staff_reset_password_replaces_the_old_one(
    db_path: Path, capsys: pytest.CaptureFixture
) -> None:
    """Spec: a reset password replaces the old one — the new password is
    accepted and the old password is rejected (the sign-in primitive
    `verify_password`); the stored value is the PBKDF2 hash."""
    _init(db_path)
    exit_code = main([
        "staff", "reset-password", "--db", str(db_path),
        DEFAULT_ADMIN_LOGIN, "--password", FRESH_PASSWORD,
    ])
    assert exit_code == 0
    _, _, password_hash = _stored_account(db_path, DEFAULT_ADMIN_LOGIN)
    assert verify_password(FRESH_PASSWORD, password_hash), "the new password must authenticate"
    assert not verify_password(INIT_PASSWORD, password_hash), "the old password must be rejected"
    assert password_hash != FRESH_PASSWORD, "the password must be stored as a hash"
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert FRESH_PASSWORD not in text and INIT_PASSWORD not in text


# --- no surface output echoes a password ------------------------------------------------------


def test_no_staff_surface_output_echoes_a_password(
    db_path: Path, capsys: pytest.CaptureFixture
) -> None:
    """Spec: a password SHALL NOT be echoed in CLI output. Every command in
    the family runs once over a known plaintext; none of them may print it."""
    assert main(["init", "--db", str(db_path), "--password", INIT_PASSWORD]) == 0
    assert _add(db_path, "server", "Server", ADDED_PASSWORD, "clerk") == 0
    assert main(["staff", "set-role", "--db", str(db_path), "server", "manager"]) == 0
    assert main([
        "staff", "reset-password", "--db", str(db_path),
        "server", "--password", RESET_PASSWORD,
    ]) == 0
    assert main(["staff", "list", "--db", str(db_path)]) == 0
    captured = capsys.readouterr()
    text = captured.out + captured.err
    for password in (INIT_PASSWORD, ADDED_PASSWORD, RESET_PASSWORD):
        assert password not in text, f"no staff output may echo the password: {text!r}"
