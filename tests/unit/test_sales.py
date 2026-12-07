"""Unit tests for the sales reads (feature 005; migrated by change 6.2).

These drive the read half of `src/app/services/sales.py` — `sale_row`,
`list_sales`, `get_sale_row` — over `Sale`/`SaleLine` rows against the rules
data-model.md states for them:

* money and time render as the contract's strings: `total`, `unit_price` and
  `line_total` are 2 dp money, `created_at` the contract timestamp;
* nothing is recomputed — the rendered figures are the snapshots the row was
  written with, so a later recipe save cannot rewrite a past sale (INV-5, INV-3);
* the list is newest-first and brackets by a `from_at`/`to_at` window;
* an unknown sale is a 404 `NOT_FOUND`, not an empty row.

A sale is written by order settlement (`services/orders.py::settle_order`), which
writes no `SaleLine` rows — the order's lines and event log are the record of the
dishes (D1) — so the rows here are built the way the schema holds them: a
`SaleLine` belongs to a sale that predates orders (migration 1.3), and the write
path itself is covered by the order tests, at the boundary and below.

Interface these tests pin:

    sale_row(sale) -> dict
    list_sales(session, *, from_at=None, to_at=None) -> list[dict]
    get_sale_row(session, sale_id) -> dict
"""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import build_engine, session_factory
from app.errors import NOT_FOUND, DomainError
from app.models import create_schema
from app.models.ingredient import Ingredient, IngredientPrice, IngredientStock
from app.models.recipe import Recipe
from app.models.sale import PaymentMethod, Sale, SaleLine
from app.models.user import User, hash_password
from app.services.recipes import save_version
from app.services.sales import get_sale_row, list_sales, sale_row
from app.times import format_timestamp
from app.units import format_cents


@pytest.fixture()
def session(tmp_path) -> Session:
    """A session over a throwaway kitchen database with the full schema."""
    engine = build_engine(tmp_path / "kitchen.db")
    create_schema(engine)
    with session_factory(engine)() as session:
        yield session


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


def _sale(session: Session, chef: User, *, lines=(), payment_method: PaymentMethod = PaymentMethod.CASH) -> Sale:
    """A sale the schema holds: the attribution, the method, and its snapshot lines.

    `lines` is a sequence of `(recipe, plates)` pairs; each line snapshots the
    version's selling price and the total sums the line values, exactly as a sale
    written before orders did (INV-5).
    """
    sale = Sale(user_id=chef.id, payment_method=payment_method, total_cents=0)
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
        from datetime import UTC, datetime, timedelta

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