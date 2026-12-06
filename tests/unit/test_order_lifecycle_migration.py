"""Migration guarantees for the order-lifecycle foundation (change 1.3 ->
`app.models._migrate_order_lifecycle`; design D1, D3, D5, D6).

The change adds three columns to the tables a shipped kitchen already
carries — `user.role` (D3), `sale.order_id` (D1), and
`production_entry.order_line_id` (D6) — backfills every pre-change account
to `manager`, and extends `PaymentMethod` with `PLATFORM` (D5). These tests
build the pre-change shape by hand — the exact DDL the shipped `kitchen.db`
carries — and assert the externally observable behaviour:

* an existing database gains the three columns and its rows survive: the
  pre-change accounts read back as `manager`, the pre-change sale and
  production entry stay valid, and the new link columns are nullable;
* a fresh database gets the same shape straight from `create_schema`, with
  new accounts defaulting to `clerk`;
* `create_schema` is idempotent: a second run changes nothing;
* the role enum holds exactly {clerk, manager};
* a `PLATFORM` sale round-trips on a migrated database — the enum column
  carries no CHECK constraint, so the upgrade needs no table rebuild;
* the new foreign keys are enforced: a sale or production entry pointing at
  an order or order line that does not exist is refused, and NULL stays
  valid.
"""

import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

from app.db import build_engine, session_factory
from app.models import create_schema
from app.models.order import Order, OrderChannel, OrderLine, OrderStatus
from app.models.production import ProductionEntry
from app.models.recipe import RecipeVersion
from app.models.sale import PaymentMethod, Sale
from app.models.user import User, UserRole, hash_password

# The pre-1.3 DDL, copied from the shipped database's `sqlite_master`.
OLD_USER = """CREATE TABLE user (
    id INTEGER NOT NULL,
    login_name VARCHAR NOT NULL,
    display_name VARCHAR NOT NULL,
    password_hash VARCHAR NOT NULL,
    created_at DATETIME NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (login_name)
)"""

OLD_RECIPE = """CREATE TABLE recipe (
    id INTEGER NOT NULL,
    name VARCHAR NOT NULL,
    current_version_id INTEGER,
    PRIMARY KEY (id),
    UNIQUE (name),
    FOREIGN KEY(current_version_id) REFERENCES recipe_version (id)
)"""

OLD_RECIPE_VERSION = """CREATE TABLE recipe_version (
    id INTEGER NOT NULL,
    recipe_id INTEGER NOT NULL,
    version INTEGER NOT NULL,
    plates_per_batch INTEGER NOT NULL,
    selling_price_cents INTEGER NOT NULL,
    created_at DATETIME NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (recipe_id, version),
    CHECK (version >= 1),
    CHECK (plates_per_batch >= 1),
    CHECK (selling_price_cents >= 0),
    FOREIGN KEY(recipe_id) REFERENCES recipe (id)
)"""

OLD_SALE = """CREATE TABLE sale (
    id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    created_at DATETIME NOT NULL,
    payment_method VARCHAR(8) NOT NULL,
    total_cents INTEGER NOT NULL,
    PRIMARY KEY (id),
    CHECK (total_cents >= 0),
    FOREIGN KEY(user_id) REFERENCES user (id)
)"""

OLD_PRODUCTION_ENTRY = """CREATE TABLE production_entry (
    id INTEGER NOT NULL,
    recipe_version_id INTEGER NOT NULL,
    plates INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    created_at DATETIME NOT NULL,
    total_cost_cents INTEGER NOT NULL,
    PRIMARY KEY (id),
    CHECK (plates >= 1),
    CHECK (total_cost_cents >= 0),
    FOREIGN KEY(recipe_version_id) REFERENCES recipe_version (id),
    FOREIGN KEY(user_id) REFERENCES user (id)
)"""


