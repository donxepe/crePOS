"""The crePOS command line (T014; plan.md Project Structure).

    mise run crepos init --db kitchen.db      # schema + admin account
    mise run crepos seed-demo                 # the quickstart fixture
    mise run crepos serve                     # the app, on the configured base URL
    mise run crepos staff list                # every account with its role (no server needed)
    mise run crepos backup-now                # one manual backup cycle, now
    mise run crepos backup-status             # the derived backup status
    mise run crepos backup-verify copy.db     # restore check for one backup copy

`--db` selects the SQLite file for every command; it overrides `CREPOS_DB` and falls
back to `kitchen.db` (research R2: one file, one kitchen). `init` and `seed-demo` need
only that path; `serve` needs the whole startup config — database, base URL, currency,
secret key — and refuses to run without it, naming the variable, the value it got and
the fix (constitution Quality Standards, `app.main.load_config`).

There is no second seeding path: `seed-demo` writes the fixture through the same
entities and the same `BEGIN IMMEDIATE` transaction the stock service uses (T019), so
every seeded balance is explained by a movement row (INV-1) and a hand check against
`quickstart.md` is meaningful. The demo recipe is saved with
`app.services.recipes.save_version` (T028), so its lines get the same price check
(FR-014, INV-7) and the same version numbering as any API save.

The CLI also ships the backup operator commands (feature `database-backup`,
design §"CLI and restore check"): `backup-now` runs the same `run_cycle()`
path as the scheduler subprocess, so a manual run records exactly what a
scheduled occurrence records; `backup-status` derives the same status the
API and dashboard render from the state records beside the copies, never
opening `kitchen.db` — the recovery path when the database is lost; and
`backup-verify <file>` runs the restore check (`app.backup.restore_check`)
against the reference recorded for that copy, returning its exit codes.

The `staff` family (feature `staff-accounts`, design D5) is the same shape:
`staff list | add | set-role | reset-password` are thin adapters over the
shared staff service (`app.services.staff`), so the CLI, the API, and the UI
inherit the identical role validation, duplicate-login refusal, and
last-manager guard. Passwords follow `init`'s prompt-or-flag pattern, and no
command echoes one.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.backup.config import BackupConfig
from app.backup.cycle import (
    EXIT_BUSY,
    EXIT_FAILED,
    EXIT_GOOD,
    OUTCOME_BUSY,
    OUTCOME_FAILED,
    OUTCOME_GOOD,
    run_cycle,
)
from app.backup.restore_check import check_restored_copy
from app.backup.state import StateError
from app.backup.status import derive_status
from app.db import begin_immediate, build_engine, session_factory
from app.errors import NOT_FOUND, DomainError
from app.main import DEFAULT_DB_PATH, load_config
from app.models import (
    Ingredient,
    IngredientPrice,
    IngredientStock,
    MovementType,
    Recipe,
    StockMovement,
    User,
    create_schema,
)
from app.models.user import UserRole, hash_password
from app.services.recipes import save_version
from app.services.staff import add_staff, list_staff, reset_password, set_role
from app.units import to_cents, to_minor

# The account quickstart.md logs in with; `seed-demo` creates it if it is absent.
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"
DEFAULT_ADMIN_LOGIN = "admin"
DEFAULT_ADMIN_DISPLAY_NAME = "Administrator"

# quickstart.md §Demo seed data: display values here, minor-unit integers in the DB.
DEMO_INGREDIENTS = (
    {"name": "Flour", "unit": "kg", "min_stock": "2.0", "quantity": "10.000", "unit_cost": "0.60"},
    {"name": "Milk", "unit": "L", "min_stock": "1.0", "quantity": "4.000", "unit_cost": "0.90"},
    {"name": "Butter", "unit": "kg", "min_stock": "1.5", "quantity": "2.000", "unit_cost": "5.00"},
    {"name": "Sugar", "unit": "kg", "min_stock": "0.5", "quantity": "1.000", "unit_cost": "0.80"},
)
DEMO_RECIPE = {
    "name": "Crêpe Classique",
    "plates_per_batch": 20,
    "selling_price": "3.00",
    # per batch: 1.000 kg flour, 0.400 L milk, 0.200 kg butter, 0.100 kg sugar
    "lines": (("Flour", "1.000"), ("Milk", "0.400"), ("Butter", "0.200"), ("Sugar", "0.100")),
}


def _resolve_db(args: argparse.Namespace) -> Path:
    """`--db`, then `CREPOS_DB`, then the default — the same order for every command."""
    return Path(args.db or os.environ.get("CREPOS_DB", DEFAULT_DB_PATH))


def _get_or_create_user(
    session: Session, login_name: str, display_name: str, password: str, role: UserRole
) -> tuple[User, bool]:
    """Return (user, created). The role is passed explicitly — the account-creation
    path never depends on the column default. An existing account keeps its stored
    role and hash (INV-2-style: re-running `init` must not silently reset a
    kitchen's password or role)."""
    user = session.scalar(select(User).where(User.login_name == login_name))
    if user is not None:
        return user, False
    user = User(
        login_name=login_name,
        display_name=display_name,
        password_hash=hash_password(password),
        role=role,
    )
    session.add(user)
    return user, True


def init_database(db_path: Path, login_name: str, display_name: str, password: str) -> list[str]:
    """Create the schema and the admin account, reporting what changed."""
    engine = build_engine(db_path)  # actionable ValueError if the path is unusable
    create_schema(engine)
    try:
        with session_factory(engine)() as session, begin_immediate(session):
            user, created = _get_or_create_user(
                session, login_name, display_name, password, role=UserRole.MANAGER
            )
            login, display, role = user.login_name, user.display_name, user.role.value
    finally:
        engine.dispose()

    if created:
        return [
            f"schema created in {db_path}",
            f"admin account {login!r} created (display name {display!r}, role {role})",
            "log in with that account; every write is attributed to it (FR-003)",
        ]
    return [
        f"schema ready in {db_path}",
        f"admin account {login!r} already exists; its role and password were not changed",
    ]


def seed_demo(
    db_path: Path,
    login_name: str = DEMO_LOGIN,
    password: str = DEMO_PASSWORD,
    display_name: str = "Chef",
) -> list[str]:
    """Load the quickstart fixture, idempotently (quickstart.md §Demo seed data).

    Each ingredient arrives as one `RECEIPT` movement whose `unit_cost_cents` is the
    seeded price, so the balance and the movement history agree from the first run.
    Re-running adds nothing: existing names and the existing recipe are reported, not
    duplicated.
    """
    engine = build_engine(db_path)
    create_schema(engine)
    try:
        with session_factory(engine)() as session, begin_immediate(session):
            user, created_user = _get_or_create_user(
                session, login_name, display_name, password, role=UserRole.CLERK
            )
            report = [
                f"staff account {user.login_name!r} created"
                if created_user
                else f"staff account {user.login_name!r} already existed",
            ]

            ingredients: dict[str, Ingredient] = {}
            for spec in DEMO_INGREDIENTS:
                existing = session.scalar(select(Ingredient).where(Ingredient.name == spec["name"]))
                if existing is not None:
                    report.append(f"ingredient {spec['name']!r} already present; left untouched")
                    ingredients[spec["name"]] = existing
                    continue
                quantity = to_minor(spec["quantity"], spec["unit"])
                unit_cost = to_cents(spec["unit_cost"])
                ingredient = Ingredient(
                    name=spec["name"],
                    unit_of_measure=spec["unit"],
                    min_stock_quantity=to_minor(spec["min_stock"], spec["unit"]),
                )
                session.add(ingredient)
                session.flush()  # ingredient.id is needed by the stock and price rows
                # The opening stock is a receipt, not a bare balance write: INV-1.
                session.add(IngredientStock(ingredient_id=ingredient.id, quantity=quantity))
                session.add(IngredientPrice(ingredient_id=ingredient.id, unit_cost_cents=unit_cost))
                session.add(
                    StockMovement(
                        ingredient_id=ingredient.id,
                        type=MovementType.RECEIPT,
                        quantity_signed=quantity,
                        unit_cost_cents=unit_cost,
                        price_unknown=False,
                        user_id=user.id,
                        source_ref="seed-demo",
                    )
                )
                ingredients[spec["name"]] = ingredient
                report.append(
                    f"{spec['name']}: {spec['quantity']} {spec['unit']} in stock, "
                    f"min {spec['min_stock']}, price {spec['unit_cost']}/{spec['unit']}"
                )

            recipe = session.scalar(select(Recipe).where(Recipe.name == DEMO_RECIPE["name"]))
            if recipe is not None:
                report.append(f"recipe {DEMO_RECIPE['name']!r} already present; left untouched")
            else:
                recipe = Recipe(name=DEMO_RECIPE["name"])
                session.add(recipe)
                session.flush()
                # The fixture is saved through the same version-append path the API
                # uses (T028): the price check and the version numbering are not
                # re-implemented here (FR-014, INV-3).
                version = save_version(
                    session,
                    recipe.id,
                    plates_per_batch=DEMO_RECIPE["plates_per_batch"],
                    selling_price_cents=to_cents(DEMO_RECIPE["selling_price"]),
                    lines=[
                        {
                            "ingredient_id": ingredients[name].id,
                            "quantity_per_batch": to_minor(quantity_per_batch, ingredients[name].unit_of_measure),
                        }
                        for name, quantity_per_batch in DEMO_RECIPE["lines"]
                    ],
                )
                report.append(
                    f"recipe {DEMO_RECIPE['name']!r} v{version.version}: {DEMO_RECIPE['plates_per_batch']} plates per batch "
                    f"at {DEMO_RECIPE['selling_price']} per plate"
                )
    finally:
        engine.dispose()

    return report


def serve(db_path: Path, host: str | None, port: int | None) -> int:
    """Run the app over the validated startup config."""
    import uvicorn  # the ASGI server named in 002-db-backup research R1

    # `--db` beats CREPOS_DB, exactly as it does for init/seed-demo.
    env = dict(os.environ)
    env["CREPOS_DB"] = str(db_path)
    config = load_config(env)  # names the missing/bad variable and the fix
    url = urlparse(config.base_url)
    serve_host = host or url.hostname or "127.0.0.1"
    serve_port = port if port is not None else (url.port or 8000)

    from app.main import create_app

    app = create_app(config)
    print(f"crePOS listening on http://{serve_host}:{serve_port} (db {config.db_path})")
    uvicorn.run(app, host=serve_host, port=serve_port)
    return 0


def backup_now(db_path: Path) -> int:
    """One manual backup cycle: the same `run_cycle()` path the scheduler
    subprocess runs (spec "Operator commands use the same cycle and
    checks"), so a manual run records the same run record, manifest entry,
    and state a scheduled occurrence records."""
    config = BackupConfig.from_env(os.environ)
    if config is None:
        print(
            "backup-now needs a backup directory: set CREPOS_BACKUP_DIR to an "
            "existing writable directory to take a manual copy",
            file=sys.stderr,
        )
        return 1
    result = run_cycle(config, db_path)
    detail = f" ({result.reason})" if result.reason else ""
    print(f"backup-now: {result.outcome}{detail}")
    return {OUTCOME_GOOD: EXIT_GOOD, OUTCOME_FAILED: EXIT_FAILED, OUTCOME_BUSY: EXIT_BUSY}[
        result.outcome
    ]


def backup_status() -> int:
    """The derived backup status, printed for the operator.

    This is the same derivation the API and dashboard render
    (`app.backup.status.derive_status`), reading only the state records
    beside the copies — `kitchen.db` is never opened, so this is the
    recovery path that works when the database is lost."""
    config = BackupConfig.from_env(os.environ)
    status = derive_status(config, datetime.now(UTC))
    print(f"backup status: {status.state}")
    if status.cadence is not None:
        print(f"  cadence: {status.cadence}; next due: {status.next_due}")
    if status.last_good_backup is not None:
        good = status.last_good_backup
        print(
            f"  last good backup: {good.created_at} "
            f"({good.size_bytes} bytes, verified={good.verified})"
        )
    if status.flag is not None:
        print(f"  flag: {status.flag.reason} (since {status.flag.since})")
    if status.protection is not None:
        protection = status.protection
        offsite = "none" if protection.offsite is None else protection.offsite.status
        print(
            f"  protection: local_current={protection.local_current}, "
            f"fully_protected={protection.fully_protected}, offsite={offsite}"
        )
    if status.reason is not None:
        print(f"  reason: {status.reason}", file=sys.stderr)
    return 0


def backup_verify(copy_path: Path) -> int:
    """The restore check for one backup copy: the same `check_restored_copy`
    the restore runbook names, against the reference recorded for that copy
    (a sibling `state.json` first, then the configured backup directory).
    Returns the check's own exit codes."""
    config = BackupConfig.from_env(os.environ)
    # An unconfigured kitchen has no backup directory, so the sibling state
    # record is the only reference the check can resolve; it still never
    # guesses a pass.
    backup_dir = config.backup_dir if config is not None else copy_path.parent
    try:
        result = check_restored_copy(copy_path, backup_dir)
    except StateError as exc:
        print(f"error: the backup state record cannot be read: {exc}", file=sys.stderr)
        return 1
    print(result.message, file=sys.stdout if result.ok else sys.stderr)
    return result.exit_code


def _staff_password(command: str, password: str | None) -> str | None:
    """`init`'s prompt-or-flag pattern for the staff family (design D5): a
    missing `--password` prompts on a terminal so the plaintext never lands
    in shell history, and refuses off it — no account is ever managed
    without a password. `None` means the command must stop."""
    if password is not None:
        return password
    if not sys.stdin.isatty():
        print(
            f"{command} needs a password: pass --password '…' or run it in a "
            "terminal to be prompted",
            file=sys.stderr,
        )
        return None
    password = getpass.getpass("password: ")
    if not password:
        print(f"{command} needs a non-empty password", file=sys.stderr)
        return None
    return password


def _staff_account(session: Session, login_name: str) -> User:
    """The account a command names by its login name; an unknown name is
    refused in the contract's vocabulary, like the service's own refusals."""
    user = session.scalar(select(User).where(User.login_name == login_name))
    if user is None:
        raise DomainError(NOT_FOUND, f"no staff account named {login_name!r}")
    return user


def staff_list(db_path: Path) -> int:
    """Every account with its login name, display name, and role: the same
    listing (`app.services.staff.list_staff`) the staff page and API show,
    read host-side with no server running. No password appears here or
    anywhere in the family."""
    engine = build_engine(db_path)
    try:
        with session_factory(engine)() as session:
            rows = list_staff(session)
    finally:
        engine.dispose()
    if not rows:
        print("no staff accounts")
    for row in rows:
        print(f"{row['login_name']:<12} {row['display_name']:<20} {row['role']}")
    return 0


def staff_add(db_path: Path, login_name: str, display_name: str, password: str, role: str) -> int:
    """Create one account through the shared service: the role validation and
    the duplicate-login refusal (naming the existing account) are the
    service's, and the transaction boundary is this command's. Adding a
    `manager` is never blocked, so a clerk-only kitchen recovers."""
    engine = build_engine(db_path)
    try:
        with session_factory(engine)() as session, begin_immediate(session):
            row = add_staff(session, login_name, display_name, password, role)
    finally:
        engine.dispose()
    print(
        f"staff account {row['login_name']!r} created "
        f"(display name {row['display_name']!r}, role {row['role']})"
    )
    return 0


def staff_set_role(db_path: Path, login_name: str, role: str) -> int:
    """Change an account's role through the shared service: the accepted
    values (`clerk`, `manager`) and the last-manager guard are the
    service's, so the CLI inherits them identically. A refused change
    leaves the stored role untouched."""
    engine = build_engine(db_path)
    try:
        with session_factory(engine)() as session, begin_immediate(session):
            row = set_role(session, _staff_account(session, login_name).id, role)
    finally:
        engine.dispose()
    print(f"staff account {row['login_name']!r} is now {row['role']}")
    return 0


def staff_reset_password(db_path: Path, login_name: str, password: str) -> int:
    """Replace an account's password through the shared service: the new one
    is stored as the project's PBKDF2 hash and authenticates at sign-in
    immediately; the plaintext is never printed."""
    engine = build_engine(db_path)
    try:
        with session_factory(engine)() as session, begin_immediate(session):
            row = reset_password(session, _staff_account(session, login_name).id, password)
    finally:
        engine.dispose()
    print(f"password reset for staff account {row['login_name']!r}; the new password works at sign-in")
    return 0


def _add_db_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--db",
        default=None,
        help=f"the SQLite file (default: CREPOS_DB, or {DEFAULT_DB_PATH})",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="crepos",
        description=(
            "crePOS kitchen setup, server, staff, and backup commands: "
            "init | seed-demo | serve | staff | backup-now | backup-status | backup-verify"
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init", help="create the schema and the admin account")
    _add_db_argument(init_parser)
    init_parser.add_argument("--admin", default=DEFAULT_ADMIN_LOGIN, help="admin login name (default: admin)")
    init_parser.add_argument(
        "--display-name",
        default=DEFAULT_ADMIN_DISPLAY_NAME,
        help="name shown in movement history",
    )
    init_parser.add_argument(
        "--password",
        default=None,
        help="admin password; omit it to be prompted (keeps it out of the shell history)",
    )

    seed_parser = subparsers.add_parser("seed-demo", help="load the quickstart demo ingredients and recipe")
    _add_db_argument(seed_parser)
    seed_parser.add_argument("--user", default=DEMO_LOGIN, help="demo staff login (default: chef)")
    seed_parser.add_argument(
        "--password",
        default=DEMO_PASSWORD,
        help="demo staff password (default: the quickstart password; change it for a real kitchen)",
    )

    serve_parser = subparsers.add_parser("serve", help="run the API and the UI")
    _add_db_argument(serve_parser)
    serve_parser.add_argument("--host", default=None, help="override the host from CREPOS_BASE_URL")
    serve_parser.add_argument("--port", type=int, default=None, help="override the port from CREPOS_BASE_URL")

    backup_now_parser = subparsers.add_parser(
        "backup-now", help="run one backup cycle now (the scheduler's own run_cycle path)"
    )
    _add_db_argument(backup_now_parser)

    backup_status_parser = subparsers.add_parser(
        "backup-status", help="print the derived backup status (state records only; no database)"
    )
    _add_db_argument(backup_status_parser)

    backup_verify_parser = subparsers.add_parser(
        "backup-verify", help="restore-check one backup copy against its recorded reference"
    )
    backup_verify_parser.add_argument(
        "file",
        help="the backup copy to verify; its reference comes from the recorded state, never a guess",
    )

    staff_parser = subparsers.add_parser(
        "staff", help="manage staff accounts from the host (no server needed)"
    )
    staff_subparsers = staff_parser.add_subparsers(dest="staff_command", required=True)

    staff_list_parser = staff_subparsers.add_parser(
        "list", help="every account with its login name, display name, and role"
    )
    _add_db_argument(staff_list_parser)

    staff_add_parser = staff_subparsers.add_parser(
        "add", help="create an account that authenticates with its password at once"
    )
    _add_db_argument(staff_add_parser)
    staff_add_parser.add_argument("--login", required=True, help="the account's login name")
    staff_add_parser.add_argument(
        "--display-name", required=True, help="the name shown in movement history"
    )
    staff_add_parser.add_argument("--role", required=True, help="the account's role: clerk or manager")
    staff_add_parser.add_argument(
        "--password",
        default=None,
        help="the account's password; omit it to be prompted (keeps it out of the shell history)",
    )

    staff_set_role_parser = staff_subparsers.add_parser(
        "set-role", help="change an account's role (clerk or manager)"
    )
    _add_db_argument(staff_set_role_parser)
    staff_set_role_parser.add_argument("login_name", help="the account's login name")
    staff_set_role_parser.add_argument(
        "role", help="the new role: clerk or manager; the last manager cannot be demoted"
    )

    staff_reset_parser = staff_subparsers.add_parser(
        "reset-password", help="replace an account's password (the old one stops working)"
    )
    _add_db_argument(staff_reset_parser)
    staff_reset_parser.add_argument("login_name", help="the account's login name")
    staff_reset_parser.add_argument(
        "--password",
        default=None,
        help="the new password; omit it to be prompted (keeps it out of the shell history)",
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        if args.command == "init":
            db_path = _resolve_db(args)
            password = args.password
            if password is None:
                if not sys.stdin.isatty():
                    print(
                        "init needs the admin password: pass --password '…' or run it in a terminal "
                        "to be prompted; crePOS cannot create an account without one",
                        file=sys.stderr,
                    )
                    return 1
                password = getpass.getpass(f"password for {args.admin}: ")
                if not password:
                    print("init needs a non-empty admin password", file=sys.stderr)
                    return 1
            for line in init_database(db_path, args.admin, args.display_name, password):
                print(line)
            return 0

        if args.command == "seed-demo":
            for line in seed_demo(_resolve_db(args), login_name=args.user, password=args.password):
                print(line)
            return 0

        if args.command == "backup-now":
            return backup_now(_resolve_db(args))
        if args.command == "backup-status":
            return backup_status()
        if args.command == "backup-verify":
            return backup_verify(Path(args.file))

        if args.command == "staff":
            if args.staff_command == "list":
                return staff_list(_resolve_db(args))
            if args.staff_command == "add":
                password = _staff_password("staff add", args.password)
                if password is None:
                    return 1
                return staff_add(
                    _resolve_db(args), args.login, args.display_name, password, args.role
                )
            if args.staff_command == "set-role":
                return staff_set_role(_resolve_db(args), args.login_name, args.role)
            password = _staff_password("staff reset-password", args.password)
            if password is None:
                return 1
            return staff_reset_password(_resolve_db(args), args.login_name, password)

        return serve(_resolve_db(args), args.host, args.port)
    except (ValueError, DomainError) as exc:
        # Startup or fixture validation failure: say what is wrong, where, and how to fix it.
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
