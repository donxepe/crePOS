"""Unit tests for modifier selections on order lines (change 5.1 ->
`OrderLineModifier`, the orders-service write and read paths, and the
recipe-save catalog wiring; order-modifiers spec, design D6).

These drive `src/app/services/orders.py` and `src/app/services/recipes.py`
against the rules the order-modifiers delta states for them:

* a line records the modifier options the customer selected as
  `OrderLineModifier` rows, each carrying the option's price delta
  snapshotted at intake (INV-5) — a later change to the option cannot
  rewrite a recorded line;
* the line's `line_total_cents` is the unit price plus the selections'
  snapshotted deltas, times the plates — exact, because every factor is an
  integer (research R3) — and `charged_total_cents` carries them through;
* a +50-cent option raises the total, a zero-delta option does not change
  it, and a substitution is recorded on the line by recording the selection
  of the substitution option (the spec's "substitution recorded on the
  line");
* the same dish can appear twice on one order with different selections —
  a selection belongs to its line, not to the dish;
* selection rules — every option must exist and be a modifier of the
  version the line pins (an option of another dish, or of an earlier
  version of the same dish, is refused), the same option twice on one line
  is refused (a selection is a choice, not a quantity), the selections must
  not drive the line's charge below zero, and malformed selection lists are
  refused by position;
* conformance #3 — every refusal writes nothing at all: no order, no lines,
  no events, no selection rows, not even the lines parsed before the
  refusal;
* the edit window treats selections like any other part of a line: an
  added line can carry selections, an adjusted line recomputes its total
  from the snapshotted deltas and the new plate count, and a removed line
  takes its selections with it;
* comping a modified line drops the full charge, deltas included, and
  settlement carries the deltas into the `Sale`;
* the schema: a fresh database carries the `order_line_modifier` table and
  the `modifier_option.is_substitution` column; a pre-5.1 database gains
  the column with its rows surviving at `is_substitution = 0`, and
  `create_schema` is idempotent;
* the catalog wiring: `save_version` persists `is_substitution` on the
  option payload, defaults it to False, and refuses a non-boolean without
  writing.

Interface these tests pin:

    intake_order(session, channel, lines, *, user_id) -> Order
        # each line: {"recipe_id": int, "plates": int, "modifiers"?: [int, ...]}
    add_order_line(session, order_id, recipe_id, plates, *, modifiers=None) -> OrderLine
    adjust_order_line(session, order_id, order_line_id, plates) -> OrderLine
    remove_order_line(session, order_id, order_line_id) -> None
    charged_total_cents(session, order) -> int
    order_row(session, order) -> dict

`OrderLineModifier` carries `order_line_id`, `modifier_option_id`, and the
snapshotted `price_delta_cents`; a line's selections are reachable through
`OrderLine.modifier_selections`.
"""

import pytest
from sqlalchemy import func, inspect, select, text
from sqlalchemy.orm import Session

from app.db import build_engine, session_factory
from app.errors import NOT_FOUND, VALIDATION_ERROR, DomainError
from app.models import create_schema
from app.models.ingredient import Ingredient, IngredientPrice, IngredientStock
from app.models.modifier import ModifierGroup, ModifierOption
from app.models.order import (
    Order,
    OrderEvent,
    OrderLine,
    OrderLineModifier,
    OrderStatus,
)
from app.models.recipe import Recipe, RecipeVersion
from app.models.user import User, UserRole, hash_password
from app.services.orders import (
    add_order_line,
    adjust_order_line,
    charged_total_cents,
    comp_order,
    intake_order,
    order_row,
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
    """A staff account with the manager role (D3): the gate for comping (3.5)."""
    user = User(
        login_name="manager",
        display_name="Manager",
        password_hash=hash_password("kitchen-demo-password"),
        role=UserRole.MANAGER,
    )
    session.add(user)
    session.commit()
    return user


def _dish(session: Session, name: str, selling_price_cents: int, modifiers=None) -> Recipe:
    """A recipe with one version, priced at `selling_price_cents` per plate,
    offering the given modifier groups (5.1)."""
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
        modifiers=modifiers,
    )
    session.commit()
    return recipe