def _pre_change_database(engine) -> None:
    """Create the pre-1.3 shape and seed one account, one sale, and one
    production entry — the rows an existing kitchen carries."""
    with engine.begin() as connection:
        for ddl in (OLD_USER, OLD_RECIPE, OLD_RECIPE_VERSION, OLD_SALE, OLD_PRODUCTION_ENTRY):
            connection.execute(text(ddl))
        connection.execute(
            text(
                "INSERT INTO user (id, login_name, display_name, password_hash, created_at) "
                "VALUES (1, 'chef', 'Chef', :password_hash, '2026-01-01 00:00:00')"
            ),
            {"password_hash": hash_password("x")},
        )
        connection.execute(text("INSERT INTO recipe (id, name, current_version_id) VALUES (1, 'Crêpe Classique', NULL)"))
        connection.execute(
            text(
                "INSERT INTO recipe_version (id, recipe_id, version, plates_per_batch, "
                "selling_price_cents, created_at) VALUES (1, 1, 1, 10, 900, '2026-01-01 00:00:00')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO sale (id, user_id, created_at, payment_method, total_cents) "
                "VALUES (1, 1, '2026-01-01 00:00:00', 'CASH', 1800)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO production_entry (id, recipe_version_id, plates, user_id, "
                "created_at, total_cost_cents) VALUES (1, 1, 5, 1, '2026-01-01 00:00:00', 500)"
            )
        )


def _schema_dump(engine) -> list:
    """Every object name and its DDL — the whole-schema fingerprint."""
    with engine.begin() as connection:
        return connection.execute(text("SELECT name, sql FROM sqlite_master ORDER BY name")).all()


@pytest.fixture()
def engine(tmp_path):
    return build_engine(tmp_path / "kitchen.db")


def test_an_existing_database_gains_the_role_column_backfilled_to_manager(engine):
    """D3: the upgrade path an existing kitchen takes — every pre-change
    account becomes a manager so no current user is locked out of the
    manager-only transitions (3.4, 3.5)."""
    _pre_change_database(engine)
    create_schema(engine)

    columns = {column["name"]: column for column in inspect(engine).get_columns("user")}
    assert "role" in columns, "the migration must add `user.role`"
    assert not columns["role"]["nullable"], "the role is the permission gate; it is never absent"
    with session_factory(engine)() as session:
        user = session.scalar(select(User))
        assert user.login_name == "chef"
        assert user.role is UserRole.MANAGER, "the backfill writes the member name the ORM resolves"


def test_an_existing_database_gains_the_order_links_as_nullable_columns(engine):
    """D1/D6: the settlement and production links are nullable — the sales
    and entries that predate orders keep NULL and stay valid."""
    _pre_change_database(engine)
    create_schema(engine)

    sale_columns = {column["name"]: column for column in inspect(engine).get_columns("sale")}
    entry_columns = {column["name"]: column for column in inspect(engine).get_columns("production_entry")}
    assert "order_id" in sale_columns and sale_columns["order_id"]["nullable"]
    assert "order_line_id" in entry_columns and entry_columns["order_line_id"]["nullable"]
    with session_factory(engine)() as session:
        sale = session.get(Sale, 1)
        entry = session.get(ProductionEntry, 1)
        assert sale.order_id is None
        assert entry.order_line_id is None


def test_pre_existing_sale_rows_stay_valid_after_the_migration(engine):
    """The task's guarantee: the sale a kitchen recorded before the change
    still reads — amount, method, attribution — and the migrated table still
    takes new sales."""
    _pre_change_database(engine)
    create_schema(engine)

    with session_factory(engine)() as session:
        sale = session.get(Sale, 1)
        assert sale.total_cents == 1800
        assert sale.payment_method is PaymentMethod.CASH
        assert sale.user.login_name == "chef"
        assert sale.order_id is None
        session.add(Sale(user_id=1, payment_method=PaymentMethod.CARD, total_cents=900))
        session.commit()
    with session_factory(engine)() as session:
        new_sale = session.scalar(select(Sale).where(Sale.total_cents == 900))
        assert new_sale.payment_method is PaymentMethod.CARD


def test_a_fresh_database_gets_the_role_links_and_platform(engine):
    """A fresh kitchen gets the same shape straight from `create_schema`:
    the three columns, the role enum's set, and the PLATFORM method."""
    create_schema(engine)

    user_columns = {column["name"]: column for column in inspect(engine).get_columns("user")}
    sale_columns = {column["name"]: column for column in inspect(engine).get_columns("sale")}
    entry_columns = {column["name"]: column for column in inspect(engine).get_columns("production_entry")}
    assert "role" in user_columns and not user_columns["role"]["nullable"]
    assert "order_id" in sale_columns and sale_columns["order_id"]["nullable"]
    assert "order_line_id" in entry_columns and entry_columns["order_line_id"]["nullable"]
    assert {method.value for method in PaymentMethod} == {"CASH", "CARD", "TRANSFER", "PLATFORM"}


