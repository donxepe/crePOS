"""The sale recorder: one order, its snapshot prices, and its payment method
(feature 005; FR: record sales, charge the customer, register payment).

`record_sale` is the only write path. Every rule is checked before the first
row is written, inside one `BEGIN IMMEDIATE` transaction, so a refused order
leaves no sale, no lines and no payment record behind (conformance #3):

* `lines` is a non-empty list of `{recipe_id, plates}` with `plates` a whole
  number >= 1; repeated taps on the same dish merge into one line with the
  plate counts summed, because one dish appearing twice on a receipt would
  read as two dishes nobody ordered;
* `payment_method` is exactly one of `PaymentMethod` — a refusal names the set
  so the counter clerk can pick the right one;
* the dish must exist and have a saved version: a dish nobody has costed
  cannot be priced, and crePOS never invents a charge (FR-014's spirit);
* the sale is attributed to a real staff account (FR-003).

Prices are snapshots, never recomputed: the line pins the version in force at
sale time and copies its `selling_price_cents` (INV-3, INV-5), so saving a new
version with a new price afterwards cannot rewrite what a past customer was
charged — exactly as a production entry's cost cannot. Money here needs no
rounding rule (research R3): `unit_price_cents` is whole cents and `plates` is
a whole number, so `line_total_cents` is their exact product, and
`total_cents` sums the stored line values.

A sale touches no stock. Plates are deducted when they are made
(`services/production.py`, FR-008); the ticket this sale prints is what tells
the kitchen to make them, and logging production against it is the only
deduction path (INV-1).
"""

from collections.abc import Mapping, Sequence
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db import begin_immediate
from app.errors import NOT_FOUND, VALIDATION_ERROR, DomainError
from app.models import utc_now
from app.models.recipe import Recipe, RecipeVersion
from app.models.sale import PaymentMethod, Sale, SaleLine
from app.models.user import User
from app.times import format_timestamp
from app.units import format_cents, format_plates

PAYMENT_METHOD_NAMES = [method.value for method in PaymentMethod]


def _parse_payment_method(value: object) -> PaymentMethod:
    """The payment method as the enum the database stores, or a refusal naming the set."""
    if isinstance(value, PaymentMethod):
        return value
    if not isinstance(value, str):
        raise DomainError(
            VALIDATION_ERROR,
            f"payment_method must be one of {', '.join(PAYMENT_METHOD_NAMES)}, got {type(value).__name__} ({value!r})",
        )
    # Exact names, no case folding: the contract echoes the enum names and the UI
    # sends them verbatim, so "cash" is a client mistake worth naming back.
    try:
        return PaymentMethod[value.strip()]
    except KeyError:
        raise DomainError(
            VALIDATION_ERROR,
            f"payment_method {value!r} is not a form of payment crePOS records; "
            f"choose one of {', '.join(PAYMENT_METHOD_NAMES)}",
        ) from None


def _parse_lines(lines: object) -> dict[int, int]:
    """The ordered dishes as `{recipe_id: plates}`, with repeated dishes merged.

    Each line must carry a whole-number `recipe_id >= 1` and a whole-number
    `plates >= 1` (research R3: a plate is the smallest division of a dish). An
    empty order is refused — a sale that sold nothing is not a sale — and a
    malformed line is refused by position, so the clerk sees which tap went
    wrong.
    """
    if not isinstance(lines, Sequence) or isinstance(lines, (str, bytes)) or not lines:
        raise DomainError(
            VALIDATION_ERROR,
            "lines must be a non-empty list of {recipe_id, plates} objects — an order that sells nothing is not a sale",
        )

    plates_by_recipe: dict[int, int] = {}
    for position, line in enumerate(lines, start=1):
        if not isinstance(line, Mapping):
            raise DomainError(
                VALIDATION_ERROR,
                f"line {position} must be an object with recipe_id and plates, got {type(line).__name__}",
            )
        recipe_id = _whole_number(f"line {position} recipe_id", line.get("recipe_id"), minimum=1)
        plates = _whole_number(f"line {position} plates", line.get("plates"), minimum=1)
        plates_by_recipe[recipe_id] = plates_by_recipe.get(recipe_id, 0) + plates
    return plates_by_recipe


