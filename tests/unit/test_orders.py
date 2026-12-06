"""Unit tests for order intake (change 3.1 -> src/app/services/orders.py;
order-lifecycle spec, design D1/D2/D4; tests first — Principle II).

These drive `src/app/services/orders.py::intake_order` and the `Order`/
`OrderLine` rows it writes against the rules the order-lifecycle delta
states for them:

* intake records an order in the `received` state with its channel
  (`whatsapp`, `uber_eats`, `counter` — D4, stored not inferred) and its
  submitting staff account, and every channel takes the same path;
* lines snapshot the recipe version and the unit price in force at intake
  (INV-3, INV-5): a later price change cannot rewrite a recorded line, and
  `line_total_cents` is the exact product of the snapshot price and the
  plate count (research R3);
* input rules — `channel` is one of the allowed set (a refusal names it),
  `lines` is non-empty, `plates` is a whole number >= 1, the dish exists and
  has a saved version, and the staff account exists;
* conformance #3 — every refusal writes nothing at all: no order, no lines,
  no events, not even the lines parsed before the refusal.

Interface these tests pin (RED until the service exists):

    intake_order(session, channel, lines, *, user_id) -> Order

`channel` is a channel value string (`"whatsapp"`) or an `OrderChannel`;
`lines` is a sequence of `{"recipe_id": int, "plates": int}` mappings. The
order carries `id`, `channel`, `status`, `user_id`, `created_at`; its lines
carry `recipe_version_id`, `plates`, `unit_price_cents`, `line_total_cents`.
The order lifecycle service grows in this module: 3.2 edits its lines, 3.3
moves its state, 3.4 cancels it, 3.5 comps it, 3.6 settles it; 4.1 mounts
the endpoints as thin adapters over these functions.
"""

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import build_engine, session_factory
from app.errors import NOT_FOUND, VALIDATION_ERROR, DomainError
from app.models import create_schema
from app.models.ingredient import Ingredient, IngredientPrice, IngredientStock
from app.models.order import Order, OrderChannel, OrderEvent, OrderLine, OrderStatus
from app.models.recipe import Recipe
from app.models.user import User, hash_password
from app.services.orders import intake_order
from app.services.recipes import save_version


@pytest.fixture()
def session(tmp_path) -> Session:
    """A session over a throwaway kitchen database with the full schema."""
    engine = build_engine(tmp_path / "kitchen.db")
    create_schema(engine)
    with session_factory(engine)() as session:
        yield session


@pytest.fixture()
def clerk(session) -> User:
    """The staff account every intake is attributed to (FR-003)."""
    user = User(login_name="clerk", display_name="Clerk", password_hash=hash_password("kitchen-demo-password"))
    session.add(user)
    session.commit()
    return user


def _dish(session: Session, name: str, selling_price_cents: int) -> Recipe:
    """A recipe with one version, priced at `selling_price_cents` per plate."""
    item = Ingredient(name=f"{name} flour", unit_of_measure="kg", min_stock_quantity=0)
    item.stock = IngredientStock(quantity=10_000_000)
    session.add(item)
    session.flush()
    session.add(IngredientPrice(ingredient_id=item.id, unit_cost_cents=60))
    recipe = Recipe(name=name)
    session.add(recipe)
    session.flush()
    save_version(
        session,
        recipe.id,
        plates_per_batch=10,
        selling_price_cents=selling_price_cents,
        lines=[{"ingredient_id": item.id, "quantity_per_batch": 100_000}],
    )
    session.commit()
    return recipe


def _assert_nothing_stored(session: Session) -> None:
    """Conformance #3: a refused intake leaves no trace in the order tables."""
    assert (session.scalar(select(func.count()).select_from(Order)) or 0) == 0
    assert (session.scalar(select(func.count()).select_from(OrderLine)) or 0) == 0
    assert (session.scalar(select(func.count()).select_from(OrderEvent)) or 0) == 0


