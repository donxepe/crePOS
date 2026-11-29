"""Unit tests for recording sales (feature 005; tests first — Principle II).

These drive `src/app/services/sales.py::record_sale` and the `Sale`/`SaleLine`
rows it writes against the rules data-model.md states for them:

* price snapshot — `unit_price_cents` is the recipe version's `selling_price_cents`
  at sale time and `line_total_cents` is that price times the plate count (exact
  integer money, research R3); a later `save_version` with a new price cannot
  rewrite a past sale, exactly as a production entry cannot (INV-5, INV-3);
* `total_cents` sums the already-rounded line values — here the line values are
  already whole cents, so the total is their sum, never a re-multiplication of
  the raw price by a re-read plate count;
* attribution — every sale carries the staff member who recorded it (FR-003),
  and an unknown user is refused before any row is written;
* input rules — `plates` is a whole number >= 1, `payment_method` is one of
  CASH/CARD/TRANSFER, `lines` is non-empty, duplicate dishes merge into one
  line (tapping the same dish twice is one line with the plate count summed),
  and a dish with no saved version cannot be sold;
* conformance #3 — every refusal writes nothing at all.

Interface these tests pin (RED until the model and service exist):

    record_sale(session, lines, payment_method, *, user_id) -> Sale
    sale_row(sale) -> dict
    list_sales(session, *, from_at=None, to_at=None) -> list[dict]
    get_sale_row(session, sale_id) -> dict

`lines` is a sequence of `{"recipe_id": int, "plates": int}` mappings. The sale
carries `id`, `user_id`, `payment_method`, `total_cents`, `created_at`; its lines
carry `recipe_version_id`, `plates`, `unit_price_cents`, `line_total_cents`.
"""

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import build_engine, session_factory
from app.errors import NOT_FOUND, VALIDATION_ERROR, DomainError
from app.models import create_schema
from app.models.ingredient import Ingredient, IngredientPrice, IngredientStock
from app.models.recipe import Recipe
from app.models.sale import PaymentMethod, Sale, SaleLine
from app.models.user import User, hash_password
from app.services.recipes import save_version
from app.services.sales import get_sale_row, list_sales, record_sale, sale_row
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


def _sale_count(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(Sale)) or 0


