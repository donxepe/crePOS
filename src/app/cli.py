"""The crePOS command line (T014; plan.md Project Structure).

    mise run crepos init --db kitchen.db      # schema + admin account
    mise run crepos seed-demo                 # the quickstart fixture
    mise run crepos serve                     # the app, on the configured base URL

`--db` selects the SQLite file for every command; it overrides `CREPOS_DB` and falls
back to `kitchen.db` (research R2: one file, one kitchen). `init` and `seed-demo` need
only that path; `serve` needs the whole startup config — database, base URL, currency,
secret key — and refuses to run without it, naming the variable, the value it got and
the fix (constitution Quality Standards, `app.main.load_config`).

There is no second seeding path: `seed-demo` writes the fixture through the same
entities and the same `BEGIN IMMEDIATE` transaction the stock service uses (T019), so
every seeded balance is explained by a movement row (INV-1) and a hand check against
`quickstart.md` is meaningful. Recipe lines are only created after their ingredient
has a price row (FR-014, INV-7).

Feature `002-db-backup` adds `backup-now` / `backup-status` / `backup-verify` subparsers
here; nothing else in the app is reachable from the CLI.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import begin_immediate, build_engine, session_factory
from app.main import DEFAULT_DB_PATH, load_config
from app.models import (
    Ingredient,
    IngredientPrice,
    IngredientStock,
    MovementType,
    Recipe,
    RecipeLine,
    RecipeVersion,
    StockMovement,
    User,
    create_schema,
)
from app.models.user import hash_password
from app.units import to_minor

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


def _cents(value: str) -> int:
    """Money as whole cents, rejecting anything finer than a cent (research R3)."""
    try:
        amount = Decimal(value)
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"money {value!r} is not a decimal amount, e.g. 3.00") from None
    if amount < 0:
        raise ValueError(f"money {value!r} must be >= 0")
    cents = amount * 100
    if cents != cents.to_integral_value():
        raise ValueError(f"money {value!r} is finer than one cent; money is stored in whole cents")
    return int(cents)


def _resolve_db(args: argparse.Namespace) -> Path:
    """`--db`, then `CREPOS_DB`, then the default — the same order for every command."""
    return Path(args.db or os.environ.get("CREPOS_DB", DEFAULT_DB_PATH))


def _get_or_create_user(session: Session, login_name: str, display_name: str, password: str) -> tuple[User, bool]:
    """Return (user, created). An existing account keeps its stored hash (INV-2-style:
    re-running `init` must not silently reset a kitchen's password)."""
    user = session.scalar(select(User).where(User.login_name == login_name))
    if user is not None:
        return user, False
    user = User(login_name=login_name, display_name=display_name, password_hash=hash_password(password))
    session.add(user)
    return user, True


def init_database(db_path: Path, login_name: str, display_name: str, password: str) -> list[str]:
    """Create the schema and the admin account, reporting what changed."""
    engine = build_engine(db_path)  # actionable ValueError if the path is unusable
    create_schema(engine)
    try:
        with session_factory(engine)() as session, begin_immediate(session):
            user, created = _get_or_create_user(session, login_name, display_name, password)
            login, display = user.login_name, user.display_name
    finally:
        engine.dispose()

    if created:
        return [
            f"schema created in {db_path}",
            f"admin account {login!r} created (display name {display!r})",
            "log in with that account; every write is attributed to it (FR-003)",
        ]
    return [
        f"schema ready in {db_path}",
        f"admin account {login!r} already exists; its password was not changed",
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
            user, created_user = _get_or_create_user(session, login_name, display_name, password)
            report = [
                f"staff account {user.login_name!r} created"
                if created_user
                else f"staff account {user.login_name!r} already existed",
            ]

            ingredient_ids: dict[str, int] = {}
            for spec in DEMO_INGREDIENTS:
                existing = session.scalar(select(Ingredient).where(Ingredient.name == spec["name"]))
                if existing is not None:
                    report.append(f"ingredient {spec['name']!r} already present; left untouched")
                    ingredient_ids[spec["name"]] = existing.id
                    continue
                quantity = to_minor(spec["quantity"], spec["unit"])
                unit_cost = _cents(spec["unit_cost"])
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
                ingredient_ids[spec["name"]] = ingredient.id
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
                version = RecipeVersion(
                    recipe_id=recipe.id,
                    version=1,
                    plates_per_batch=DEMO_RECIPE["plates_per_batch"],
                    selling_price_cents=_cents(DEMO_RECIPE["selling_price"]),
                )
                session.add(version)
                session.flush()
                recipe.current_version_id = version.id
                for name, quantity_per_batch in DEMO_RECIPE["lines"]:
                    ingredient = session.get(Ingredient, ingredient_ids[name])
                    # FR-014 / INV-7: a line with no price row could never be costed.
                    if session.scalar(
                        select(IngredientPrice).where(IngredientPrice.ingredient_id == ingredient.id).limit(1)
                    ) is None:
                        raise ValueError(
                            f"cannot seed recipe line {name!r}: it has no price row "
                            "(add a receipt before saving a recipe)"
                        )
                    session.add(
                        RecipeLine(
                            recipe_version_id=version.id,
                            ingredient_id=ingredient.id,
                            quantity_per_batch=to_minor(quantity_per_batch, ingredient.unit_of_measure),
                        )
                    )
                report.append(
                    f"recipe {DEMO_RECIPE['name']!r} v1: {DEMO_RECIPE['plates_per_batch']} plates per batch "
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


def _add_db_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--db",
        default=None,
        help=f"the SQLite file (default: CREPOS_DB, or {DEFAULT_DB_PATH})",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="crepos",
        description="crePOS kitchen setup and server: init | seed-demo | serve",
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

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    db_path = _resolve_db(args)

    try:
        if args.command == "init":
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
            for line in seed_demo(db_path, login_name=args.user, password=args.password):
                print(line)
            return 0

        return serve(db_path, args.host, args.port)
    except ValueError as exc:
        # Startup validation failure: say what is wrong, where, and how to fix it.
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