def test_new_accounts_default_to_clerk(engine):
    """D3: the migration backfills the accounts that exist; every account
    created from now on starts as a clerk."""
    _pre_change_database(engine)
    create_schema(engine)

    with session_factory(engine)() as session:
        session.add(User(login_name="clerk", display_name="New Clerk", password_hash=hash_password("x")))
        session.commit()
        assert session.scalar(select(User).where(User.login_name == "clerk")).role is UserRole.CLERK
        assert session.scalar(select(User).where(User.login_name == "chef")).role is UserRole.MANAGER


def test_the_role_enum_holds_the_spec_set(engine):
    """D3: the role column carries exactly {clerk, manager} — a role outside
    the set is not a value the permission gates can be written against."""
    create_schema(engine)
    assert {role.value for role in UserRole} == {"clerk", "manager"}


def test_a_platform_sale_round_trips_on_a_migrated_database(engine):
    """D5: `PLATFORM` is the uber_eats settlement method. The enum column
    carries no CHECK constraint, so an upgraded database accepts it without
    a table rebuild."""
    _pre_change_database(engine)
    create_schema(engine)

    with session_factory(engine)() as session:
        session.add(Sale(user_id=1, payment_method=PaymentMethod.PLATFORM, total_cents=2500))
        session.commit()
    with session_factory(engine)() as session:
        sale = session.scalar(select(Sale).where(Sale.total_cents == 2500))
        assert sale.payment_method is PaymentMethod.PLATFORM


def test_a_sale_order_id_links_to_an_existing_order_and_refuses_a_dangling_one(engine):
    """D1: the settlement link is a real foreign key — a sale references the
    order it settles, a sale pointing at an order that does not exist is
    refused, and NULL (the pre-change sales) stays valid."""
    _pre_change_database(engine)
    create_schema(engine)

    with session_factory(engine)() as session:
        clerk = session.scalar(select(User))
        order = Order(channel=OrderChannel.WHATSAPP, status=OrderStatus.RECEIVED, user=clerk)
        session.add(order)
        session.commit()
        session.add(Sale(user_id=clerk.id, payment_method=PaymentMethod.CASH, total_cents=100, order_id=order.id))
        session.commit()
        linked = session.scalar(select(Sale).where(Sale.total_cents == 100))
        assert linked.order_id == order.id
        assert linked.order.channel is OrderChannel.WHATSAPP
    with pytest.raises(IntegrityError), session_factory(engine)() as session:
        session.add(Sale(user_id=1, payment_method=PaymentMethod.CASH, total_cents=50, order_id=99))
        session.commit()


def test_a_production_entry_order_line_id_refuses_a_dangling_link(engine):
    """D6: the production link is a real foreign key — an entry logged
    against an order line that does not exist is refused, and NULL (batch
    production) stays valid."""
    _pre_change_database(engine)
    create_schema(engine)

    with session_factory(engine)() as session:
        clerk = session.scalar(select(User))
        version = session.scalar(select(RecipeVersion))
        order = Order(channel=OrderChannel.COUNTER, status=OrderStatus.FIRED, user=clerk)
        line = OrderLine(recipe_version=version, plates=2, unit_price_cents=900, line_total_cents=1800)
        order.lines.append(line)
        session.add(order)
        session.commit()
        session.add(
            ProductionEntry(
                recipe_version=version, plates=2, user_id=clerk.id, total_cost_cents=100, order_line_id=line.id
            )
        )
        session.commit()
        linked = session.scalar(select(ProductionEntry).where(ProductionEntry.plates == 2))
        assert linked.order_line_id == line.id
        assert linked.order_line.recipe_version_id == version.id
    with pytest.raises(IntegrityError), session_factory(engine)() as session:
        session.add(
            ProductionEntry(
                recipe_version_id=1, plates=1, user_id=1, total_cost_cents=10, order_line_id=99
            )
        )
        session.commit()


def test_create_schema_is_idempotent_after_the_migration(engine):
    """The upgrade an existing kitchen takes on every startup: the second
    run changes nothing — no column is added twice, no row is rewritten."""
    _pre_change_database(engine)
    create_schema(engine)
    before = _schema_dump(engine)
    create_schema(engine)
    assert _schema_dump(engine) == before, "a second run must change nothing"