def _extras(*options: dict) -> list[dict]:
    """One modifier group named "Extras" carrying the given option payloads."""
    return [{"name": "Extras", "options": list(options)}]


def _option(name: str, price_delta_cents: int, *, is_substitution: bool = False) -> dict:
    """An option payload; `is_substitution` is sent only when set, so the
    default path (absent key) stays exercised."""
    payload = {"name": name, "price_delta_cents": price_delta_cents}
    if is_substitution:
        payload["is_substitution"] = True
    return payload


def _options_of(session: Session, recipe: Recipe) -> dict[str, ModifierOption]:
    """The recipe's current version's modifier options, by name."""
    version = recipe.current_version
    return {option.name: option for group in version.modifier_groups for option in group.options}


def _lines_of(session: Session, order: Order) -> list[OrderLine]:
    """The order's lines, read fresh — never a stale relationship cache."""
    return list(
        session.scalars(select(OrderLine).where(OrderLine.order_id == order.id).order_by(OrderLine.id))
    )


def _selections_of(session: Session, line: OrderLine) -> list[OrderLineModifier]:
    """A line's modifier selections, read fresh — never a stale cache."""
    return list(
        session.scalars(
            select(OrderLineModifier)
            .where(OrderLineModifier.order_line_id == line.id)
            .order_by(OrderLineModifier.id)
        )
    )


def _assert_nothing_stored(session: Session) -> None:
    """Conformance #3: a refused intake leaves no trace in the order tables —
    not even the selection rows (5.1)."""
    assert (session.scalar(select(func.count()).select_from(Order)) or 0) == 0
    assert (session.scalar(select(func.count()).select_from(OrderLine)) or 0) == 0
    assert (session.scalar(select(func.count()).select_from(OrderEvent)) or 0) == 0
    assert (session.scalar(select(func.count()).select_from(OrderLineModifier)) or 0) == 0


# The charged-total rule: the +50 option raises the line by 50 per plate.
def test_a_positive_delta_option_raises_the_line_and_charged_totals(session, clerk):
    dish = _dish(session, "Crêpe", 300, _extras(_option("Extra cheese", 50)))
    cheese = _options_of(session, dish)["Extra cheese"]

    order = intake_order(
        session, "counter", [{"recipe_id": dish.id, "plates": 1, "modifiers": [cheese.id]}], user_id=clerk.id
    )
    session.commit()
    line = _lines_of(session, order)[0]
    assert line.unit_price_cents == 300, "the unit price stays the pure version-price snapshot"
    assert line.line_total_cents == 350, "the +50 selection joins the charge"
    assert charged_total_cents(session, order) == 350

    # per plate: the delta joins every plate's charge (research R3)
    doubled = intake_order(
        session, "counter", [{"recipe_id": dish.id, "plates": 2, "modifiers": [cheese.id]}], user_id=clerk.id
    )
    session.commit()
    assert _lines_of(session, doubled)[0].line_total_cents == 700
    assert charged_total_cents(session, doubled) == 700


# The zero-delta option: "no price change" changes nothing, per plate.
def test_a_zero_delta_option_does_not_change_the_total(session, clerk):
    dish = _dish(session, "Salad", 450, _extras(_option("No onions", 0)))
    no_onions = _options_of(session, dish)["No onions"]

    order = intake_order(
        session, "counter", [{"recipe_id": dish.id, "plates": 3, "modifiers": [no_onions.id]}], user_id=clerk.id
    )
    session.commit()
    line = _lines_of(session, order)[0]
    assert line.line_total_cents == 450 * 3, "a zero-delta selection changes no charge"
    assert charged_total_cents(session, order) == 450 * 3