def _whole_number(name: str, value: object, *, minimum: int) -> int:
    """A field the contract stores as a whole number, validated before any write."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise DomainError(VALIDATION_ERROR, f"{name} must be a whole number, got {type(value).__name__} ({value!r})")
    if value < minimum:
        raise DomainError(VALIDATION_ERROR, f"{name} must be >= {minimum}, got {value}")
    return value


def record_sale(session: Session, lines: object, payment_method: object, *, user_id: int) -> Sale:
    """Record one order: `lines` of plates sold, paid by `payment_method` (feature 005).

    Returns the flushed `Sale` — pinned to the recipe versions in force at sale
    time (INV-3), with its snapshot line prices, its summed `total_cents` and
    its payment method. Raises `DomainError` and writes nothing at all when the
    order is refused: malformed lines or plate counts (400), unknown payment
    method (400, naming the allowed set), unknown dish (404), dish with no
    saved version (404, naming the dish), or unknown staff account (400,
    FR-003).
    """
    parsed_lines = _parse_lines(lines)
    method = _parse_payment_method(payment_method)

    with begin_immediate(session):
        if session.get(User, user_id) is None:
            raise DomainError(
                VALIDATION_ERROR,
                f"user {user_id} does not exist; every sale must be attributed (FR-003)",
            )

        # One instant for the whole order: the versions pinned, the prices
        # copied and the sale's timestamp are taken together, so the snapshot
        # lines and the sale row cannot disagree (INV-5).
        now = utc_now()
        planned: list[tuple[Recipe, RecipeVersion, int]] = []
        for recipe_id, plate_count in parsed_lines.items():
            recipe = session.get(Recipe, recipe_id)
            if recipe is None:
                raise DomainError(NOT_FOUND, f"recipe {recipe_id} does not exist")
            version = recipe.current_version
            if version is None:
                # A dish nobody has costed has no price to charge; refusing beats
                # inventing one (FR-014's spirit, and the production logger's rule).
                raise DomainError(
                    NOT_FOUND,
                    f"recipe {recipe.id} ({recipe.name}) has no saved version to sell — save a version "
                    "with a selling price on the recipe page first",
                )
            planned.append((recipe, version, plate_count))

        sale = Sale(
            user_id=user_id,
            created_at=now,
            payment_method=method,
            # INV-5 / research R3: the total sums the stored line values, and each
            # line value is the exact product of a whole-cent price and whole plates.
            total_cents=sum(version.selling_price_cents * plates for _, version, plates in planned),
        )
        session.add(sale)
        session.flush()  # sale.id keys every line

        for _, version, plate_count in planned:
            session.add(
                SaleLine(
                    sale_id=sale.id,
                    recipe_version_id=version.id,
                    plates=plate_count,
                    unit_price_cents=version.selling_price_cents,
                    line_total_cents=version.selling_price_cents * plate_count,
                )
            )

        return sale


def sale_row(sale: Sale) -> dict[str, object]:
    """One recorded sale, in the shape the API answers and the sales page prints.

    Nothing here is recomputed: `unit_price`, `line_total` and `total` are the
    snapshots the sale was written with, so a later recipe save cannot rewrite a
    past charge (INV-5, INV-3). Money renders as the contract's 2 dp strings
    (research R3); the version number printed on a line is the version the sale
    pinned.
    """
    return {
        "id": sale.id,
        "user": {
            "id": sale.user.id,
            "login_name": sale.user.login_name,
            "display_name": sale.user.display_name,
        },
        "created_at": format_timestamp(sale.created_at),
        "payment_method": sale.payment_method.value,
        "total": format_cents(sale.total_cents),
        "lines": [
            {
                "recipe_id": line.recipe_version.recipe_id,
                "recipe_name": line.recipe_version.recipe.name,
                "recipe_version_id": line.recipe_version_id,
                "version": line.recipe_version.version,
                "plates": line.plates,
                "unit_price": format_cents(line.unit_price_cents),
                "line_total": format_cents(line.line_total_cents),
            }
            for line in sale.lines
        ],
    }


def _sale_query():
    """The base query: sales with their user and lines loaded, dish joins ready."""
    return (
        select(Sale)
        .options(
            selectinload(Sale.user),
            selectinload(Sale.lines).joinedload(SaleLine.recipe_version).joinedload(RecipeVersion.recipe),
        )
    )


def list_sales(session: Session, *, from_at: datetime | None = None, to_at: datetime | None = None) -> list[dict[str, object]]:
    """Every recorded sale, newest first, optionally bracketed by a window (feature 005).

    The window is applied in the query, not by the caller, and both bounds are
    inclusive: `from_at` and `to_at` are instants in naive UTC, which is how
    `created_at` is stored (`app.models.utc_now`, `app.times`). Lines and dishes
    are loaded with the sales, so the list renders without a query per row.
    """
    query = _sale_query()
    if from_at is not None:
        query = query.where(Sale.created_at >= from_at)
    if to_at is not None:
        query = query.where(Sale.created_at <= to_at)

    rows = session.execute(query.order_by(Sale.created_at.desc(), Sale.id.desc())).scalars()
    return [sale_row(sale) for sale in rows]


def get_sale_row(session: Session, sale_id: int) -> dict[str, object]:
    """One recorded sale by id, in the same shape the list answers (feature 005)."""
    sale = session.execute(
        _sale_query().where(Sale.id == sale_id)
    ).scalar_one_or_none()
    if sale is None:
        raise DomainError(NOT_FOUND, f"sale {sale_id} does not exist")
    return sale_row(sale)


def get_sale(session: Session, sale_id: int) -> Sale:
    """The `Sale` row with its lines and dish joins loaded, or a 404 refusal.

    The ticket page needs the row itself (not the money-rendered dict): a
    kitchen ticket prints dishes and plate counts, never prices.
    """
    sale = session.execute(_sale_query().where(Sale.id == sale_id)).scalar_one_or_none()
    if sale is None:
        raise DomainError(NOT_FOUND, f"sale {sale_id} does not exist")
    return sale


def ticket_lines(sale: Sale) -> list[dict[str, object]]:
    """The dishes a kitchen ticket must show: name, plates, and no modifiers.

    A ticket is a work order, not a bill — no money figure appears on it, so a
    kitchen cannot see (or leak) what a customer was charged. Plate counts
    render as whole numbers (`app.units.format_plates`). A sale records no
    modifier selections, so every line's `modifiers` is empty: the modifiers
    a kitchen works from ride on the order's ticket (5.3), which renders the
    same line shape with the selections filled in.
    """
    return [
        {
            "recipe_name": line.recipe_version.recipe.name,
            "plates": format_plates(line.plates),
            "modifiers": [],
        }
        for line in sale.lines
    ]