class TestRecordSale:
    def test_records_plates_and_charges_the_snapshot_price(self, session, chef):
        crepe = _dish(session, "Crêpe Classique", 300)
        sale = record_sale(
            session, [{"recipe_id": crepe.id, "plates": 2}], "CASH", user_id=chef.id
        )
        assert sale.id is not None
        assert sale.payment_method is PaymentMethod.CASH
        assert sale.user_id == chef.id
        assert sale.total_cents == 600  # 2 plates x 3.00, exact integer money
        assert len(sale.lines) == 1
        line = sale.lines[0]
        assert line.recipe_version_id == crepe.current_version_id
        assert line.plates == 2
        assert line.unit_price_cents == 300
        assert line.line_total_cents == 600

    def test_selling_a_newer_version_snapshots_the_new_price(self, session, chef):
        crepe = _dish(session, "Crêpe Classique", 300)
        save_version(
            session,
            crepe.id,
            plates_per_batch=10,
            selling_price_cents=450,
            lines=[{"ingredient_id": crepe.current_version.lines[0].ingredient_id, "quantity_per_batch": 100_000}],
        )
        session.commit()
        sale = record_sale(session, [{"recipe_id": crepe.id, "plates": 1}], "CARD", user_id=chef.id)
        assert sale.lines[0].recipe_version_id != crepe.versions[0].id
        assert sale.lines[0].unit_price_cents == 450
        assert sale.total_cents == 450

    def test_a_later_price_change_cannot_rewrite_a_past_sale(self, session, chef):
        crepe = _dish(session, "Crêpe Classique", 300)
        sale = record_sale(session, [{"recipe_id": crepe.id, "plates": 2}], "CASH", user_id=chef.id)
        save_version(
            session,
            crepe.id,
            plates_per_batch=10,
            selling_price_cents=900,
            lines=[{"ingredient_id": crepe.current_version.lines[0].ingredient_id, "quantity_per_batch": 100_000}],
        )
        session.commit()
        assert sale.total_cents == 600
        assert sale_row(sale)["total"] == "6.00"

    def test_multiple_dishes_sum_into_the_total(self, session, chef):
        crepe = _dish(session, "Crêpe Classique", 300)
        taco = _dish(session, "Taco", 550)
        sale = record_sale(
            session,
            [{"recipe_id": crepe.id, "plates": 2}, {"recipe_id": taco.id, "plates": 1}],
            "TRANSFER",
            user_id=chef.id,
        )
        assert sale.payment_method is PaymentMethod.TRANSFER
        assert sale.total_cents == 2 * 300 + 550
        assert sum(line.line_total_cents for line in sale.lines) == sale.total_cents

    def test_duplicate_dishes_merge_into_one_line(self, session, chef):
        crepe = _dish(session, "Crêpe Classique", 300)
        sale = record_sale(
            session,
            [{"recipe_id": crepe.id, "plates": 1}, {"recipe_id": crepe.id, "plates": 3}],
            "CASH",
            user_id=chef.id,
        )
        assert len(sale.lines) == 1
        assert sale.lines[0].plates == 4
        assert sale.total_cents == 1200

    def test_rejects_empty_lines(self, session, chef):
        with pytest.raises(DomainError) as refused:
            record_sale(session, [], "CASH", user_id=chef.id)
        assert refused.value.code == VALIDATION_ERROR
        assert _sale_count(session) == 0

    def test_rejects_a_line_missing_a_field(self, session, chef):
        crepe = _dish(session, "Crêpe Classique", 300)
        for bad in ({"recipe_id": crepe.id}, {"plates": 1}, {"recipe_id": "x", "plates": 1}):
            with pytest.raises(DomainError) as refused:
                record_sale(session, [bad], "CASH", user_id=chef.id)
            assert refused.value.code == VALIDATION_ERROR
        assert _sale_count(session) == 0

    @pytest.mark.parametrize("plates", [0, -1, 1.5, True, "two"])
    def test_rejects_a_plate_count_that_is_not_a_whole_number_at_least_one(self, session, chef, plates):
        crepe = _dish(session, "Crêpe Classique", 300)
        with pytest.raises(DomainError) as refused:
            record_sale(session, [{"recipe_id": crepe.id, "plates": plates}], "CASH", user_id=chef.id)
        assert refused.value.code == VALIDATION_ERROR
        assert _sale_count(session) == 0

    @pytest.mark.parametrize("method", ["", "cash", "PAYPAL", 7, None])
    def test_rejects_a_payment_method_outside_the_allowed_set(self, session, chef, method):
        crepe = _dish(session, "Crêpe Classique", 300)
        with pytest.raises(DomainError) as refused:
            record_sale(session, [{"recipe_id": crepe.id, "plates": 1}], method, user_id=chef.id)
        assert refused.value.code == VALIDATION_ERROR
        # The refusal names the set a cook can pick from.
        for name in ("CASH", "CARD", "TRANSFER"):
            assert name in refused.value.message
        assert _sale_count(session) == 0

    def test_rejects_an_unknown_recipe(self, session, chef):
        with pytest.raises(DomainError) as refused:
            record_sale(session, [{"recipe_id": 999, "plates": 1}], "CASH", user_id=chef.id)
        assert refused.value.code == NOT_FOUND
        assert _sale_count(session) == 0

    def test_refuses_a_dish_with_no_saved_version(self, session, chef):
        recipe = Recipe(name="Not costed yet")
        session.add(recipe)
        session.commit()
        with pytest.raises(DomainError) as refused:
            record_sale(session, [{"recipe_id": recipe.id, "plates": 1}], "CASH", user_id=chef.id)
        assert refused.value.code == NOT_FOUND
        assert _sale_count(session) == 0

    def test_rejects_an_unknown_user(self, session):
        crepe = _dish(session, "Crêpe Classique", 300)
        with pytest.raises(DomainError) as refused:
            record_sale(session, [{"recipe_id": crepe.id, "plates": 1}], "CASH", user_id=42)
        assert refused.value.code == VALIDATION_ERROR
        assert _sale_count(session) == 0


class TestRendering:
    def test_sale_row_renders_money_and_timestamps_as_contract_strings(self, session, chef):
        crepe = _dish(session, "Crêpe Classique", 300)
        taco = _dish(session, "Taco", 550)
        sale = record_sale(
            session,
            [{"recipe_id": crepe.id, "plates": 2}, {"recipe_id": taco.id, "plates": 1}],
            "CARD",
            user_id=chef.id,
        )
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
        first = record_sale(session, [{"recipe_id": crepe.id, "plates": 1}], "CASH", user_id=chef.id)
        second = record_sale(session, [{"recipe_id": crepe.id, "plates": 2}], "CARD", user_id=chef.id)
        rows = list_sales(session)
        assert [row["id"] for row in rows] == [second.id, first.id]

    def test_list_sales_brackets_by_window(self, session, chef):
        from datetime import UTC, datetime, timedelta

        crepe = _dish(session, "Crêpe Classique", 300)
        sale = record_sale(session, [{"recipe_id": crepe.id, "plates": 1}], "CASH", user_id=chef.id)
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
        sale = record_sale(session, [{"recipe_id": crepe.id, "plates": 3}], "CASH", user_id=chef.id)
        assert session.scalar(
            select(SaleLine).where(SaleLine.sale_id == sale.id, SaleLine.recipe_version_id == sale.lines[0].recipe_version_id)
        ) is not None
