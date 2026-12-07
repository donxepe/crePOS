"""Unit tests for the order lifecycle service (changes 3.1 intake and 3.2
line edits -> src/app/services/orders.py; order-lifecycle spec, design
D1/D2/D4/D7; tests first — Principle II).

These drive `src/app/services/orders.py` against the rules the order-lifecycle
delta states for them:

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
  no events, not even the lines parsed before the refusal;
* edits (3.2, D7) — while the order is `received` or `accepted`, a dish line
  can be added, removed, or have its plate count changed; an added line
  snapshots the version in force at the moment it is added (INV-3, INV-5);
  adjusting changes only the plate count — the line keeps its price snapshot;
  an edit is not a transition, so no `OrderEvent` is appended; and once the
  order has left the window (`fired` onward, and `cancelled`), every edit is
  refused and the order is exactly as it was.
* transitions (3.3, D2) — an order moves one step at a time along
  `received → accepted → fired → ready → handed_off → paid → closed`, and
  each allowed step appends exactly one `OrderEvent` — actor, from→to,
  timestamp — in the same transaction as the state change; a skipped state,
  a backward move, a repeat of the current state, a move from the terminal
  `cancelled` or `closed`, a target that is not a state, an unknown order,
  and an unknown actor are all refused, leaving the order and its log
  exactly as they were; the move to `paid` is settlement's (3.6), so a
  transition refuses it as a target, as it refuses `cancelled`;
* cancellation (3.4) — an order that has not reached `handed_off` can be
  cancelled with a required reason, and the event records the reason and the
  actor; a clerk cancels only before the order is `fired`, at or after
  `fired` only a manager can, and at or after `handed_off` the order can no
  longer be cancelled — every refusal leaves the order and its log exactly
  as they were;
* comp (3.5, D5) — a manager compes one line or the whole order while the
  order is unpaid: the comp is an `OrderEvent` carrying the comped scope and
  amount, never a mutation of the line, and the charged total — the sum of
  line totals minus the sum of comp amounts — drops by the comped amount;
  comping is refused once the order is `paid` (and from `closed` and
  `cancelled`), by a clerk, without a reason, and on a scope already fully
  comped — every refusal leaves the order and its log exactly as they were;
* settlement (3.6, D1/D5) — the move to `paid` is settlement's operation:
  `settle_order` writes the `Sale` referencing the order, carrying the
  charged total — the sum of line totals minus the sum of comp amounts —
  and the payment method the channel settles with (`CASH`/`CARD`/`TRANSFER`
  for `whatsapp`/`counter`; `PLATFORM` for `uber_eats`, which names no
  method), moves the order to `paid`, and appends exactly one `OrderEvent`
  in the same transaction; only an order in `handed_off` can be settled,
  and every refusal — a missing or invalid method for the channel, an order
  not handed off, an order already settled or terminal — leaves the order,
  its log, and the Sale table exactly as they were;

Interface these tests pin (RED until the service exists):

    intake_order(session, channel, lines, *, user_id) -> Order
    add_order_line(session, order_id, recipe_id, plates) -> OrderLine
    adjust_order_line(session, order_id, order_line_id, plates) -> OrderLine
    remove_order_line(session, order_id, order_line_id) -> None
    transition_order(session, order_id, to_status, *, user_id) -> Order
    cancel_order(session, order_id, reason, *, user_id) -> Order
    comp_order(session, order_id, reason, *, user_id, order_line_id=None) -> OrderEvent
    settle_order(session, order_id, payment_method, *, user_id) -> Sale
    charged_total_cents(session, order) -> int

`channel` is a channel value string (`"whatsapp"`) or an `OrderChannel`;
`lines` is a sequence of `{"recipe_id": int, "plates": int}` mappings. The
order carries `id`, `channel`, `status`, `user_id`, `created_at`; its lines
carry `recipe_version_id`, `plates`, `unit_price_cents`, `line_total_cents`.
The order lifecycle service grows in this module: 3.3 moves its state, 3.4
cancels it, 3.5 comps it, 3.6 settles it; 4.1 mounts the endpoints as thin
adapters over these functions.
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
from app.models.sale import PaymentMethod, Sale
from app.models.user import User, UserRole, hash_password
from app.services.orders import (
    add_order_line,
    adjust_order_line,
    cancel_order,
    charged_total_cents,
    comp_order,
    intake_order,
    remove_order_line,
    settle_order,
    transition_order,
)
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


@pytest.fixture()
def manager(session) -> User:
    """A staff account with the manager role (D3): the gate for cancelling
    at or after `fired`, and for comping (3.4, 3.5)."""
    user = User(
        login_name="manager",
        display_name="Manager",
        password_hash=hash_password("kitchen-demo-password"),
        role=UserRole.MANAGER,
    )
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


# D7: the states an order can no longer be edited in — everything past the
# `received`/`accepted` window, plus the terminal `cancelled`.
FROZEN_STATES = [
    OrderStatus.FIRED,
    OrderStatus.READY,
    OrderStatus.HANDLED_OFF,
    OrderStatus.PAID,
    OrderStatus.CLOSED,
    OrderStatus.CANCELLED,
]


def _lines_of(session: Session, order: Order) -> list[OrderLine]:
    """The order's lines, read fresh — never a stale relationship cache."""
    return list(
        session.scalars(
            select(OrderLine).where(OrderLine.order_id == order.id).order_by(OrderLine.id)
        )
    )


def _events_of(session: Session, order: Order) -> list[OrderEvent]:
    """The order's events, read fresh — never a stale relationship cache."""
    return list(
        session.scalars(
            select(OrderEvent).where(OrderEvent.order_id == order.id).order_by(OrderEvent.id)
        )
    )