# The spec's "a substitution recorded on the line": the selection of the
# substitution option is the record — and the catalog flag survives the save.
def test_a_substitution_option_is_recorded_on_the_line(session, clerk):
    dish = _dish(
        session, "Smoothie", 500, _extras(_option("Almond milk for dairy", 25, is_substitution=True))
    )
    substitution = _options_of(session, dish)["Almond milk for dairy"]
    assert substitution.is_substitution is True, "the flag survives the version save"

    order = intake_order(
        session, "counter", [{"recipe_id": dish.id, "plates": 1, "modifiers": [substitution.id]}], user_id=clerk.id
    )
    session.commit()
    line = _lines_of(session, order)[0]
    selections = _selections_of(session, line)
    assert len(selections) == 1
    selection = selections[0]
    assert selection.modifier_option_id == substitution.id
    assert selection.price_delta_cents == 25
    assert selection.modifier_option.is_substitution is True, "the line's option is the substitution"
    assert line.line_total_cents == 525

    # the rendered line carries the selection, its snapshotted delta, and the flag
    row = order_row(session, order)
    assert row["lines"][0]["modifiers"] == [
        {
            "modifier_option_id": substitution.id,
            "name": "Almond milk for dairy",
            "group": "Extras",
            "price_delta": "0.25",
            "is_substitution": True,
        }
    ]


# INV-5: the delta is snapshotted onto the selection row at intake; a later
# change to the catalog option can never rewrite the recorded line.
def test_the_delta_is_snapshotted_on_the_selection_row(session, clerk):
    dish = _dish(session, "Crêpe", 300, _extras(_option("Extra cheese", 50)))
    cheese = _options_of(session, dish)["Extra cheese"]

    order = intake_order(
        session, "counter", [{"recipe_id": dish.id, "plates": 1, "modifiers": [cheese.id]}], user_id=clerk.id
    )
    session.commit()

    # the catalog changes after intake — the line must not follow
    session.get(ModifierOption, cheese.id).price_delta_cents = 999
    session.commit()

    selection = _selections_of(session, _lines_of(session, order)[0])[0]
    assert selection.price_delta_cents == 50, "the row carries the intake snapshot, not the catalog"
    line = _lines_of(session, order)[0]
    assert line.line_total_cents == 350
    assert charged_total_cents(session, order) == 350


# Selection rules — every refusal leaves nothing stored (conformance #3).
def test_an_unknown_modifier_option_is_refused(session, clerk):
    dish = _dish(session, "Crêpe", 300, _extras(_option("Extra cheese", 50)))
    with pytest.raises(DomainError) as raised:
        intake_order(
            session, "counter", [{"recipe_id": dish.id, "plates": 1, "modifiers": [999]}], user_id=clerk.id
        )
    assert raised.value.code == NOT_FOUND
    assert "999" in str(raised.value)
    _assert_nothing_stored(session)


def test_an_option_of_another_recipe_is_refused(session, clerk):
    crepe = _dish(session, "Crêpe", 300, _extras(_option("Extra cheese", 50)))
    salad = _dish(session, "Salad", 450, _extras(_option("No onions", 0)))
    no_onions = _options_of(session, salad)["No onions"]

    with pytest.raises(DomainError) as raised:
        intake_order(
            session,
            "counter",
            [{"recipe_id": crepe.id, "plates": 1, "modifiers": [no_onions.id]}],
            user_id=clerk.id,
        )
    assert raised.value.code == NOT_FOUND, "an option is not this dish's to select"
    _assert_nothing_stored(session)


def test_an_option_of_an_earlier_version_is_refused(session, clerk):
    crepe = _dish(session, "Crêpe", 300, _extras(_option("Extra cheese", 50)))
    cheese = _options_of(session, crepe)["Extra cheese"]
    # a new version without the option: the line pins the current version,
    # and the old option is not a modifier of it
    save_version(
        session,
        crepe.id,
        plates_per_batch=10,
        selling_price_cents=350,
        lines=[{"ingredient_id": 1, "quantity_per_batch": 100_000}],
    )
    session.commit()

    with pytest.raises(DomainError) as raised:
        intake_order(
            session, "counter", [{"recipe_id": crepe.id, "plates": 1, "modifiers": [cheese.id]}], user_id=clerk.id
        )
    assert raised.value.code == NOT_FOUND, "a line selects only the modifiers its pinned version offers"
    _assert_nothing_stored(session)


