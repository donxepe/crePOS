"""Unit tests for the sales reads (feature 005; migrated by change 6.2).

These drive the read half of `src/app/services/sales.py` — `sale_row`,
`list_sales`, `get_sale_row`, `sales_summary` — over `Sale`/`SaleLine` rows
against the rules data-model.md states for them:

* money and time render as the contract's strings: `total`, `unit_price` and
  `line_total` are 2 dp money, `created_at` the contract timestamp;
* nothing is recomputed — the rendered figures are the snapshots the row was
  written with, so a later recipe save cannot rewrite a past sale (INV-5, INV-3);
* the list is newest-first and brackets by a `from_at`/`to_at` window;
* an unknown sale is a 404 `NOT_FOUND`, not an empty row.
* `sales_summary` reads the revenue ledger over a window (sales-reports delta,
  design D2/D4/D6): total revenue and sale count for settled orders and legacy
  counter sales alike — windowed by `sale.created_at` — with fixed-key,
  zero-filled breakdowns by payment method and channel (an orderless sale
  belongs to `unattributed`), every figure a `format_cents` string summing to
  the total, an empty window answering zeros rather than absence, and a later
  price change unable to rewrite a past window's figures.
* the per-dish section (sales-reports D3): merged plates and net revenue per
  dish across both recording paths, line comps netted against their dish,
  whole-order comps kept as the `order_level_comp` deduction, rows ordered by
  revenue desc with dish name as tie-break, and the identity
  `total_revenue = Σ dish revenue − order_level_comp` holding on any ledger —
  RED until 2.2.

A sale is written by order settlement (`services/orders.py::settle_order`), which
writes no `SaleLine` rows — the order's lines and event log are the record of the
dishes (D1) — so the rows here are built the way the schema holds them: a
`SaleLine` belongs to a sale that predates orders (migration 1.3), and the write
path itself is covered by the order tests, at the boundary and below.

Interface these tests pin:

    sale_row(sale) -> dict
    list_sales(session, *, from_at=None, to_at=None) -> list[dict]
    get_sale_row(session, sale_id) -> dict
    sales_summary(session, *, from_at=None, to_at=None) -> dict  # per-dish keys RED until 2.2
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import NOT_FOUND, DomainError
from app.models.ingredient import Ingredient, IngredientPrice, IngredientStock
from app.models.order import OrderLine, OrderStatus
from app.models.recipe import Recipe
from app.models.sale import PaymentMethod, Sale, SaleLine
from app.models.user import User, hash_password
from app.services import (
    sales as sales_service,  # via the module: the RED tests fail on the missing name, the file still collects
)
from app.services.orders import comp_order, intake_order, settle_order
from app.services.recipes import save_version
from app.services.sales import get_sale_row, list_sales, sale_row
from app.times import format_timestamp
from app.units import format_cents


@pytest.fixture()
def chef(session) -> User:
    """The staff account every sale is attributed to (FR-003)."""
    user = User(login_name="chef", display_name="Chef", password_hash=hash_password("kitchen-demo-password"))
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


def _sale(
    session: Session,
    chef: User,
    *,
    lines=(),
    payment_method: PaymentMethod = PaymentMethod.CASH,
    created_at: datetime | None = None,
) -> Sale:
    """A sale the schema holds: the attribution, the method, and its snapshot lines.

    `lines` is a sequence of `(recipe, plates)` pairs; each line snapshots the
    version's selling price and the total sums the line values, exactly as a sale
    written before orders did (INV-5). `created_at` pins the instant the sale
    belongs to, so a window test needs no clock games.
    """
    sale = Sale(user_id=chef.id, payment_method=payment_method, total_cents=0)
    if created_at is not None:
        sale.created_at = created_at
    session.add(sale)
    session.flush()
    total = 0
    for dish, plates in lines:
        version = dish.current_version
        line_total = version.selling_price_cents * plates
        total += line_total
        session.add(
            SaleLine(
                sale_id=sale.id,
                recipe_version_id=version.id,
                plates=plates,
                unit_price_cents=version.selling_price_cents,
                line_total_cents=line_total,
            )
        )
    sale.total_cents = total
    session.commit()
    return sale


def _settlement_sale(
    session: Session,
    chef: User,
    *,
    channel: str,
    method: str,
    dishes: list[tuple[Recipe, int]],
    created_at: datetime,
) -> Sale:
    """A settlement sale exactly as `settle_order` writes it: the order intake on
    `channel`, moved to `handed_off`, then settled with `method` — the Sale carries
    the order's charged total, references the order (D1), and holds no `SaleLine`.
    `created_at` pins the settlement instant, as a window test needs.
    """
    order = intake_order(
        session,
        channel,
        [{"recipe_id": dish.id, "plates": plates} for dish, plates in dishes],
        user_id=chef.id,
    )
    order.status = OrderStatus.HANDLED_OFF
    session.commit()
    sale = settle_order(session, order.id, method, user_id=chef.id)
    sale.created_at = created_at
    session.commit()
    return sale


def _comped_settlement_sale(
    session: Session,
    chef: User,
    manager: User,
    *,
    channel: str,
    method: str,
    dishes: list[tuple[Recipe, int]],
    created_at: datetime,
    comp_line_indexes: list[int] = (),
    comp_whole: bool = False,
) -> Sale:
    """A settled order whose comps the manager recorded through `comp_order`.

    `comp_line_indexes` compes each listed order line (zeroing its whole
    remaining charge), `comp_whole` compes the order; the amounts are the log's
    own, and the settlement carries the charged total (D5). The order is moved
    to `handed_off` directly — the state machine is 3.3's concern — and the
    sale is pinned to `created_at`, as a window test needs.
    """
    order = intake_order(
        session,
        channel,
        [{"recipe_id": dish.id, "plates": plates} for dish, plates in dishes],
        user_id=chef.id,
    )
    order.status = OrderStatus.HANDLED_OFF
    session.commit()
    lines = session.scalars(
        select(OrderLine).where(OrderLine.order_id == order.id).order_by(OrderLine.id)
    ).all()
    for index in comp_line_indexes:
        comp_order(
            session, order.id, "on the house", user_id=manager.id, order_line_id=lines[index].id
        )
    if comp_whole:
        comp_order(session, order.id, "the whole order is on the house", user_id=manager.id)
    session.commit()
    sale = settle_order(session, order.id, method, user_id=chef.id)
    sale.created_at = created_at
    session.commit()
    return sale


def _mixed_ledger(session: Session, chef: User, created_at: datetime) -> None:
    """Four sales — one per payment method, one per channel — totalling 23.00,
    all pinned to `created_at`: the orderless legacy sale (2 plates of crêpe,
    TRANSFER → `unattributed`), a counter order (CARD), an uber_eats order
    (PLATFORM), and a whatsapp order (CASH).
    """
    crepe = _dish(session, "Crêpe Classique", 300)
    taco = _dish(session, "Taco", 550)
    _sale(
        session,
        chef,
        lines=[(crepe, 2)],
        payment_method=PaymentMethod.TRANSFER,
        created_at=created_at,
    )
    _settlement_sale(
        session, chef, channel="counter", method="CARD", dishes=[(taco, 1)], created_at=created_at
    )
    _settlement_sale(
        session, chef, channel="uber_eats", method="PLATFORM", dishes=[(crepe, 2)], created_at=created_at
    )
    _settlement_sale(
        session, chef, channel="whatsapp", method="CASH", dishes=[(taco, 1)], created_at=created_at
    )


class TestRendering:
    def test_sale_row_renders_money_and_timestamps_as_contract_strings(self, session, chef):
        crepe = _dish(session, "Crêpe Classique", 300)
        taco = _dish(session, "Taco", 550)
        sale = _sale(session, chef, lines=[(crepe, 2), (taco, 1)], payment_method=PaymentMethod.CARD)
        row = sale_row(sale)
        assert row["id"] == sale.id
        assert row["payment_method"] == "CARD"
        assert row["total"] == format_cents(sale.total_cents) == "11.50"  # 2 x 3.00 + 1 x 5.50
        assert row["created_at"] == format_timestamp(sale.created_at)
        assert row["user"]["login_name"] == "chef"
        assert len(row["lines"]) == 2
        by_name = {line["recipe_name"]: line for line in row["lines"]}
        assert by_name["Crêpe Classique"]["plates"] == 2
        assert by_name["Crêpe Classique"]["unit_price"] == "3.00"
        assert by_name["Crêpe Classique"]["line_total"] == "6.00"
        assert by_name["Crêpe Classique"]["version"] == 1
        assert by_name["Taco"]["unit_price"] == "5.50"

    def test_list_sales_is_newest_first(self, session, chef):
        crepe = _dish(session, "Crêpe Classique", 300)
        first = _sale(session, chef, lines=[(crepe, 1)])
        second = _sale(session, chef, lines=[(crepe, 2)])
        rows = list_sales(session)
        assert [row["id"] for row in rows] == [second.id, first.id]

    def test_list_sales_brackets_by_window(self, session, chef):
        crepe = _dish(session, "Crêpe Classique", 300)
        sale = _sale(session, chef, lines=[(crepe, 1)])
        # The sale exists, so a window entirely in the future must return nothing
        # and a window covering it must return exactly it.
        future = datetime.now(UTC) + timedelta(days=1)
        assert list_sales(session, from_at=future) == []
        assert [row["id"] for row in list_sales(session, to_at=future)] == [sale.id]

    def test_get_sale_row_names_an_unknown_sale(self, session):
        with pytest.raises(DomainError) as refused:
            get_sale_row(session, 4242)
        assert refused.value.code == NOT_FOUND


class TestSchema:
    def test_sale_line_key_is_sale_plus_version(self, session, chef):
        """One dish appears once per sale: the line key is (sale, version)."""
        crepe = _dish(session, "Crêpe Classique", 300)
        sale = _sale(session, chef, lines=[(crepe, 3)])
        line = sale.lines[0]
        assert (
            session.scalar(
                select(SaleLine).where(
                    SaleLine.sale_id == sale.id, SaleLine.recipe_version_id == line.recipe_version_id
                )
            )
            is not None
        )


class TestSalesSummary:
    """The revenue read (sales-reports delta; RED until task 1.2 lands): the
    totals and fixed-key breakdowns over the `sale` ledger for a window — every
    figure an amount the sale was written with, never a live price."""

    def test_totals_sum_the_window_sales_across_both_recording_paths(self, session, chef):
        """The delta's first scenario: a window holding settled orders and legacy
        counter sales answers the sum of their recorded charged amounts and the
        count of the sales in it. A sale outside the bounds is not counted, and
        an open bound keeps that side open."""
        crepe = _dish(session, "Crêpe Classique", 300)
        taco = _dish(session, "Taco", 550)
        legacy = _sale(
            session, chef, lines=[(crepe, 2), (taco, 1)], created_at=datetime(2026, 1, 15, 10, 0)
        )  # 6.00 + 5.50
        settled = _settlement_sale(
            session, chef, channel="counter", method="CARD", dishes=[(taco, 2)],
            created_at=datetime(2026, 1, 15, 12, 0),
        )  # 2 x 5.50
        _sale(session, chef, lines=[(crepe, 1)], created_at=datetime(2026, 1, 14, 23, 59))  # before
        _settlement_sale(
            session, chef, channel="whatsapp", method="CASH", dishes=[(taco, 1)],
            created_at=datetime(2026, 1, 20, 9, 0),
        )  # after

        summary = sales_service.sales_summary(
            session, from_at=datetime(2026, 1, 15, 0, 0), to_at=datetime(2026, 1, 15, 23, 59, 59)
        )
        assert summary["total_revenue"] == format_cents(2250) == "22.50"
        assert summary["sale_count"] == 2
        assert legacy.order_id is None  # the legacy path pins no order (migration 1.3)
        assert settled.order_id is not None  # the settlement references its order (D1)

        open_ended = sales_service.sales_summary(session, from_at=datetime(2026, 1, 15, 0, 0))
        assert open_ended["total_revenue"] == format_cents(2800) == "28.00"
        assert open_ended["sale_count"] == 3

    def test_every_payment_method_is_listed_even_when_unused(self, session, chef):
        """The delta's zero-fill scenario: all four methods appear, the unused
        ones at zero (D4's fixed keys), not omitted."""
        crepe = _dish(session, "Crêpe Classique", 300)
        _sale(session, chef, lines=[(crepe, 1)], created_at=datetime(2026, 1, 15, 10, 0))

        summary = sales_service.sales_summary(session)
        assert summary["by_payment_method"] == {
            "CASH": "3.00",
            "CARD": "0.00",
            "TRANSFER": "0.00",
            "PLATFORM": "0.00",
        }

    def test_channel_breakdown_reports_orderless_sales_as_unattributed(self, session, chef):
        """The delta's attribution scenario: each sale appears under the channel
        of the order it settled; the orderless legacy sale appears under
        `unattributed` rather than being dropped or guessed (D4)."""
        _mixed_ledger(session, chef, datetime(2026, 1, 15, 10, 0))

        summary = sales_service.sales_summary(session)
        assert summary["by_channel"] == {
            "whatsapp": "5.50",
            "uber_eats": "6.00",
            "counter": "5.50",
            "unattributed": "6.00",
        }

    def test_method_and_channel_figures_each_sum_to_the_total(self, session, chef):
        """The delta's sum scenario: the per-method figures and the per-channel
        figures each sum to the total revenue, to the cent."""
        _mixed_ledger(session, chef, datetime(2026, 1, 15, 10, 0))

        summary = sales_service.sales_summary(session)
        total = Decimal(summary["total_revenue"])
        assert total == Decimal("23.00")
        assert sum(Decimal(value) for value in summary["by_payment_method"].values()) == total
        assert sum(Decimal(value) for value in summary["by_channel"].values()) == total

    def test_an_empty_window_answers_zeros_and_zero_filled_breakdowns(self, session, chef):
        """The delta's empty-window scenario: zero revenue, zero count, and
        zero-filled breakdowns — not an error and not a missing section."""
        empty = sales_service.sales_summary(session)
        assert empty["total_revenue"] == "0.00"
        assert empty["sale_count"] == 0
        assert empty["by_payment_method"] == {
            "CASH": "0.00",
            "CARD": "0.00",
            "TRANSFER": "0.00",
            "PLATFORM": "0.00",
        }
        assert empty["by_channel"] == {
            "whatsapp": "0.00",
            "uber_eats": "0.00",
            "counter": "0.00",
            "unattributed": "0.00",
        }

        # a sale outside the window leaves the window empty, not absent
        crepe = _dish(session, "Crêpe Classique", 300)
        _sale(session, chef, lines=[(crepe, 1)], created_at=datetime(2026, 3, 1, 12, 0))
        outside = sales_service.sales_summary(
            session, from_at=datetime(2026, 1, 1), to_at=datetime(2026, 1, 31)
        )
        assert outside == empty

    def test_a_price_change_cannot_rewrite_a_past_window(self, session, chef):
        """The delta's frozen-figures scenario: a later recipe save moves the
        price in force, never the amounts already written — the window answers
        the same figures before and after, on both recording paths (INV-5)."""
        crepe = _dish(session, "Crêpe Classique", 300)
        window = {
            "from_at": datetime(2026, 1, 15, 0, 0),
            "to_at": datetime(2026, 1, 15, 23, 59, 59),
        }
        _sale(session, chef, lines=[(crepe, 2)], created_at=datetime(2026, 1, 15, 10, 0))  # 6.00
        _settlement_sale(
            session, chef, channel="counter", method="CASH", dishes=[(crepe, 1)],
            created_at=datetime(2026, 1, 15, 12, 0),
        )  # 3.00
        before = sales_service.sales_summary(session, **window)
        assert before["total_revenue"] == "9.00"
        assert before["sale_count"] == 2

        version = crepe.current_version
        save_version(
            session,
            crepe.id,
            plates_per_batch=10,
            selling_price_cents=500,
            lines=[{"ingredient_id": version.lines[0].ingredient_id, "quantity_per_batch": 100_000}],
        )
        session.commit()

        assert sales_service.sales_summary(session, **window) == before


class TestPerDishRevenue:
    """The per-dish section (sales-reports delta, design D3; RED until task
    2.2 lands): merged plates and net revenue per dish across both recording
    paths, line comps netted against their dish, whole-order comps kept as the
    `order_level_comp` deduction, and the identity
    `total_revenue = Σ dish revenue − order_level_comp` holding on any ledger —
    every figure a `format_cents` string read from the amounts the sales were
    written with, never a live price."""

    def test_a_dish_sold_across_both_recording_paths_merges_plates_and_revenue(self, session, chef, manager):
        """The delta's first scenario: a dish sold by a settled order and by a
        legacy counter sale in the window carries the merged plates and the
        merged net revenue — one row, not two (D3). A settlement sale holds no
        `SaleLine` (the write path's invariant), so the merge must not find a
        second copy of the settled order's dishes in the legacy table."""
        crepe = _dish(session, "Crêpe Classique", 300)
        taco = _dish(session, "Taco", 550)
        _sale(session, chef, lines=[(crepe, 2)], created_at=datetime(2026, 1, 15, 10, 0))  # legacy: 6.00
        settled = _settlement_sale(
            session, chef, channel="counter", method="CARD", dishes=[(crepe, 1), (taco, 1)],
            created_at=datetime(2026, 1, 15, 12, 0),
        )  # settled: 3.00 + 5.50
        assert settled.lines == []  # the settlement writes no SaleLine — the merge's invariant

        summary = sales_service.sales_summary(session)
        by_dish = {row["dish"]: row for row in summary["by_dish"]}
        assert by_dish["Crêpe Classique"] == {
            "dish": "Crêpe Classique",
            "plates": 3,  # 2 legacy + 1 settled, merged
            "revenue": "9.00",  # 6.00 + 3.00, net of nothing: no comp exists
        }
        assert by_dish["Taco"] == {"dish": "Taco", "plates": 1, "revenue": "5.50"}
        assert summary["order_level_comp"] == "0.00"

    def test_a_line_scoped_comp_reduces_only_its_dish(self, session, chef, manager):
        """The delta's line-comp scenario: a comp scoped to one line reduces
        that dish's figure by the comp amount, no other dish's figure changes,
        and no whole-order deduction appears (D3). A comp is not a line
        mutation: the plates the dish contributed are still the plates the
        kitchen made."""
        crepe = _dish(session, "Crêpe Classique", 300)
        taco = _dish(session, "Taco", 550)
        _comped_settlement_sale(
            session, chef, manager, channel="counter", method="CARD",
            dishes=[(crepe, 2), (taco, 1)],
            created_at=datetime(2026, 1, 15, 10, 0),
            comp_line_indexes=[0],  # the crêpe line, comped whole
        )

        summary = sales_service.sales_summary(session)
        by_dish = {row["dish"]: row for row in summary["by_dish"]}
        assert by_dish["Crêpe Classique"]["revenue"] == "0.00"  # 6.00 charge minus the 6.00 comp
        assert by_dish["Crêpe Classique"]["plates"] == 2
        assert by_dish["Taco"] == {"dish": "Taco", "plates": 1, "revenue": "5.50"}  # untouched
        assert summary["order_level_comp"] == "0.00"  # a line comp is no whole-order deduction
        assert summary["total_revenue"] == "5.50"  # the charged total the settlement wrote

    def test_a_whole_order_comp_is_reported_as_its_own_deduction(self, session, chef, manager):
        """The delta's deduction scenario: a comp scoped to the whole order is
        unattributable to any dish, so it is reported as its own figure —
        never silently absorbed into a dish's row (D3). The dishes keep their
        gross lines; the deduction carries the comp."""
        crepe = _dish(session, "Crêpe Classique", 300)
        tart = _dish(session, "Tarte au Citron", 450)
        _comped_settlement_sale(
            session, chef, manager, channel="whatsapp", method="CASH",
            dishes=[(crepe, 2), (tart, 1)],
            created_at=datetime(2026, 1, 15, 10, 0),
            comp_whole=True,
        )

        summary = sales_service.sales_summary(session)
        assert summary["order_level_comp"] == "10.50"  # 6.00 + 4.50, its own figure
        by_dish = {row["dish"]: row for row in summary["by_dish"]}
        assert by_dish["Crêpe Classique"]["revenue"] == "6.00"  # the gross line, not netted
        assert by_dish["Tarte au Citron"]["revenue"] == "4.50"
        assert summary["total_revenue"] == "0.00"  # the fully comped order charged zero

    def test_the_identity_holds_on_a_ledger_mixing_both_paths_and_comp_scopes(self, session, chef, manager):
        """The design's reconciliation test: one ledger carrying both recording
        paths, a line comp, a whole-order comp, and a fully comped order (via
        its two line comps) — the identity `total_revenue = Σ dish revenue −
        order_level_comp` holds to the cent, and no dish figure goes negative
        (D3; the risk the two-path merge carries)."""
        crepe = _dish(session, "Crêpe Classique", 300)
        taco = _dish(session, "Taco", 550)
        tart = _dish(session, "Tarte au Citron", 450)
        _sale(  # the legacy path: no comps exist on it (D3)
            session, chef, lines=[(crepe, 2)], created_at=datetime(2026, 1, 15, 10, 0)
        )  # 6.00
        _comped_settlement_sale(  # the line-comp scope: taco's line, comped whole
            session, chef, manager, channel="counter", method="CARD",
            dishes=[(taco, 2)], created_at=datetime(2026, 1, 15, 11, 0),
            comp_line_indexes=[0],
        )  # charged 0.00
        _comped_settlement_sale(  # the whole-order scope
            session, chef, manager, channel="whatsapp", method="CASH",
            dishes=[(crepe, 1), (tart, 1)], created_at=datetime(2026, 1, 15, 12, 0),
            comp_whole=True,
        )  # charged 0.00, deduction 7.50
        _comped_settlement_sale(  # the fully comped order: both lines comped
            session, chef, manager, channel="uber_eats", method="PLATFORM",
            dishes=[(crepe, 1), (taco, 1)], created_at=datetime(2026, 1, 15, 13, 0),
            comp_line_indexes=[0, 1],
        )  # charged 0.00, no whole-order deduction

        summary = sales_service.sales_summary(session)
        by_dish = {row["dish"]: row for row in summary["by_dish"]}
        assert by_dish["Crêpe Classique"]["revenue"] == "9.00"  # 6.00 legacy + 3.00 gross + 0.00 netted
        assert by_dish["Crêpe Classique"]["plates"] == 4  # 2 + 1 + 1
        assert by_dish["Taco"]["revenue"] == "0.00"  # 11.00 and 5.50, both comped on their lines
        assert by_dish["Tarte au Citron"]["revenue"] == "4.50"  # gross: its order's comp was whole-order
        assert summary["order_level_comp"] == "7.50"
        assert summary["total_revenue"] == "6.00"  # 6.00 + 0.00 + 0.00 + 0.00
        assert summary["sale_count"] == 4

        total = Decimal(summary["total_revenue"])
        dishes = sum(Decimal(row["revenue"]) for row in summary["by_dish"])
        deduction = Decimal(summary["order_level_comp"])
        assert dishes - deduction == total  # the identity, to the cent
        assert all(Decimal(row["revenue"]) >= 0 for row in summary["by_dish"])
        assert deduction >= 0

    def test_a_fully_comped_scope_never_drives_a_dish_negative(self, session, chef, manager):
        """The no-negative pin: a dish whose window sales are all comped reads
        zero, never a negative figure — a line comp zeroes its dish's charge
        and a whole-order comp leaves the dish at its gross while the
        deduction carries the comp (the service refuses any comp beyond a
        scope's remainder, D3)."""
        crepe = _dish(session, "Crêpe Classique", 300)
        _comped_settlement_sale(
            session, chef, manager, channel="counter", method="CASH",
            dishes=[(crepe, 2)], created_at=datetime(2026, 1, 15, 10, 0),
            comp_line_indexes=[0],  # the line comp: the dish nets to zero here
        )
        _comped_settlement_sale(
            session, chef, manager, channel="counter", method="CASH",
            dishes=[(crepe, 1)], created_at=datetime(2026, 1, 15, 11, 0),
            comp_whole=True,  # the whole-order comp: the dish keeps its gross here
        )

        summary = sales_service.sales_summary(session)
        assert summary["by_dish"] == [{"dish": "Crêpe Classique", "plates": 3, "revenue": "3.00"}]
        assert summary["order_level_comp"] == "3.00"
        assert summary["total_revenue"] == "0.00"  # both orders charged zero
        assert all(Decimal(row["revenue"]) >= 0 for row in summary["by_dish"])
        assert Decimal(summary["order_level_comp"]) >= 0

    def test_rows_are_ordered_by_revenue_desc_with_dish_name_as_tie_break(self, session, chef):
        """The report's ordering rule: biggest revenue first, dish name as the
        tie-break — the same shape `_production_by_dish` answers (D3/D6)."""
        zesty = _dish(session, "Zesty Taco", 550)
        crepe = _dish(session, "Crêpe Classique", 300)
        baklava = _dish(session, "Baklava", 450)
        _sale(
            session, chef,
            lines=[(zesty, 2), (crepe, 3), (baklava, 2)],
            created_at=datetime(2026, 1, 15, 10, 0),
        )  # 11.00, then 9.00 and 9.00 tied

        summary = sales_service.sales_summary(session)
        assert [row["dish"] for row in summary["by_dish"]] == [
            "Zesty Taco",
            "Baklava",  # ties the crêpe at 9.00; the name decides
            "Crêpe Classique",
        ]
        assert [row["revenue"] for row in summary["by_dish"]] == ["11.00", "9.00", "9.00"]