def _order_in_state(
    session: Session,
    clerk: User,
    state: OrderStatus,
    dishes: list[tuple[Recipe, int]],
    *,
    channel: str = "counter",
) -> Order:
    """An order with one line per `(dish, plates)` pair, moved to `state`.

    The state machine that moves orders along the forward path is 3.3; these
    tests need an order *in* a state, not the transition that got it there,
    so the state is set directly on the row. `channel` is the intake channel
    (D4): the settlement tests need orders in the channels that settle with
    different payment methods (3.6).
    """
    lines = [{"recipe_id": recipe.id, "plates": plates} for recipe, plates in dishes]
    order = intake_order(session, channel, lines, user_id=clerk.id)
    order.status = state
    session.commit()
    return order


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
        inventing a charge (FR-014's spirit, and the sales record's rule)."""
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


class TestEditOrderLines:
    """3.2 / D7: the edit window — `received` and `accepted`."""

    @pytest.mark.parametrize("state", [OrderStatus.RECEIVED, OrderStatus.ACCEPTED])
    def test_adjusts_a_line_and_the_line_total_follows(self, session, clerk, state):
        """The spec's scenario: a clerk changes the plate count of a line on
        an order in state `accepted` — the line is updated and the order's
        charged total reflects the change (INV-5: the snapshot price stays)."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, state, [(crepe, 2)])
        line = order.lines[0]
        adjust_order_line(session, order.id, line.id, 5)
        assert line.plates == 5
        assert line.unit_price_cents == 300  # the intake snapshot is never rewritten
        assert line.line_total_cents == 1500  # 5 plates x 3.00, exact
        # An edit is not a transition: the event log stays empty (3.3).
        assert order.events == []

    def test_adds_a_line_snapshotted_at_the_version_in_force_when_it_is_added(self, session, clerk):
        crepe = _dish(session, "Crêpe Classique", 300)
        ingredient_id = crepe.current_version.lines[0].ingredient_id
        order = _order_in_state(session, clerk, OrderStatus.RECEIVED, [(crepe, 1)])
        # The dish is re-costed after intake; the added line takes the price
        # in force at the moment it is added (INV-5), the intake line keeps its own.
        save_version(
            session,
            crepe.id,
            plates_per_batch=10,
            selling_price_cents=450,
            lines=[{"ingredient_id": ingredient_id, "quantity_per_batch": 100_000}],
        )
        session.commit()
        added = add_order_line(session, order.id, crepe.id, 2)
        assert added.recipe_version_id == crepe.current_version_id
        assert added.unit_price_cents == 450
        assert added.line_total_cents == 900
        lines = _lines_of(session, order)
        assert [line.unit_price_cents for line in lines] == [300, 450]
        assert [line.line_total_cents for line in lines] == [300, 900]

    def test_removes_a_line_and_leaves_the_rest_untouched(self, session, clerk):
        crepe = _dish(session, "Crêpe Classique", 300)
        waffle = _dish(session, "Waffle", 250)
        order = _order_in_state(session, clerk, OrderStatus.ACCEPTED, [(crepe, 2), (waffle, 1)])
        removed_id = order.lines[0].id
        remove_order_line(session, order.id, removed_id)
        remaining = _lines_of(session, order)
        assert [line.recipe_version_id for line in remaining] == [waffle.current_version_id]
        assert remaining[0].line_total_cents == 250
        assert session.get(OrderLine, removed_id) is None

    def test_removing_the_last_line_leaves_an_empty_open_order_that_is_still_editable(self, session, clerk):
        """An open order is work in progress: the empty-order rule is intake's
        (3.1), so removing the last line leaves the order open — and still
        editable."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.RECEIVED, [(crepe, 1)])
        remove_order_line(session, order.id, order.lines[0].id)
        assert _lines_of(session, order) == []
        added = add_order_line(session, order.id, crepe.id, 2)
        assert added.line_total_cents == 600


class TestEditOrderLineRefusals:
    """3.2: every refusal leaves the order exactly as it was (conformance #3)."""

    @pytest.mark.parametrize("state", FROZEN_STATES)
    def test_refuses_to_adjust_a_line_once_the_order_has_left_the_edit_window(self, session, clerk, state):
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, state, [(crepe, 2)])
        line_id = order.lines[0].id
        with pytest.raises(DomainError) as exc:
            adjust_order_line(session, order.id, line_id, 5)
        assert exc.value.code == VALIDATION_ERROR
        line = session.get(OrderLine, line_id)
        assert (line.plates, line.unit_price_cents, line.line_total_cents) == (2, 300, 600)

    @pytest.mark.parametrize("state", FROZEN_STATES)
    def test_refuses_to_add_a_line_once_the_order_has_left_the_edit_window(self, session, clerk, state):
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, state, [(crepe, 1)])
        with pytest.raises(DomainError) as exc:
            add_order_line(session, order.id, crepe.id, 1)
        assert exc.value.code == VALIDATION_ERROR
        assert len(_lines_of(session, order)) == 1

    @pytest.mark.parametrize("state", FROZEN_STATES)
    def test_refuses_to_remove_a_line_once_the_order_has_left_the_edit_window(self, session, clerk, state):
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, state, [(crepe, 1)])
        line_id = order.lines[0].id
        with pytest.raises(DomainError) as exc:
            remove_order_line(session, order.id, line_id)
        assert exc.value.code == VALIDATION_ERROR
        assert len(_lines_of(session, order)) == 1
        assert session.get(OrderLine, line_id) is not None

    def test_refuses_to_add_a_line_to_an_order_that_does_not_exist(self, session, clerk):
        crepe = _dish(session, "Crêpe Classique", 300)
        with pytest.raises(DomainError) as exc:
            add_order_line(session, 9999, crepe.id, 1)
        assert exc.value.code == NOT_FOUND

    def test_refuses_to_adjust_a_line_of_an_order_that_does_not_exist(self, session, clerk):
        # No order and no line exist: the guard refuses before either is read.
        with pytest.raises(DomainError) as exc:
            adjust_order_line(session, 9999, 1, 2)
        assert exc.value.code == NOT_FOUND

    def test_refuses_to_remove_a_line_of_an_order_that_does_not_exist(self, session, clerk):
        with pytest.raises(DomainError) as exc:
            remove_order_line(session, 9999, 1)
        assert exc.value.code == NOT_FOUND

    def test_refuses_to_remove_a_line_that_is_not_on_this_order(self, session, clerk):
        crepe = _dish(session, "Crêpe Classique", 300)
        first = _order_in_state(session, clerk, OrderStatus.RECEIVED, [(crepe, 1)])
        second = _order_in_state(session, clerk, OrderStatus.RECEIVED, [(crepe, 1)])
        foreign_line_id = first.lines[0].id
        with pytest.raises(DomainError) as exc:
            remove_order_line(session, second.id, foreign_line_id)
        assert exc.value.code == NOT_FOUND
        assert session.get(OrderLine, foreign_line_id) is not None  # untouched

    def test_refuses_to_adjust_a_line_that_is_not_on_this_order(self, session, clerk):
        crepe = _dish(session, "Crêpe Classique", 300)
        first = _order_in_state(session, clerk, OrderStatus.RECEIVED, [(crepe, 1)])
        second = _order_in_state(session, clerk, OrderStatus.RECEIVED, [(crepe, 1)])
        foreign_line_id = first.lines[0].id
        with pytest.raises(DomainError) as exc:
            adjust_order_line(session, second.id, foreign_line_id, 5)
        assert exc.value.code == NOT_FOUND
        assert session.get(OrderLine, foreign_line_id).plates == 1

    @pytest.mark.parametrize("plates", [0, -1, 1.5, True])
    def test_refuses_a_plate_count_below_one_on_adjust(self, session, clerk, plates):
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.RECEIVED, [(crepe, 2)])
        line_id = order.lines[0].id
        with pytest.raises(DomainError) as exc:
            adjust_order_line(session, order.id, line_id, plates)
        assert exc.value.code == VALIDATION_ERROR
        assert "plates" in str(exc.value)
        assert session.get(OrderLine, line_id).plates == 2  # unchanged

    @pytest.mark.parametrize("plates", [0, -1, 1.5, True])
    def test_refuses_a_plate_count_below_one_on_add(self, session, clerk, plates):
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.RECEIVED, [(crepe, 1)])
        with pytest.raises(DomainError) as exc:
            add_order_line(session, order.id, crepe.id, plates)
        assert exc.value.code == VALIDATION_ERROR
        assert len(_lines_of(session, order)) == 1  # nothing written

    def test_refuses_an_add_naming_an_unknown_dish(self, session, clerk):
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.RECEIVED, [(crepe, 1)])
        with pytest.raises(DomainError) as exc:
            add_order_line(session, order.id, 9999, 1)
        assert exc.value.code == NOT_FOUND
        assert len(_lines_of(session, order)) == 1  # nothing written

    def test_refuses_an_add_of_a_dish_with_no_saved_version(self, session, clerk):
        mystery = Recipe(name="Mystery Dish")
        session.add(mystery)
        session.commit()
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.RECEIVED, [(crepe, 1)])
        with pytest.raises(DomainError) as exc:
            add_order_line(session, order.id, mystery.id, 1)
        assert exc.value.code == NOT_FOUND
        assert "Mystery Dish" in str(exc.value)
        assert len(_lines_of(session, order)) == 1  # nothing written