def test_the_same_option_twice_on_one_line_is_refused(session, clerk):
    dish = _dish(session, "Crêpe", 300, _extras(_option("Extra cheese", 50)))
    cheese = _options_of(session, dish)["Extra cheese"]
    with pytest.raises(DomainError) as raised:
        intake_order(
            session,
            "counter",
            [{"recipe_id": dish.id, "plates": 1, "modifiers": [cheese.id, cheese.id]}],
            user_id=clerk.id,
        )
    assert raised.value.code == VALIDATION_ERROR
    assert "more than once" in str(raised.value), "a selection is a choice, not a quantity"
    _assert_nothing_stored(session)


@pytest.mark.parametrize(
    "modifiers",
    [
        "Extra cheese",  # not a list
        5,  # not a list
        [1.5],  # not a whole number
        ["3"],  # not a whole number
        [0],  # below the minimum
        [True],  # a boolean is not a whole number
    ],
)
def test_malformed_modifier_lists_are_refused(session, clerk, modifiers):
    dish = _dish(session, "Crêpe", 300, _extras(_option("Extra cheese", 50)))
    with pytest.raises(DomainError) as raised:
        intake_order(
            session, "counter", [{"recipe_id": dish.id, "plates": 1, "modifiers": modifiers}], user_id=clerk.id
        )
    assert raised.value.code == VALIDATION_ERROR
    _assert_nothing_stored(session)


def test_selections_driving_the_line_below_zero_are_refused(session, clerk):
    dish = _dish(session, "Crêpe", 300, _extras(_option("Too much cheese", -500)))
    heavy = _options_of(session, dish)["Too much cheese"]
    with pytest.raises(DomainError) as raised:
        intake_order(
            session, "counter", [{"recipe_id": dish.id, "plates": 1, "modifiers": [heavy.id]}], user_id=clerk.id
        )
    assert raised.value.code == VALIDATION_ERROR
    assert "below zero" in str(raised.value)
    _assert_nothing_stored(session)


# The edit window (D7) treats selections like any other part of a line.
def test_add_order_line_records_selections(session, clerk):
    dish = _dish(session, "Crêpe", 300, _extras(_option("Extra cheese", 50)))
    cheese = _options_of(session, dish)["Extra cheese"]
    order = intake_order(session, "counter", [{"recipe_id": dish.id, "plates": 1}], user_id=clerk.id)
    session.commit()

    line = add_order_line(session, order.id, dish.id, 2, modifiers=[cheese.id])
    session.commit()
    assert line.line_total_cents == (300 + 50) * 2, "the added line's deltas join its charge per plate"
    selections = _selections_of(session, line)
    assert [(s.modifier_option_id, s.price_delta_cents) for s in selections] == [(cheese.id, 50)]

    # the positional interface keeps working: no selections, no rows
    plain = add_order_line(session, order.id, dish.id, 1)
    session.commit()
    assert plain.line_total_cents == 300
    assert _selections_of(session, plain) == []


def test_adjust_order_line_recomputes_from_the_snapshotted_deltas(session, clerk):
    dish = _dish(session, "Crêpe", 300, _extras(_option("Extra cheese", 50)))
    cheese = _options_of(session, dish)["Extra cheese"]
    order = intake_order(
        session, "counter", [{"recipe_id": dish.id, "plates": 1, "modifiers": [cheese.id]}], user_id=clerk.id
    )
    session.commit()
    line = _lines_of(session, order)[0]

    adjusted = adjust_order_line(session, order.id, line.id, 3)
    session.commit()
    assert adjusted.line_total_cents == (300 + 50) * 3, "the delta joins every plate of the new count"


def test_remove_order_line_takes_its_selections_with_it(session, clerk):
    dish = _dish(session, "Crêpe", 300, _extras(_option("Extra cheese", 50)))
    cheese = _options_of(session, dish)["Extra cheese"]
    order = intake_order(
        session, "counter", [{"recipe_id": dish.id, "plates": 1, "modifiers": [cheese.id]}], user_id=clerk.id
    )
    session.commit()
    line = _lines_of(session, order)[0]

    remove_order_line(session, order.id, line.id)
    session.commit()
    assert _selections_of(session, line) == [], "the selections go with the line (cascade)"


