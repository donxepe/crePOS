"""The order-intake recorder: one channel, its snapshotted lines, and the
`received` state every order starts in (order-lifecycle spec; design D1, D2, D4).

`intake_order` is the only write path into the order tables. Every rule is
checked before the first row is written, inside one `BEGIN IMMEDIATE`
transaction, so a refused intake leaves no order, no lines and no events
behind — the conformance #3 rule `record_sale` established, carried onto the
mutable unit of work:

* `channel` is exactly one of `OrderChannel` — `whatsapp`, `uber_eats`, or
  `counter` (D4, stored not inferred); a refusal names the allowed set;
* `lines` is a non-empty list of `{recipe_id, plates}` with `plates` a whole
  number >= 1 — an order with no dish lines is not an order, and a plate is
  the smallest division of a dish (research R3);
* the dish must exist and have a saved version: the line snapshots the
  version in force at intake and its `selling_price_cents` (INV-3, INV-5),
  and crePOS never invents a charge for a dish nobody has costed;
* the order is attributed to the submitting staff account (FR-003's rule,
  onto the order).

Unlike a `Sale` — a receipt, where the same dish twice would read as two
dishes nobody ordered — intake does not merge repeated dishes: an order is
mutable work, and the same version can legitimately appear twice with
different selections ("no onions" and "extra cheese", 5.1). Each submitted
line becomes one `OrderLine`.

The order starts in `received` (D2); no `OrderEvent` is appended — the event
log records transitions (3.3), and intake is not one. Revenue stays a
separate record (D1): nothing here writes a `Sale`; settlement happens when
the order reaches `paid` (3.6).
"""

from collections.abc import Mapping, Sequence

from sqlalchemy.orm import Session

from app.db import begin_immediate
from app.errors import NOT_FOUND, VALIDATION_ERROR, DomainError
from app.models import utc_now
from app.models.order import Order, OrderChannel, OrderLine, OrderStatus
from app.models.recipe import Recipe, RecipeVersion
from app.models.user import User

CHANNEL_NAMES = [channel.value for channel in OrderChannel]


def _parse_channel(value: object) -> OrderChannel:
    """The channel as the enum the database stores, or a refusal naming the set."""
    if isinstance(value, OrderChannel):
        return value
    if not isinstance(value, str):
        raise DomainError(
            VALIDATION_ERROR,
            f"channel must be one of {', '.join(CHANNEL_NAMES)}, got {type(value).__name__} ({value!r})",
        )
    # Exact spec names, no case folding: the contract echoes the channel values
    # and the intake screen sends them verbatim, so "WhatsApp" is a client
    # mistake worth naming back.
    try:
        return OrderChannel(value.strip())
    except ValueError:
        raise DomainError(
            VALIDATION_ERROR,
            f"channel {value!r} is not an order channel crePOS records; "
            f"choose one of {', '.join(CHANNEL_NAMES)}",
        ) from None


def _parse_lines(lines: object) -> list[tuple[int, int]]:
    """The ordered dish lines as `[(recipe_id, plates)]`, one line per tap.

    Each line must carry a whole-number `recipe_id >= 1` and a whole-number
    `plates >= 1` (research R3: a plate is the smallest division of a dish).
    An empty order is refused — an order that sells nothing is not an order —
    and a malformed line is refused by position, so the clerk sees which tap
    went wrong.
    """
    if not isinstance(lines, Sequence) or isinstance(lines, (str, bytes)) or not lines:
        raise DomainError(
            VALIDATION_ERROR,
            "lines must be a non-empty list of {recipe_id, plates} objects — an order with no dish lines is not an order",
        )

    parsed: list[tuple[int, int]] = []
    for position, line in enumerate(lines, start=1):
        if not isinstance(line, Mapping):
            raise DomainError(
                VALIDATION_ERROR,
                f"line {position} must be an object with recipe_id and plates, got {type(line).__name__}",
            )
        recipe_id = _whole_number(f"line {position} recipe_id", line.get("recipe_id"), minimum=1)
        plates = _whole_number(f"line {position} plates", line.get("plates"), minimum=1)
        parsed.append((recipe_id, plates))
    return parsed


def _whole_number(name: str, value: object, *, minimum: int) -> int:
    """A field the contract stores as a whole number, validated before any write."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise DomainError(VALIDATION_ERROR, f"{name} must be a whole number, got {type(value).__name__} ({value!r})")
    if value < minimum:
        raise DomainError(VALIDATION_ERROR, f"{name} must be >= {minimum}, got {value}")
    return value


def intake_order(session: Session, channel: object, lines: object, *, user_id: int) -> Order:
    """Record one intake: `channel` carrying `lines` of plates, submitted by `user_id`.

    Returns the flushed `Order` in the `received` state — pinned to the recipe
    versions in force at intake (INV-3), with its snapshot line prices and
    their exact `line_total_cents` (INV-5). Raises `DomainError` and writes
    nothing at all when the intake is refused: an unknown channel (400, naming
    the allowed set), empty or malformed lines or a plate count below one
    (400), an unknown dish (404), a dish with no saved version (404, naming
    the dish), or an unknown staff account (400, FR-003).
    """
    parsed_channel = _parse_channel(channel)
    parsed_lines = _parse_lines(lines)

    with begin_immediate(session):
        if session.get(User, user_id) is None:
            raise DomainError(
                VALIDATION_ERROR,
                f"user {user_id} does not exist; every order must be attributed (FR-003)",
            )

        # One instant for the whole order: the versions pinned and the order's
        # timestamp are taken together, so the snapshot lines and the order row
        # cannot disagree (INV-5). Every line is resolved before the first row
        # is written, so a refusal halfway through the list leaves nothing.
        now = utc_now()
        planned: list[tuple[RecipeVersion, int]] = []
        for recipe_id, plate_count in parsed_lines:
            recipe = session.get(Recipe, recipe_id)
            if recipe is None:
                raise DomainError(NOT_FOUND, f"recipe {recipe_id} does not exist")
            version = recipe.current_version
            if version is None:
                # A dish nobody has costed has no price to snapshot; refusing
                # beats inventing one (FR-014's spirit, and record_sale's rule).
                raise DomainError(
                    NOT_FOUND,
                    f"recipe {recipe.id} ({recipe.name}) has no saved version to price — "
                    "save a version with a selling price on the recipe page first",
                )
            planned.append((version, plate_count))

        order = Order(
            channel=parsed_channel,
            status=OrderStatus.RECEIVED,  # D2: every order starts here
            user_id=user_id,
            created_at=now,
        )
        session.add(order)
        session.flush()  # order.id keys every line

        for version, plate_count in planned:
            session.add(
                OrderLine(
                    order_id=order.id,
                    recipe_version_id=version.id,
                    plates=plate_count,
                    unit_price_cents=version.selling_price_cents,
                    # exact: a whole-cent price times whole plates (research R3)
                    line_total_cents=version.selling_price_cents * plate_count,
                )
            )

        return order