class TestTransitionOrder:
    """3.3 / D2: the allowed forward path — one `OrderEvent` per transition."""

    @pytest.mark.parametrize(
        ("state", "target"),
        [
            (OrderStatus.RECEIVED, OrderStatus.ACCEPTED),
            (OrderStatus.ACCEPTED, OrderStatus.FIRED),
            (OrderStatus.FIRED, OrderStatus.READY),
            (OrderStatus.READY, OrderStatus.HANDLED_OFF),
            (OrderStatus.PAID, OrderStatus.CLOSED),
        ],
    )
    def test_each_allowed_step_moves_the_order_and_appends_one_event(self, session, clerk, state, target):
        """The spec's forward scenario: an order in `accepted` moved to
        `fired` — the system records the transition and the order is in
        `fired`; every transition step of the path takes the same shape —
        the move to `paid` is settlement's (3.6), tested with it."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, state, [(crepe, 2)])
        transition_order(session, order.id, target, user_id=clerk.id)
        assert order.status == target
        assert len(_events_of(session, order)) == 1
        event = _events_of(session, order)[0]
        assert (event.from_status, event.to_status) == (state, target)
        assert event.actor_id == clerk.id
        assert event.reason is None  # a forward transition carries no reason
        assert event.comp_order_line_id is None  # a transition is not a comp
        assert event.comp_amount_cents is None
        assert event.created_at is not None

    def test_a_full_walk_of_the_path_records_every_transition_in_order(self, session, clerk):
        """The log is the audit trail behind `Order.status` (D2): walking
        the whole path appends one event per step, in order, and rewrites
        nothing — the append-only pattern `StockMovement` established. The
        move to `paid` is settlement's (3.6): it appends its event in the
        same transaction as the Sale, so the walk settles there."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = intake_order(
            session, "counter", [{"recipe_id": crepe.id, "plates": 1}], user_id=clerk.id
        )
        for target in [
            OrderStatus.ACCEPTED,
            OrderStatus.FIRED,
            OrderStatus.READY,
            OrderStatus.HANDLED_OFF,
        ]:
            transition_order(session, order.id, target, user_id=clerk.id)
        settle_order(session, order.id, "CASH", user_id=clerk.id)
        transition_order(session, order.id, OrderStatus.CLOSED, user_id=clerk.id)
        assert order.status == OrderStatus.CLOSED
        events = _events_of(session, order)
        assert [(event.from_status, event.to_status) for event in events] == [
            (OrderStatus.RECEIVED, OrderStatus.ACCEPTED),
            (OrderStatus.ACCEPTED, OrderStatus.FIRED),
            (OrderStatus.FIRED, OrderStatus.READY),
            (OrderStatus.READY, OrderStatus.HANDLED_OFF),
            (OrderStatus.HANDLED_OFF, OrderStatus.PAID),
            (OrderStatus.PAID, OrderStatus.CLOSED),
        ]
        assert [event.id for event in events] == sorted(event.id for event in events)

    def test_accepts_the_target_state_as_its_spec_name(self, session, clerk):
        """The state arrives as its spec name — the string the API will
        carry (4.1) — exactly as the channel does at intake (D4)."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.ACCEPTED, [(crepe, 1)])
        transition_order(session, order.id, "fired", user_id=clerk.id)
        assert order.status == OrderStatus.FIRED
        assert _events_of(session, order)[0].to_status == OrderStatus.FIRED


class TestTransitionRefusals:
    """3.3: a move is allowed only when it is the one step the path allows;
    every refusal leaves the order and its event log exactly as they were
    (conformance #3)."""

    @pytest.mark.parametrize(
        ("state", "target"),
        [
            (OrderStatus.RECEIVED, OrderStatus.FIRED),
            (OrderStatus.RECEIVED, OrderStatus.PAID),  # the spec's skip scenario
            (OrderStatus.RECEIVED, OrderStatus.CLOSED),
            (OrderStatus.ACCEPTED, OrderStatus.READY),
            (OrderStatus.ACCEPTED, OrderStatus.PAID),
            (OrderStatus.FIRED, OrderStatus.PAID),
            (OrderStatus.READY, OrderStatus.CLOSED),
        ],
    )
    def test_refuses_a_skipped_state(self, session, clerk, state, target):
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, state, [(crepe, 1)])
        with pytest.raises(DomainError) as exc:
            transition_order(session, order.id, target, user_id=clerk.id)
        assert exc.value.code == VALIDATION_ERROR
        assert order.status == state  # the order stays put
        assert len(_events_of(session, order)) == 0  # nothing appended

    @pytest.mark.parametrize(
        ("state", "target"),
        [
            (OrderStatus.FIRED, OrderStatus.ACCEPTED),
            (OrderStatus.READY, OrderStatus.FIRED),
            (OrderStatus.PAID, OrderStatus.HANDLED_OFF),
        ],
    )
    def test_refuses_a_backward_transition(self, session, clerk, state, target):
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, state, [(crepe, 1)])
        with pytest.raises(DomainError) as exc:
            transition_order(session, order.id, target, user_id=clerk.id)
        assert exc.value.code == VALIDATION_ERROR
        assert order.status == state
        assert len(_events_of(session, order)) == 0

    def test_refuses_moving_an_order_to_the_state_it_is_already_in(self, session, clerk):
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.ACCEPTED, [(crepe, 1)])
        with pytest.raises(DomainError) as exc:
            transition_order(session, order.id, OrderStatus.ACCEPTED, user_id=clerk.id)
        assert exc.value.code == VALIDATION_ERROR
        assert order.status == OrderStatus.ACCEPTED
        assert len(_events_of(session, order)) == 0

    @pytest.mark.parametrize(
        "target", [OrderStatus.ACCEPTED, OrderStatus.FIRED, OrderStatus.PAID, OrderStatus.CLOSED]
    )
    def test_refuses_any_transition_from_cancelled(self, session, clerk, target):
        """`cancelled` is terminal (D2): no transition moves it further —
        cancelling happens before the state is reached, as 3.4's operation."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.CANCELLED, [(crepe, 1)])
        with pytest.raises(DomainError) as exc:
            transition_order(session, order.id, target, user_id=clerk.id)
        assert exc.value.code == VALIDATION_ERROR
        assert order.status == OrderStatus.CANCELLED
        assert len(_events_of(session, order)) == 0

    @pytest.mark.parametrize("target", [OrderStatus.ACCEPTED, OrderStatus.FIRED, OrderStatus.PAID])
    def test_refuses_any_transition_from_closed(self, session, clerk, target):
        """`closed` ends the path: the order is done."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.CLOSED, [(crepe, 1)])
        with pytest.raises(DomainError) as exc:
            transition_order(session, order.id, target, user_id=clerk.id)
        assert exc.value.code == VALIDATION_ERROR
        assert order.status == OrderStatus.CLOSED
        assert len(_events_of(session, order)) == 0

    def test_refuses_cancelling_through_a_transition(self, session, clerk):
        """Cancellation is not a transition: it is 3.4's operation, and it
        carries the reason, the actor, and the permission gate a forward
        transition does not."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.ACCEPTED, [(crepe, 1)])
        with pytest.raises(DomainError) as exc:
            transition_order(session, order.id, OrderStatus.CANCELLED, user_id=clerk.id)
        assert exc.value.code == VALIDATION_ERROR
        assert order.status == OrderStatus.ACCEPTED
        assert len(_events_of(session, order)) == 0

    def test_refuses_moving_to_paid_through_a_transition(self, session, clerk):
        """The move to `paid` is not a transition: it is 3.6's settlement,
        which carries the payment method and writes the charged amount as the
        order's `Sale` — so a transition refuses it as a target, as it
        refuses `cancelled`."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.HANDLED_OFF, [(crepe, 1)])
        with pytest.raises(DomainError) as exc:
            transition_order(session, order.id, OrderStatus.PAID, user_id=clerk.id)
        assert exc.value.code == VALIDATION_ERROR
        assert order.status == OrderStatus.HANDLED_OFF  # the order stays put
        assert len(_events_of(session, order)) == 0  # nothing appended

    @pytest.mark.parametrize("target", ["telegram", "PAID", "", None, 42])
    def test_refuses_a_target_that_is_not_a_state(self, session, clerk, target):
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.RECEIVED, [(crepe, 1)])
        with pytest.raises(DomainError) as exc:
            transition_order(session, order.id, target, user_id=clerk.id)
        assert exc.value.code == VALIDATION_ERROR
        assert "received" in str(exc.value)  # the refusal names the states
        assert order.status == OrderStatus.RECEIVED
        assert len(_events_of(session, order)) == 0

    def test_refuses_a_transition_of_an_order_that_does_not_exist(self, session, clerk):
        with pytest.raises(DomainError) as exc:
            transition_order(session, 9999, OrderStatus.FIRED, user_id=clerk.id)
        assert exc.value.code == NOT_FOUND

    def test_refuses_a_transition_by_an_unknown_actor(self, session, clerk):
        """The event records its actor (D2): an unknown account is refused
        before any row is written (FR-003's rule, onto the transition)."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.RECEIVED, [(crepe, 1)])
        with pytest.raises(DomainError) as exc:
            transition_order(session, order.id, OrderStatus.ACCEPTED, user_id=9999)
        assert exc.value.code == VALIDATION_ERROR
        assert order.status == OrderStatus.RECEIVED
        assert len(_events_of(session, order)) == 0


class TestCancelOrder:
    """3.4: cancellation is an explicit, auditable operation — the reason and
    the actor are recorded in an `OrderEvent` in the same transaction as the
    state change, and the permission gate is the actor's role (D3)."""

    @pytest.mark.parametrize("state", [OrderStatus.RECEIVED, OrderStatus.ACCEPTED])
    def test_a_clerk_cancels_before_firing(self, session, clerk, state):
        """The spec's first scenario: a clerk cancels an order in `accepted`
        with a reason — the order moves to `cancelled` and the event records
        the reason and the actor."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, state, [(crepe, 2)])
        cancel_order(session, order.id, "customer changed their mind", user_id=clerk.id)
        assert order.status == OrderStatus.CANCELLED
        events = _events_of(session, order)
        assert len(events) == 1
        event = events[0]
        assert (event.from_status, event.to_status) == (state, OrderStatus.CANCELLED)
        assert event.actor_id == clerk.id
        assert event.reason == "customer changed their mind"
        assert event.comp_order_line_id is None  # a cancellation is not a comp
        assert event.comp_amount_cents is None
        assert event.created_at is not None

    @pytest.mark.parametrize("state", [OrderStatus.FIRED, OrderStatus.READY])
    def test_a_manager_cancels_at_or_after_firing(self, session, clerk, manager, state):
        """The spec's manager scenario: a manager cancels an order in `fired`
        with a reason — the event records the manager as the actor."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, state, [(crepe, 2)])
        cancel_order(session, order.id, "  kitchen error  ", user_id=manager.id)
        assert order.status == OrderStatus.CANCELLED
        event = _events_of(session, order)[0]
        assert (event.from_status, event.to_status) == (state, OrderStatus.CANCELLED)
        assert event.actor_id == manager.id
        # the reason is stored as given, without surrounding whitespace
        assert event.reason == "kitchen error"

    @pytest.mark.parametrize("state", [OrderStatus.RECEIVED, OrderStatus.ACCEPTED])
    def test_a_manager_can_also_cancel_before_firing(self, session, manager, state):
        """The spec gates `at or after fired` on the manager role; before
        firing, a manager cancels exactly as a clerk does."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, manager, state, [(crepe, 1)])
        cancel_order(session, order.id, "customer changed their mind", user_id=manager.id)
        assert order.status == OrderStatus.CANCELLED

    def test_cancelling_keeps_the_order_lines(self, session, clerk):
        """Cancelling is a state change, not a deletion: the lines stay as
        the record of what was cancelled — and `cancelled` is frozen for
        edits, as D7's window already says."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.ACCEPTED, [(crepe, 2)])
        cancel_order(session, order.id, "customer changed their mind", user_id=clerk.id)
        lines = _lines_of(session, order)
        assert len(lines) == 1
        assert lines[0].plates == 2