# D5: the charged total carries the deltas through, and a comp drops the
# full charge — deltas included.
def test_comping_a_modified_line_drops_the_full_charge(session, clerk, manager):
    dish = _dish(session, "Crêpe", 300, _extras(_option("Extra cheese", 50)))
    cheese = _options_of(session, dish)["Extra cheese"]
    order = intake_order(
        session, "counter", [{"recipe_id": dish.id, "plates": 2, "modifiers": [cheese.id]}], user_id=clerk.id
    )
    session.commit()
    line = _lines_of(session, order)[0]
    assert line.line_total_cents == 700
    assert charged_total_cents(session, order) == 700

    comp_order(session, order.id, "customer sent it back", user_id=manager.id, order_line_id=line.id)
    session.commit()
    assert charged_total_cents(session, order) == 0, "the comp zeroes the line's whole charge, delta included"


# The OrderLine docstring's promise: the same dish twice, each line with its
# own selections — a selection belongs to its line, not to the dish.
def test_the_same_dish_twice_with_different_selections(session, clerk):
    dish = _dish(session, "Crêpe", 300, _extras(_option("Extra cheese", 50), _option("No onions", 0)))
    options = _options_of(session, dish)
    order = intake_order(
        session,
        "counter",
        [
            {"recipe_id": dish.id, "plates": 1, "modifiers": [options["Extra cheese"].id]},
            {"recipe_id": dish.id, "plates": 1, "modifiers": [options["No onions"].id]},
        ],
        user_id=clerk.id,
    )
    session.commit()
    first, second = _lines_of(session, order)
    assert [(s.modifier_option_id, s.price_delta_cents) for s in _selections_of(session, first)] == [
        (options["Extra cheese"].id, 50)
    ]
    assert [(s.modifier_option_id, s.price_delta_cents) for s in _selections_of(session, second)] == [
        (options["No onions"].id, 0)
    ]
    assert first.line_total_cents == 350
    assert second.line_total_cents == 300
    assert charged_total_cents(session, order) == 650


# D1/D5: settlement carries the snapshotted deltas into the Sale's total.
def test_settlement_carries_the_snapshotted_deltas(session, clerk):
    dish = _dish(session, "Crêpe", 300, _extras(_option("Extra cheese", 50)))
    cheese = _options_of(session, dish)["Extra cheese"]
    order = intake_order(
        session, "counter", [{"recipe_id": dish.id, "plates": 1, "modifiers": [cheese.id]}], user_id=clerk.id
    )
    session.commit()
    for state in (OrderStatus.ACCEPTED, OrderStatus.FIRED, OrderStatus.READY, OrderStatus.HANDLED_OFF):
        transition_order(session, order.id, state, user_id=clerk.id)
    session.commit()

    sale = settle_order(session, order.id, "CASH", user_id=clerk.id)
    session.commit()
    assert sale.total_cents == 350, "the Sale carries the charge the selections raised"


# The catalog wiring: the flag persists when given, defaults to False when
# absent, and a non-boolean is refused without writing.
def test_is_substitution_defaults_to_false_when_absent(session):
    dish = _dish(session, "Crêpe", 300, _extras(_option("Extra cheese", 50)))
    assert _options_of(session, dish)["Extra cheese"].is_substitution is False


@pytest.mark.parametrize("value", ["yes", 1, None])
def test_a_non_boolean_is_substitution_is_refused_without_writing(session, value):
    item = Ingredient(name="Crêpe flour", unit_of_measure="kg", min_stock_quantity=0)
    item.stock = IngredientStock(quantity=10_000_000)
    session.add(item)
    session.flush()
    session.add(IngredientPrice(ingredient_id=item.id, unit_cost_cents=60))
    recipe = Recipe(name="Crêpe")
    session.add(recipe)
    session.flush()

    with pytest.raises(DomainError) as raised:
        save_version(
            session,
            recipe.id,
            plates_per_batch=10,
            selling_price_cents=300,
            lines=[{"ingredient_id": item.id, "quantity_per_batch": 100_000}],
            modifiers=[
                {"name": "Extras", "options": [{"name": "X", "price_delta_cents": 10, "is_substitution": value}]}
            ],
        )
    assert raised.value.code == VALIDATION_ERROR
    assert "is_substitution" in str(raised.value)
    session.rollback()
    assert (session.scalar(select(func.count()).select_from(RecipeVersion)) or 0) == 0
    assert (session.scalar(select(func.count()).select_from(ModifierGroup)) or 0) == 0
    assert (session.scalar(select(func.count()).select_from(ModifierOption)) or 0) == 0


