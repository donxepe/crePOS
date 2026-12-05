"""Schema-level guarantees for the order entities (change 1.2 ->
src/app/models/order.py; order-lifecycle spec, design D1/D2/D4/D5).

The order-lifecycle delta requires a server-side `Order` that carries its
channel (`whatsapp`, `uber_eats`, `counter`, D4) and state machine
(`received → accepted → fired → ready → handed_off → paid → closed`, plus
terminal `cancelled`, D2), with an append-only `OrderEvent` log — every
transition, and every comp, carrying actor, reason, and timestamp — and
lines that snapshot the version and the price in force at intake (INV-5).
These tests pin the schema contract before the intake service (3.1–3.6)
and the order endpoints (4.1) that write and read these tables exist:

* `create_schema` creates `order`, `order_line`, and `order_event` on a
  fresh database, with the columns the spec names;
* an existing database gains the three tables on the next `create_schema`
  run, and its existing rows survive unchanged;
* `create_schema` is idempotent: a second run changes nothing;
* the channel and status enums hold exactly the spec's sets, and an order
  round-trips with its lines, a transition event, and a comp event;
* a row that breaks a CHECK — fewer than one plate, negative money, a
  negative comp amount — is refused, and nothing is stored.

RED until `src/app/models/order.py` exists.
"""

import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

from app.db import build_engine, session_factory
from app.models import create_schema
from app.models.ingredient import Ingredient
from app.models.order import Order, OrderChannel, OrderEvent, OrderLine, OrderStatus
from app.models.recipe import Recipe, RecipeLine, RecipeVersion
from app.models.user import User, hash_password

ORDER_TABLES = ("order", "order_line", "order_event")

CHANNELS = ("whatsapp", "uber_eats", "counter")
STATUSES = (
    "received",
    "accepted",
    "fired",
    "ready",
    "handed_off",
    "paid",
    "closed",
    "cancelled",
)


def _schema_dump(engine) -> list:
    """Every object name and its DDL — the whole-schema fingerprint."""
    with engine.begin() as connection:
        return connection.execute(text("SELECT name, sql FROM sqlite_master ORDER BY name")).all()


@pytest.fixture()
def engine(tmp_path):
    return build_engine(tmp_path / "kitchen.db")


def _seed_kitchen(engine) -> None:
    """The rows an order hangs off: a clerk, a dish, and its version in force."""
    with session_factory(engine)() as session:
        clerk = User(login_name="clerk", display_name="Clerk", password_hash=hash_password("x"))
        cheese = Ingredient(name="Cheese", unit_of_measure="kg")
        crepe = Recipe(name="Crêpe Classique")
        version = RecipeVersion(version=1, plates_per_batch=10, selling_price_cents=900)
        crepe.versions.append(version)
        version.lines = [RecipeLine(ingredient=cheese, quantity_per_batch=1_000_000)]
        session.add_all([clerk, cheese, crepe])
        session.commit()


def test_a_fresh_database_gets_the_three_order_tables(engine):
    create_schema(engine)
    inspector = inspect(engine)
    assert set(ORDER_TABLES) <= set(inspector.get_table_names())
    expected_columns = {
        "order": {"channel", "status", "user_id", "created_at"},
        "order_line": {
            "order_id",
            "recipe_version_id",
            "plates",
            "unit_price_cents",
            "line_total_cents",
        },
        "order_event": {
            "order_id",
            "actor_id",
            "from_status",
            "to_status",
            "reason",
            "created_at",
            "comp_order_line_id",
            "comp_amount_cents",
        },
    }
    for table, expected in expected_columns.items():
        actual = {column["name"] for column in inspector.get_columns(table)}
        assert expected <= actual, f"{table} is missing {sorted(expected - actual)}"


def test_an_existing_database_gains_the_order_tables_without_losing_its_rows(engine):
    """The upgrade path a kitchen that predates the change takes: every old
    table is still there, its rows are intact, and the new tables hang off
    them."""
    create_schema(engine)
    with engine.begin() as connection:
        # Drop exactly the three new tables: what remains is the pre-change
        # schema an existing `kitchen.db` carries.
        connection.execute(text('DROP TABLE "order_event"'))
        connection.execute(text("DROP TABLE order_line"))
        connection.execute(text('DROP TABLE "order"'))
    _seed_kitchen(engine)

    create_schema(engine)  # the upgrade run an existing kitchen takes

    assert set(ORDER_TABLES) <= set(inspect(engine).get_table_names())
    with session_factory(engine)() as session:
        assert session.scalar(select(Recipe.name)) == "Crêpe Classique"
        # The new tables hang off the existing kitchen, foreign keys intact.
        clerk = session.scalar(select(User))
        version = session.scalar(select(RecipeVersion))
        order = Order(channel=OrderChannel.WHATSAPP, status=OrderStatus.RECEIVED, user=clerk)
        order.lines = [
            OrderLine(recipe_version=version, plates=2, unit_price_cents=900, line_total_cents=1800)
        ]
        session.add(order)
        session.commit()
        reloaded = session.scalar(select(Order))
        assert reloaded.channel is OrderChannel.WHATSAPP
        assert reloaded.lines[0].line_total_cents == 1800