class TestCancelRefusals:
    """3.4: every permission boundary, and the missing reason; every refusal
    leaves the order and its event log exactly as they were (conformance #3)."""

    @pytest.mark.parametrize("state", [OrderStatus.FIRED, OrderStatus.READY])
    def test_a_clerk_cannot_cancel_at_or_after_firing(self, session, clerk, state):
        """The spec's refusal scenario: a clerk cancels an order in `fired` —
        refused, and the order stays in `fired`."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, state, [(crepe, 1)])
        with pytest.raises(DomainError) as exc:
            cancel_order(session, order.id, "customer changed their mind", user_id=clerk.id)
        assert exc.value.code == VALIDATION_ERROR
        assert order.status == state  # the order stays put
        assert len(_events_of(session, order)) == 0  # nothing appended

    @pytest.mark.parametrize("actor", ["clerk", "manager"])
    @pytest.mark.parametrize("state", [OrderStatus.HANDLED_OFF, OrderStatus.PAID, OrderStatus.CLOSED])
    def test_cancellation_is_refused_at_or_after_handed_off(self, session, clerk, manager, actor, state):
        """The spec: an order that has reached `handed_off` can no longer be
        cancelled — for either role, the order is the customer's."""
        actor_user = clerk if actor == "clerk" else manager
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, state, [(crepe, 1)])
        with pytest.raises(DomainError) as exc:
            cancel_order(session, order.id, "customer changed their mind", user_id=actor_user.id)
        assert exc.value.code == VALIDATION_ERROR
        assert order.status == state
        assert len(_events_of(session, order)) == 0

    def test_cancelling_an_already_cancelled_order_is_refused(self, session, clerk, manager):
        """`cancelled` is terminal (D2): it cannot be cancelled again — not
        even by a manager."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.CANCELLED, [(crepe, 1)])
        with pytest.raises(DomainError) as exc:
            cancel_order(session, order.id, "duplicate intake", user_id=manager.id)
        assert exc.value.code == VALIDATION_ERROR
        assert order.status == OrderStatus.CANCELLED
        assert len(_events_of(session, order)) == 0

    @pytest.mark.parametrize("reason", [None, "", "   ", 42])
    def test_a_cancellation_without_a_reason_is_refused(self, session, clerk, reason):
        """The spec's refusal scenario: a cancellation submitted without a
        reason — refused, and the order's state is unchanged."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.ACCEPTED, [(crepe, 1)])
        with pytest.raises(DomainError) as exc:
            cancel_order(session, order.id, reason, user_id=clerk.id)
        assert exc.value.code == VALIDATION_ERROR
        assert order.status == OrderStatus.ACCEPTED
        assert len(_events_of(session, order)) == 0

    def test_refuses_a_cancellation_of_an_order_that_does_not_exist(self, session, clerk):
        with pytest.raises(DomainError) as exc:
            cancel_order(session, 9999, "customer changed their mind", user_id=clerk.id)
        assert exc.value.code == NOT_FOUND

    def test_refuses_a_cancellation_by_an_unknown_actor(self, session, clerk):
        """The event records its actor (D2): an unknown account is refused
        before any row is written (FR-003's rule, onto the cancellation)."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.ACCEPTED, [(crepe, 1)])
        with pytest.raises(DomainError) as exc:
            cancel_order(session, order.id, "customer changed their mind", user_id=9999)
        assert exc.value.code == VALIDATION_ERROR
        assert order.status == OrderStatus.ACCEPTED
        assert len(_events_of(session, order)) == 0


class TestCompOrder:
    """3.5 / D5: a comp is an `OrderEvent` carrying the comped scope and
    amount — never a mutation of the line — and the charged total is the sum
    of line totals minus the sum of comp amounts."""

    @pytest.mark.parametrize(
        "state",
        [
            OrderStatus.RECEIVED,
            OrderStatus.ACCEPTED,
            OrderStatus.FIRED,
            OrderStatus.READY,
            OrderStatus.HANDLED_OFF,
        ],
    )
    def test_a_manager_comps_a_line_while_the_order_is_unpaid(self, session, clerk, manager, state):
        """The spec's first scenario: a manager comps one order line with a
        reason while the order is unpaid — that line's charged amount becomes
        zero, the order's total decreases, and the event records the reason
        and the actor."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, state, [(crepe, 2)])
        line = _lines_of(session, order)[0]
        event = comp_order(
            session, order.id, "the kitchen forgot the crêpe", user_id=manager.id, order_line_id=line.id
        )
        assert event.comp_order_line_id == line.id  # the scope is the line
        assert event.comp_amount_cents == 600  # the line's whole charge (300 × 2)
        assert event.reason == "the kitchen forgot the crêpe"
        assert event.actor_id == manager.id
        assert event.from_status is None  # a comp is not a transition
        assert event.to_status is None
        assert event.created_at is not None
        # the line keeps its snapshot — a comp never rewrites it (D5, INV-5)
        assert line.line_total_cents == 600
        assert order.status == state  # comping does not move the order
        assert len(_events_of(session, order)) == 1  # exactly one event, the comp
        assert charged_total_cents(session, order) == 0  # the charge dropped by the comped amount

    def test_a_manager_comps_the_whole_order(self, session, clerk, manager):
        """Comping the whole order: the event carries no line — the scope is
        the order — and the whole remaining charge."""
        crepe = _dish(session, "Crêpe Classique", 300)
        tart = _dish(session, "Tarte au Citron", 450)
        order = _order_in_state(session, clerk, OrderStatus.FIRED, [(crepe, 2), (tart, 1)])
        event = comp_order(session, order.id, "the owner is eating here", user_id=manager.id)
        assert event.comp_order_line_id is None  # the scope is the whole order
        assert event.comp_amount_cents == 1050  # 600 + 450
        assert event.reason == "the owner is eating here"
        assert event.actor_id == manager.id
        assert order.status == OrderStatus.FIRED
        assert charged_total_cents(session, order) == 0

    def test_a_whole_order_comp_covers_the_charge_left_after_a_line_comp(self, session, clerk, manager):
        """The comps subtract: comping a line first, then the whole order,
        records only the remaining charge — the charged total lands on zero,
        never below."""
        crepe = _dish(session, "Crêpe Classique", 300)
        tart = _dish(session, "Tarte au Citron", 450)
        order = _order_in_state(session, clerk, OrderStatus.FIRED, [(crepe, 2), (tart, 1)])
        comp_order(
            session,
            order.id,
            "the crêpe was wrong",
            user_id=manager.id,
            order_line_id=_lines_of(session, order)[0].id,
        )
        event = comp_order(session, order.id, "and the rest is on the house", user_id=manager.id)
        assert event.comp_amount_cents == 450  # only the tarte's charge is left
        assert charged_total_cents(session, order) == 0

    def test_the_charged_total_is_the_line_totals_minus_the_comp_amounts(self, session, clerk, manager):
        """The D5 formula, pinned directly: the sum of line totals minus the
        sum of comp amounts, computed fresh from the log."""
        crepe = _dish(session, "Crêpe Classique", 300)
        tart = _dish(session, "Tarte au Citron", 450)
        order = _order_in_state(session, clerk, OrderStatus.ACCEPTED, [(crepe, 2), (tart, 1)])
        assert charged_total_cents(session, order) == 1050
        comp_order(
            session,
            order.id,
            "one crêpe is on the house",
            user_id=manager.id,
            order_line_id=_lines_of(session, order)[0].id,
        )
        assert charged_total_cents(session, order) == 450

    def test_a_comped_line_is_frozen_against_the_edit_window(self, session, clerk, manager):
        """A comp is the audit record of the charge that was zeroed: the line
        it refers to can be neither adjusted nor removed afterwards — the
        order keeps its state and the log keeps the comp (D5, D7)."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.RECEIVED, [(crepe, 2)])
        line = _lines_of(session, order)[0]
        comp_order(session, order.id, "on the house", user_id=manager.id, order_line_id=line.id)
        with pytest.raises(DomainError) as exc:
            adjust_order_line(session, order.id, line.id, 1)
        assert exc.value.code == VALIDATION_ERROR
        with pytest.raises(DomainError) as exc:
            remove_order_line(session, order.id, line.id)
        assert exc.value.code == VALIDATION_ERROR
        assert line.plates == 2  # unchanged
        assert len(_lines_of(session, order)) == 1  # still there
        assert order.status == OrderStatus.RECEIVED

    def test_a_whole_order_comp_freezes_every_line_against_edits(self, session, clerk, manager):
        """The whole-order comp refers to every line's charge: none of them
        can be adjusted or removed afterwards."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.RECEIVED, [(crepe, 2)])
        line = _lines_of(session, order)[0]
        comp_order(session, order.id, "on the house", user_id=manager.id)
        with pytest.raises(DomainError) as exc:
            adjust_order_line(session, order.id, line.id, 1)
        assert exc.value.code == VALIDATION_ERROR
        assert line.plates == 2