# The schema: a fresh database carries the selection table and the flag.
def test_a_fresh_database_carries_the_selection_table_and_the_flag(tmp_path):
    engine = build_engine(tmp_path / "kitchen.db")
    create_schema(engine)
    tables = set(inspect(engine).get_table_names())
    assert "order_line_modifier" in tables
    columns = {column["name"]: column for column in inspect(engine).get_columns("modifier_option")}
    assert "is_substitution" in columns
    assert not columns["is_substitution"]["nullable"], "the flag is never absent"


# The migration path: a pre-5.1 database gains the column with its rows
# surviving, and a second `create_schema` changes nothing.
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

OLD_MODIFIER_GROUP = """CREATE TABLE modifier_group (
    id INTEGER NOT NULL,
    recipe_version_id INTEGER NOT NULL,
    name VARCHAR NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (recipe_version_id, name),
    FOREIGN KEY(recipe_version_id) REFERENCES recipe_version (id)
)"""

# The pre-5.1 modifier_option: no is_substitution column.
OLD_MODIFIER_OPTION = """CREATE TABLE modifier_option (
    id INTEGER NOT NULL,
    modifier_group_id INTEGER NOT NULL,
    name VARCHAR NOT NULL,
    price_delta_cents INTEGER NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (modifier_group_id, name),
    FOREIGN KEY(modifier_group_id) REFERENCES modifier_group (id)
)"""


def _pre_5_1_database(engine) -> None:
    """Create the pre-5.1 shape and seed one group and one option — the rows
    an existing kitchen carries."""
    with engine.begin() as connection:
        for ddl in (OLD_RECIPE, OLD_RECIPE_VERSION, OLD_MODIFIER_GROUP, OLD_MODIFIER_OPTION):
            connection.execute(text(ddl))
        connection.execute(text("INSERT INTO recipe (id, name, current_version_id) VALUES (1, 'Crêpe', NULL)"))
        connection.execute(
            text(
                "INSERT INTO recipe_version (id, recipe_id, version, plates_per_batch, "
                "selling_price_cents, created_at) VALUES (1, 1, 1, 10, 900, '2026-01-01 00:00:00')"
            )
        )
        connection.execute(text("INSERT INTO modifier_group (id, recipe_version_id, name) VALUES (1, 1, 'Extras')"))
        connection.execute(
            text(
                "INSERT INTO modifier_option (id, modifier_group_id, name, price_delta_cents) "
                "VALUES (1, 1, 'No onions', 0)"
            )
        )


def test_an_existing_database_gains_the_flag_with_its_rows(tmp_path):
    engine = build_engine(tmp_path / "kitchen.db")
    _pre_5_1_database(engine)
    create_schema(engine)

    columns = {column["name"]: column for column in inspect(engine).get_columns("modifier_option")}
    assert "is_substitution" in columns, "the migration must add the flag"
    assert not columns["is_substitution"]["nullable"]
    assert "hidden" in columns, "the migration must add the soft-hide flag"
    assert not columns["hidden"]["nullable"]
    group_columns = {column["name"]: column for column in inspect(engine).get_columns("modifier_group")}
    assert "hidden" in group_columns, "the migration must add the soft-hide flag"
    assert not group_columns["hidden"]["nullable"]
    with session_factory(engine)() as session:
        option = session.get(ModifierOption, 1)
        assert option is not None, "the pre-change option survives the migration"
        assert not option.is_substitution, "the existing option reads back as not a substitution"
        # and a second run changes nothing
        create_schema(engine)
        session.expire_all()
        option = session.get(ModifierOption, 1)
        assert not option.is_substitution


def test_the_selection_table_is_created_on_an_existing_database(tmp_path):
    engine = build_engine(tmp_path / "kitchen.db")
    _pre_5_1_database(engine)
    create_schema(engine)
    tables = set(inspect(engine).get_table_names())
    assert "order_line_modifier" in tables, "the selection table is filled in by create_all"