class TestIntakeOrder:
    @pytest.mark.parametrize("channel", ["whatsapp", "uber_eats", "counter"])
    def test_records_an_order_in_received_with_its_channel_and_snapshot_lines(self, session, clerk, channel):
        crepe = _dish(session, "Crêpe Classique", 300)
        order = intake_order(
            session, channel, [{"recipe_id": crepe.id, "plates": 2}], user_id=clerk.id
        )
        assert order.id is not None
        assert order.channel is OrderChannel(channel)
        assert order.status is OrderStatus.RECEIVED  # D2: every order starts here
        assert order.user_id == clerk.id
        assert order.created_at is not None
        assert len(order.lines) == 1
        line = order.lines[0]
        assert line.recipe_version_id == crepe.current_version_id
        assert line.plates == 2
        assert line.unit_price_cents == 300
        assert line.line_total_cents == 600  # 2 plates x 3.00, exact integer money
        # No event on intake: the log records transitions (3.3), intake is not one.
        assert order.events == []

    def test_records_every_line_of_a_multi_dish_order(self, session, clerk):
        crepe = _dish(session, "Crêpe Classique", 300)
        waffle = _dish(session, "Waffle", 250)
        order = intake_order(
            session,
            "counter",
            [{"recipe_id": crepe.id, "plates": 2}, {"recipe_id": waffle.id, "plates": 1}],
            user_id=clerk.id,
        )
        assert len(order.lines) == 2
        assert [line.line_total_cents for line in order.lines] == [600, 250]

    def test_the_same_dish_twice_stays_two_lines(self, session, clerk):
        """An order is mutable work, not a receipt: the same version can
        legitimately appear twice — with different selections (5.1) — so
        intake merges nothing."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = intake_order(
            session,
            "whatsapp",
            [{"recipe_id": crepe.id, "plates": 1}, {"recipe_id": crepe.id, "plates": 1}],
            user_id=clerk.id,
        )
        assert len(order.lines) == 2
        assert {line.recipe_version_id for line in order.lines} == {crepe.current_version_id}

    def test_intake_pins_the_version_in_force_at_intake(self, session, clerk):
        crepe = _dish(session, "Crêpe Classique", 300)
        first_version_id = crepe.current_version_id
        ingredient_id = crepe.current_version.lines[0].ingredient_id
        save_version(
            session,
            crepe.id,
            plates_per_batch=10,
            selling_price_cents=450,
            lines=[{"ingredient_id": ingredient_id, "quantity_per_batch": 100_000}],
        )
        session.commit()
        order = intake_order(session, "counter", [{"recipe_id": crepe.id, "plates": 1}], user_id=clerk.id)
        line = order.lines[0]
        assert line.recipe_version_id == crepe.current_version_id != first_version_id
        assert line.unit_price_cents == 450

    def test_a_later_price_change_cannot_rewrite_an_intake_line(self, session, clerk):
        crepe = _dish(session, "Crêpe Classique", 300)
        ingredient_id = crepe.current_version.lines[0].ingredient_id
        order = intake_order(
            session, "whatsapp", [{"recipe_id": crepe.id, "plates": 2}], user_id=clerk.id
        )
        save_version(
            session,
            crepe.id,
            plates_per_batch=10,
            selling_price_cents=450,
            lines=[{"ingredient_id": ingredient_id, "quantity_per_batch": 100_000}],
        )
        session.commit()
        # INV-5: the recorded line keeps the snapshot taken at intake, and the
        # version stays pinned to the one in force then (INV-3).
        assert order.lines[0].unit_price_cents == 300
        assert order.lines[0].line_total_cents == 600
        assert order.lines[0].recipe_version_id != crepe.current_version_id


class TestIntakeRefusals:
    @pytest.mark.parametrize("channel", ["telegram", "WHATSAPP", "", None, 42])
    def test_refuses_an_unknown_channel_naming_the_allowed_set(self, session, clerk, channel):
        crepe = _dish(session, "Crêpe Classique", 300)
        with pytest.raises(DomainError) as exc:
            intake_order(session, channel, [{"recipe_id": crepe.id, "plates": 1}], user_id=clerk.id)
        assert exc.value.code == VALIDATION_ERROR
        message = str(exc.value)
        for allowed in ("whatsapp", "uber_eats", "counter"):
            assert allowed in message
        _assert_nothing_stored(session)

    @pytest.mark.parametrize("lines", [[], None, "crepe"])
    def test_refuses_an_empty_order(self, session, clerk, lines):
        with pytest.raises(DomainError) as exc:
            intake_order(session, "whatsapp", lines, user_id=clerk.id)
        assert exc.value.code == VALIDATION_ERROR
        _assert_nothing_stored(session)

    @pytest.mark.parametrize("plates", [0, -1, 1.5, True])
    def test_refuses_a_plate_count_below_one(self, session, clerk, plates):
        crepe = _dish(session, "Crêpe Classique", 300)
        with pytest.raises(DomainError) as exc:
            intake_order(session, "whatsapp", [{"recipe_id": crepe.id, "plates": plates}], user_id=clerk.id)
        assert exc.value.code == VALIDATION_ERROR
        assert "plates" in str(exc.value)
        _assert_nothing_stored(session)

    @pytest.mark.parametrize(
        "lines",
        [
            ["Crêpe Classique"],  # a line must be an object
            [{"plates": 2}],  # no recipe_id
            [{"recipe_id": 1}],  # no plates
        ],
    )
    def test_refuses_a_malformed_line(self, session, lines):
        with pytest.raises(DomainError) as exc:
            intake_order(session, "whatsapp", lines, user_id=1)
        assert exc.value.code == VALIDATION_ERROR
        _assert_nothing_stored(session)

    def test_refuses_an_unknown_dish(self, session, clerk):
        with pytest.raises(DomainError) as exc:
            intake_order(session, "whatsapp", [{"recipe_id": 9999, "plates": 1}], user_id=clerk.id)
        assert exc.value.code == NOT_FOUND
        _assert_nothing_stored(session)

    def test_refuses_a_dish_with_no_saved_version(self, session, clerk):
        """A dish nobody has costed has no price to snapshot; refusing beats
        inventing a charge (FR-014's spirit, and record_sale's rule)."""
        mystery = Recipe(name="Mystery Dish")
        session.add(mystery)
        session.commit()
        with pytest.raises(DomainError) as exc:
            intake_order(session, "whatsapp", [{"recipe_id": mystery.id, "plates": 1}], user_id=clerk.id)
        assert exc.value.code == NOT_FOUND
        assert "Mystery Dish" in str(exc.value)
        _assert_nothing_stored(session)

    def test_refuses_an_unknown_staff_account(self, session):
        crepe = _dish(session, "Crêpe Classique", 300)
        with pytest.raises(DomainError) as exc:
            intake_order(session, "whatsapp", [{"recipe_id": crepe.id, "plates": 1}], user_id=9999)
        assert exc.value.code == VALIDATION_ERROR
        _assert_nothing_stored(session)

    def test_refuses_the_whole_order_when_one_line_names_an_unknown_dish(self, session, clerk):
        """Every line is resolved before the first row is written: the good
        line leaves nothing behind when a later refusal follows."""
        crepe = _dish(session, "Crêpe Classique", 300)
        with pytest.raises(DomainError) as exc:
            intake_order(
                session,
                "whatsapp",
                [{"recipe_id": crepe.id, "plates": 2}, {"recipe_id": 9999, "plates": 1}],
                user_id=clerk.id,
            )
        assert exc.value.code == NOT_FOUND
        _assert_nothing_stored(session)