class TestCompRefusals:
    """3.5: comping is manager-gated and unpaid-only; every refusal leaves
    the order and its event log exactly as they were (conformance #3)."""

    def test_a_comp_after_payment_is_refused(self, session, clerk, manager):
        """The spec's refusal scenario: a comp submitted for an order already
        in state `paid` — refused, and the charged amount is unchanged."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.PAID, [(crepe, 2)])
        with pytest.raises(DomainError) as exc:
            comp_order(session, order.id, "too late", user_id=manager.id)
        assert exc.value.code == VALIDATION_ERROR
        assert order.status == OrderStatus.PAID
        assert len(_events_of(session, order)) == 0
        assert charged_total_cents(session, order) == 600  # unchanged

    @pytest.mark.parametrize("state", [OrderStatus.CLOSED, OrderStatus.CANCELLED])
    def test_a_comp_is_refused_once_the_order_is_settled_or_terminal(self, session, clerk, manager, state):
        """`closed` is settled at payment and `cancelled` is terminal (D2):
        neither has an unpaid charge left to comp."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, state, [(crepe, 2)])
        with pytest.raises(DomainError) as exc:
            comp_order(session, order.id, "on the house", user_id=manager.id)
        assert exc.value.code == VALIDATION_ERROR
        assert order.status == state
        assert len(_events_of(session, order)) == 0

    def test_a_clerk_cannot_comp(self, session, clerk, manager):
        """Comping is a manager operation (D3): a clerk is refused, and the
        order is untouched."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.FIRED, [(crepe, 1)])
        with pytest.raises(DomainError) as exc:
            comp_order(session, order.id, "on the house", user_id=clerk.id)
        assert exc.value.code == VALIDATION_ERROR
        assert "manager" in str(exc.value)  # the refusal names the gate
        assert order.status == OrderStatus.FIRED
        assert len(_events_of(session, order)) == 0

    @pytest.mark.parametrize("reason", [None, "", "   ", 42])
    def test_a_comp_without_a_reason_is_refused(self, session, clerk, manager, reason):
        """The reason is required (as for a cancellation, 3.4): refused, and
        the order is untouched."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.RECEIVED, [(crepe, 1)])
        with pytest.raises(DomainError) as exc:
            comp_order(session, order.id, reason, user_id=manager.id)
        assert exc.value.code == VALIDATION_ERROR
        assert order.status == OrderStatus.RECEIVED
        assert len(_events_of(session, order)) == 0

    def test_refuses_a_comp_of_an_order_that_does_not_exist(self, session, manager):
        with pytest.raises(DomainError) as exc:
            comp_order(session, 9999, "on the house", user_id=manager.id)
        assert exc.value.code == NOT_FOUND

    def test_refuses_a_comp_by_an_unknown_actor(self, session, clerk, manager):
        """The event records its actor (D2): an unknown account is refused
        before any row is written (FR-003's rule, onto the comp)."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.FIRED, [(crepe, 1)])
        with pytest.raises(DomainError) as exc:
            comp_order(session, order.id, "on the house", user_id=9999)
        assert exc.value.code == VALIDATION_ERROR
        assert order.status == OrderStatus.FIRED
        assert len(_events_of(session, order)) == 0

    def test_refuses_comping_a_line_that_is_not_a_line_of_the_order(self, session, clerk, manager):
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.FIRED, [(crepe, 1)])
        other = _order_in_state(session, clerk, OrderStatus.FIRED, [(crepe, 1)])
        foreign_line = _lines_of(session, other)[0]
        with pytest.raises(DomainError) as exc:
            comp_order(
                session, order.id, "on the house", user_id=manager.id, order_line_id=foreign_line.id
            )
        assert exc.value.code == NOT_FOUND
        assert len(_events_of(session, order)) == 0

    def test_a_line_that_is_already_comped_cannot_be_comped_again(self, session, clerk, manager):
        """The comp amount is the line's un-comped remainder: a second comp
        on the same line is refused, and the log keeps exactly one comp."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.FIRED, [(crepe, 2)])
        line = _lines_of(session, order)[0]
        comp_order(session, order.id, "on the house", user_id=manager.id, order_line_id=line.id)
        with pytest.raises(DomainError) as exc:
            comp_order(
                session, order.id, "and another one", user_id=manager.id, order_line_id=line.id
            )
        assert exc.value.code == VALIDATION_ERROR
        assert len(_events_of(session, order)) == 1  # still exactly one comp
        assert charged_total_cents(session, order) == 0

    def test_an_already_fully_comped_order_cannot_be_comped_again(self, session, clerk, manager):
        """Once the charged total is zero there is no charge left to comp —
        neither the whole order nor any single line, so the charged total can
        never go negative."""
        crepe = _dish(session, "Crêpe Classique", 300)
        tart = _dish(session, "Tarte au Citron", 450)
        order = _order_in_state(session, clerk, OrderStatus.FIRED, [(crepe, 2), (tart, 1)])
        comp_order(session, order.id, "the whole order is on the house", user_id=manager.id)
        with pytest.raises(DomainError) as exc:
            comp_order(session, order.id, "and more", user_id=manager.id)
        assert exc.value.code == VALIDATION_ERROR
        with pytest.raises(DomainError) as exc:
            comp_order(
                session,
                order.id,
                "and more",
                user_id=manager.id,
                order_line_id=_lines_of(session, order)[0].id,
            )
        assert exc.value.code == VALIDATION_ERROR
        assert len(_events_of(session, order)) == 1  # still exactly one comp
        assert charged_total_cents(session, order) == 0