def test_create_schema_is_idempotent_on_an_existing_database(engine):
    create_schema(engine)
    before = _schema_dump(engine)
    create_schema(engine)
    assert _schema_dump(engine) == before, "a second run must change nothing"


def test_the_channel_and_status_enums_hold_the_spec_sets(engine):
    """The enums are the spec's sets exactly (D2, D4): a channel outside
    {whatsapp, uber_eats, counter} or a state outside the lifecycle is not
    a value an order column can carry."""
    create_schema(engine)
    assert {channel.value for channel in OrderChannel} == set(CHANNELS)
    assert {status.value for status in OrderStatus} == set(STATUSES)


def test_an_order_round_trips_with_its_lines_and_events(engine):
    create_schema(engine)
    _seed_kitchen(engine)
    with session_factory(engine)() as session:
        clerk = session.scalar(select(User))
        version = session.scalar(select(RecipeVersion))
        order = Order(channel=OrderChannel.UBER_EATS, status=OrderStatus.RECEIVED, user=clerk)
        order.lines = [
            OrderLine(recipe_version=version, plates=2, unit_price_cents=900, line_total_cents=1800)
        ]
        session.add(order)
        session.commit()

    with session_factory(engine)() as session:
        order = session.scalar(select(Order))
        assert order.channel is OrderChannel.UBER_EATS
        assert order.status is OrderStatus.RECEIVED
        assert order.user.login_name == "clerk"
        line = order.lines[0]
        assert line.plates == 2
        assert line.unit_price_cents == 900  # the intake-time snapshot (INV-5)
        assert line.line_total_cents == 1800
        assert line.recipe_version.selling_price_cents == 900
        # Every transition appends an event: actor, from→to, timestamp (D2).
        order.events.append(
            OrderEvent(actor=order.user, from_status=OrderStatus.RECEIVED, to_status=OrderStatus.FIRED)
        )
        session.commit()

    with session_factory(engine)() as session:
        order = session.scalar(select(Order))
        fired = order.events[0]
        assert fired.from_status is OrderStatus.RECEIVED
        assert fired.to_status is OrderStatus.FIRED
        assert fired.actor.login_name == "clerk"
        assert fired.created_at is not None
        # A comp is an event, not a line mutation (D5): it carries the
        # comped scope and amount, and no transition.
        order.events.append(
            OrderEvent(
                actor=order.user,
                reason="the customer's order was late",
                comp_order_line_id=order.lines[0].id,
                comp_amount_cents=900,
            )
        )
        session.commit()

    with session_factory(engine)() as session:
        order = session.scalar(select(Order))
        comp = order.events[1]
        assert comp.from_status is None
        assert comp.to_status is None
        assert comp.comp_order_line_id == order.lines[0].id
        assert comp.comp_amount_cents == 900
        # The line itself is untouched: the comp adjusts the charged total,
        # never the snapshot (D5, INV-5).
        assert order.lines[0].unit_price_cents == 900


@pytest.mark.parametrize(
    "overrides",
    [
        {"plates": 0},  # a sold dish is whole plates, at least one
        {"unit_price_cents": -1},  # money is never negative
        {"line_total_cents": -1},
    ],
)
def test_an_order_line_that_breaks_a_check_is_refused(engine, overrides):
    """The `CHECK`s are the second line of defence: the service validates
    before the first row, and SQLite refuses any row that would still break
    the rule — and nothing is stored."""
    create_schema(engine)
    _seed_kitchen(engine)
    with pytest.raises(IntegrityError) as exc, session_factory(engine)() as session:
        clerk = session.scalar(select(User))
        version = session.scalar(select(RecipeVersion))
        order = Order(channel=OrderChannel.COUNTER, status=OrderStatus.RECEIVED, user=clerk)
        fields = {
            "recipe_version": version,
            "plates": 1,
            "unit_price_cents": 900,
            "line_total_cents": 900,
        }
        fields.update(overrides)
        order.lines = [OrderLine(**fields)]
        session.add(order)
        session.flush()
    assert "CHECK" in str(exc.value).upper()
    with session_factory(engine)() as session:
        assert session.scalar(text('SELECT COUNT(*) FROM "order"')) == 0
        assert session.scalar(text("SELECT COUNT(*) FROM order_line")) == 0


def test_a_negative_comp_amount_is_refused(engine):
    """A comp's amount is money like any other: negative is refused, and
    nothing is stored."""
    create_schema(engine)
    _seed_kitchen(engine)
    with pytest.raises(IntegrityError) as exc, session_factory(engine)() as session:
        clerk = session.scalar(select(User))
        order = Order(channel=OrderChannel.COUNTER, status=OrderStatus.RECEIVED, user=clerk)
        order.events = [OrderEvent(actor=clerk, comp_amount_cents=-1)]
        session.add(order)
        session.flush()
    assert "CHECK" in str(exc.value).upper()
    with session_factory(engine)() as session:
        assert session.scalar(text('SELECT COUNT(*) FROM "order"')) == 0
        assert session.scalar(text("SELECT COUNT(*) FROM order_event")) == 0