class TestSettleOrder:
    """3.6 / D1, D5: settlement is the operation that moves an order to
    `paid` — it writes the `Sale` referencing the order, carrying the charged
    total and the method the channel settles with, and moves the order and
    appends exactly one `OrderEvent` in the same transaction."""

    @pytest.mark.parametrize("channel", ["whatsapp", "counter"])
    @pytest.mark.parametrize("method", ["CASH", "CARD", "TRANSFER"])
    def test_a_whatsapp_or_counter_order_settles_with_its_method(self, session, clerk, channel, method):
        """The spec's first scenario: a `whatsapp` order moves to `paid` with
        payment method `CASH` — the system stores a settlement referencing the
        order with its amount and method. Every method the channel settles
        with takes the same shape."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(
            session, clerk, OrderStatus.HANDLED_OFF, [(crepe, 2)], channel=channel
        )
        sale = settle_order(session, order.id, method, user_id=clerk.id)
        assert order.status == OrderStatus.PAID
        assert sale.order_id == order.id  # the settlement references the order (D1)
        assert sale.payment_method is PaymentMethod[method]
        assert sale.total_cents == 600  # 300 × 2, the charged total (D5)
        assert sale.user_id == clerk.id
        assert sale.lines == []  # the order's lines are the record of the dishes (D1)
        events = _events_of(session, order)
        assert len(events) == 1
        assert (events[0].from_status, events[0].to_status) == (
            OrderStatus.HANDLED_OFF,
            OrderStatus.PAID,
        )
        assert events[0].actor_id == clerk.id
        assert events[0].created_at is not None
        assert sale.created_at is not None

    @pytest.mark.parametrize("method", [None, "PLATFORM", PaymentMethod.PLATFORM])
    def test_an_uber_eats_order_settles_via_the_platform(self, session, clerk, method):
        """The spec's second scenario: an `uber_eats` order moves to `paid` —
        the settlement is marked as platform. The platform collects the money,
        so the clerk names no method (or names PLATFORM)."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(
            session, clerk, OrderStatus.HANDLED_OFF, [(crepe, 1)], channel="uber_eats"
        )
        sale = settle_order(session, order.id, method, user_id=clerk.id)
        assert order.status == OrderStatus.PAID
        assert sale.order_id == order.id
        assert sale.payment_method is PaymentMethod.PLATFORM
        assert sale.total_cents == 300

    def test_the_settlement_carries_the_charged_total_after_a_comp(self, session, clerk, manager):
        """The D5 tie to comp: the `Sale` carries the charged total — the sum
        of line totals minus the sum of comp amounts — not the raw line sum."""
        crepe = _dish(session, "Crêpe Classique", 300)
        tart = _dish(session, "Tarte au Citron", 450)
        order = _order_in_state(session, clerk, OrderStatus.HANDLED_OFF, [(crepe, 2), (tart, 1)])
        comp_order(
            session,
            order.id,
            "the crêpe is on the house",
            user_id=manager.id,
            order_line_id=_lines_of(session, order)[0].id,
        )
        sale = settle_order(session, order.id, "CASH", user_id=clerk.id)
        assert sale.total_cents == 450  # 1050 − 600
        assert order.status == OrderStatus.PAID

    def test_a_fully_comped_order_settles_at_zero(self, session, clerk, manager):
        """A whole-order comp leaves a zero charge: the settlement records it
        as zero — the Sale's CHECK refuses a negative total, never a zero
        one."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.HANDLED_OFF, [(crepe, 2)])
        comp_order(session, order.id, "the whole order is on the house", user_id=manager.id)
        sale = settle_order(session, order.id, "CASH", user_id=clerk.id)
        assert sale.total_cents == 0
        assert order.status == OrderStatus.PAID

    def test_settlement_keeps_the_order_lines_and_log(self, session, clerk):
        """Settlement is a state change plus a Sale, not a deletion: the lines
        stay as the record of what was sold, and the log keeps its events."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.HANDLED_OFF, [(crepe, 2)])
        settle_order(session, order.id, "CARD", user_id=clerk.id)
        lines = _lines_of(session, order)
        assert len(lines) == 1
        assert lines[0].plates == 2
        assert len(_events_of(session, order)) == 1


class TestSettleRefusals:
    """3.6: settlement is handed_off-only, and the method must be one the
    channel settles with; every refusal leaves the order, its log, and the
    Sale table exactly as they were (conformance #3)."""

    @pytest.mark.parametrize("method", [None, "", "   ", "BITCOIN", 42, PaymentMethod.PLATFORM])
    def test_a_whatsapp_order_settled_without_a_valid_method_is_refused(self, session, clerk, method):
        """The spec's third scenario: a `whatsapp` order moves to `paid`
        without a valid payment method — refused, and the order stays in its
        prior state."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(
            session, clerk, OrderStatus.HANDLED_OFF, [(crepe, 1)], channel="whatsapp"
        )
        with pytest.raises(DomainError) as exc:
            settle_order(session, order.id, method, user_id=clerk.id)
        assert exc.value.code == VALIDATION_ERROR
        assert order.status == OrderStatus.HANDLED_OFF  # the order stays put
        assert len(_events_of(session, order)) == 0  # nothing appended
        assert session.scalar(select(func.count()).select_from(Sale)) == 0  # no settlement

    @pytest.mark.parametrize("method", ["CASH", "CARD", "TRANSFER", "BITCOIN", 42])
    def test_an_uber_eats_order_settled_with_a_non_platform_method_is_refused(
        self, session, clerk, method
    ):
        """D5: PLATFORM is the uber_eats settlement method — a platform order
        settled as CASH is refused, and so is a method that is not a method."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(
            session, clerk, OrderStatus.HANDLED_OFF, [(crepe, 1)], channel="uber_eats"
        )
        with pytest.raises(DomainError) as exc:
            settle_order(session, order.id, method, user_id=clerk.id)
        assert exc.value.code == VALIDATION_ERROR
        assert order.status == OrderStatus.HANDLED_OFF
        assert len(_events_of(session, order)) == 0
        assert session.scalar(select(func.count()).select_from(Sale)) == 0

    @pytest.mark.parametrize(
        "state",
        [
            OrderStatus.RECEIVED,
            OrderStatus.ACCEPTED,
            OrderStatus.FIRED,
            OrderStatus.READY,
        ],
    )
    def test_an_order_that_has_not_been_handed_off_cannot_be_settled(self, session, clerk, state):
        """Settlement is the move from `handed_off` to `paid` (D2): an order
        that has not been handed off cannot be paid."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, state, [(crepe, 1)])
        with pytest.raises(DomainError) as exc:
            settle_order(session, order.id, "CASH", user_id=clerk.id)
        assert exc.value.code == VALIDATION_ERROR
        assert order.status == state
        assert len(_events_of(session, order)) == 0
        assert session.scalar(select(func.count()).select_from(Sale)) == 0

    @pytest.mark.parametrize("state", [OrderStatus.PAID, OrderStatus.CLOSED, OrderStatus.CANCELLED])
    def test_settling_an_order_that_is_already_settled_or_terminal_is_refused(
        self, session, clerk, state
    ):
        """`paid` is settled once, `closed` ended the path, and `cancelled` is
        terminal: none of them takes a second settlement."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, state, [(crepe, 1)])
        with pytest.raises(DomainError) as exc:
            settle_order(session, order.id, "CASH", user_id=clerk.id)
        assert exc.value.code == VALIDATION_ERROR
        assert order.status == state
        assert len(_events_of(session, order)) == 0
        assert session.scalar(select(func.count()).select_from(Sale)) == 0

    def test_an_order_is_settled_once(self, session, clerk):
        """The settlement is written once: a second settle on the paid order —
        even with a different method — is refused, and the Sale table keeps
        exactly one settlement for the order."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.HANDLED_OFF, [(crepe, 1)])
        settle_order(session, order.id, "CASH", user_id=clerk.id)
        with pytest.raises(DomainError) as exc:
            settle_order(session, order.id, "CARD", user_id=clerk.id)
        assert exc.value.code == VALIDATION_ERROR
        assert order.status == OrderStatus.PAID
        assert (
            session.scalar(select(func.count()).select_from(Sale).where(Sale.order_id == order.id))
            == 1
        )
        assert len(_events_of(session, order)) == 1

    def test_refuses_to_settle_an_order_that_does_not_exist(self, session, clerk):
        with pytest.raises(DomainError) as exc:
            settle_order(session, 9999, "CASH", user_id=clerk.id)
        assert exc.value.code == NOT_FOUND

    def test_refuses_to_settle_by_an_unknown_actor(self, session, clerk):
        """The event records its actor (D2) and the Sale its attribution
        (FR-003): an unknown account is refused before any row is written."""
        crepe = _dish(session, "Crêpe Classique", 300)
        order = _order_in_state(session, clerk, OrderStatus.HANDLED_OFF, [(crepe, 1)])
        with pytest.raises(DomainError) as exc:
            settle_order(session, order.id, "CASH", user_id=9999)
        assert exc.value.code == VALIDATION_ERROR
        assert order.status == OrderStatus.HANDLED_OFF
        assert len(_events_of(session, order)) == 0
        assert session.scalar(select(func.count()).select_from(Sale)) == 0