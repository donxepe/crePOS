"""The order lifecycle service: intake, the edits an open order allows, and
its forward transitions (order-lifecycle spec; design D1, D2, D4, D7).

`intake_order` is the recorder: one channel, its snapshotted lines, and the
`received` state every order starts in (D2, D4). While the order is
`received` or `accepted`, its dish lines stay editable — `add_order_line`,
`adjust_order_line`, and `remove_order_line` carry 008's edit behavior onto
the server-side order (D7); at `fired` they freeze, and post-firing
adjustment is limited to the manager-gated comp and cancellation (3.4, 3.5).

Every rule is checked before the first row is written, inside one `BEGIN IMMEDIATE`
transaction, so a refused operation leaves no order, no lines and no events
behind — the conformance #3 rule the sales record was built on, carried onto the
mutable unit of work:

* `channel` is exactly one of `OrderChannel` — `whatsapp`, `uber_eats`, or
  `counter` (D4, stored not inferred); a refusal names the allowed set;
* `lines` is a non-empty list of `{recipe_id, plates, modifiers?}` with
  `plates` a whole number >= 1 — an order with no dish lines is not an order,
  and a plate is the smallest division of a dish (research R3);
* the dish must exist and have a saved version: the line snapshots the
  version in force at intake and its `selling_price_cents` (INV-3, INV-5),
  and crePOS never invents a charge for a dish nobody has costed;
* the order is attributed to the submitting staff account (FR-003's rule,
  onto the order).

Edits follow the same rules inside the edit window (D7):

* an edit is allowed only while the order is `received` or `accepted`; a
  frozen order — `fired` onward, and `cancelled` — is refused, naming the
  window;
* an added line snapshots the version in force at the moment it is added,
  exactly as intake does (INV-3, INV-5);
* adjusting a line changes only its plate count: the line keeps the price
  snapshot taken when it was recorded, and its `line_total_cents` is
  recomputed from that snapshot and the selections' snapshotted deltas
  (research R3);
* a plate count is a whole number >= 1 on both add and adjust;
* an edit is not a transition: no `OrderEvent` is appended — the log records
  transitions (3.3).

Transitions follow the state machine (D2): `transition_order` moves an
order one step at a time along `received → accepted → fired → ready →
handed_off → paid → closed`, and refuses anything else — a skipped state,
a backward move, a repeat of the current state, or any move from the
terminal `cancelled` or `closed`. Each allowed step appends exactly one
`OrderEvent` — actor, from→to, timestamp — in the same `BEGIN IMMEDIATE`
transaction as the state change, the append-only pattern `StockMovement`
established, so the log is the audit trail behind `Order.status` and a
refusal leaves both untouched. The move to `paid` is the one exception: it
is settlement's (3.6), so `transition_order` refuses `paid` as a target, as
it refuses `cancelled`.

Cancellation is not a transition: it is `cancel_order`'s operation (3.4),
and it carries what a forward transition does not — a required reason and
a permission gate. An order that has not reached `handed_off` can be
cancelled: a clerk cancels only before the order is `fired`; at or after
`fired` only a manager can (D3); at or after `handed_off` the order is the
customer's and cancellation is refused, as it is from the terminal
`cancelled`. The reason is required free text — a cancellation without one
is refused — and the appended `OrderEvent` records the reason, the actor,
and the from→cancelled states in the same transaction as the state change.

Comp is not a transition and not a line mutation: it is `comp_order`'s
operation (3.5), manager-gated (D3), and it zeroes the charge of a scope —
one line, or the whole order — while the order is unpaid. A comp appends
exactly one `OrderEvent` carrying the comped scope — the line, or the whole
order when `comp_order_line_id` is null — and the amount it zeroes (D5), in
the same `BEGIN IMMEDIATE` transaction; the lines keep their intake
snapshots (INV-5), and the charged total — the sum of line totals minus the
sum of comp amounts, `charged_total_cents` — is what settlement (3.6)
writes onto the `Sale`. A comped line is frozen against the edit window
(D7): its charge is recorded in the log, so it can be neither adjusted nor
removed. Comping is refused once the order is `paid` (the spec's scenario)
— and from `closed` and `cancelled` — and a scope already fully comped is
refused, so the charged total never goes negative.

Unlike a `Sale` — a receipt, where the same dish twice would read as two
dishes nobody ordered — intake does not merge repeated dishes: an order is
mutable work, and the same version can legitimately appear twice with
different selections ("no onions" and "extra cheese", 5.1). Each submitted
line becomes one `OrderLine`.

Modifier selections ride on the lines (5.1, order-modifiers spec): a line may
carry `modifiers` — the ids of the options the customer selected — and every
selection is recorded as an `OrderLineModifier` snapshotting the option's price
delta at intake (INV-5), so a later change to the option can never rewrite the
recorded line. The deltas join the line's charge per plate:
`line_total_cents` is `(unit_price_cents + Σ deltas) × plates`, which is why a
+50-cent option raises the charged total and a zero-delta option — "No onions"
— leaves it unchanged, and why a comped line zeroes the whole charge including
its extras (3.5). An option must be one the dish offers right now: a line can
only select the options of the groups its dish references (D2/D3) — the same
set the intake picker renders from — and hidden entries drop out of new orders
(D4).

Intake starts the order in `received` (D2) and appends no `OrderEvent`;
edits likewise append none. The log records transitions: `transition_order`
appends exactly one event per allowed step (3.3). Revenue stays a separate
record (D1): settlement is `settle_order`'s operation (3.6), and it is the
only way an order reaches `paid`. Settlement writes the `Sale` that
references the order, carrying the charged amount — `charged_total_cents`,
the sum of line totals minus the sum of comp amounts (D5) — and the payment
method the channel settles with (D5): `CASH`, `CARD`, or `TRANSFER` for a
`whatsapp` or `counter` order, `PLATFORM` for an `uber_eats` order, which
names no method because the platform collects the money. In the same
`BEGIN IMMEDIATE` transaction the order moves `handed_off → paid` and
exactly one `OrderEvent` is appended (D2). Only an order in `handed_off`
can be settled: `paid` and `closed` are already settled, `cancelled` is
terminal, and an order that has not been handed off cannot be paid — every
refusal leaves the order, its log, and the Sale table untouched.

The read side (4.1–4.2) renders orders for the API and the intake screen:
`order_row` answers one order in the shape every order endpoint returns —
its channel, state, submitting clerk, snapshot lines, event log, and the
charged total `charged_total_cents` computes — and `list_orders` (newest
first, optionally filtered by channel and state), `get_order_row` (one
order by id, 404 when unknown), and `open_order_row` (the clerk's open
order, found by account — never by session — so a page reload and a
session expiry with signing in again both restore it, D8) answer through
that same renderer, so the order a client reads and the order a clerk
sees cannot disagree.

The kitchen's read is the ticket (5.3, order-modifiers spec): `get_order`
fetches the order row itself — the ticket page needs the row, not the
money-rendered dict — and `order_ticket_lines` renders what the kitchen
ticket prints: per line, the dish, its plate count, and the modifier
options selected on it. A ticket is a work order, not a bill, so no money
figure — no unit price, no delta, no total — appears on it.
"""

from collections.abc import Mapping, Sequence

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.db import begin_immediate
from app.errors import NOT_FOUND, VALIDATION_ERROR, DomainError
from app.models import utc_now
from app.models.modifier import ModifierGroup, ModifierOption
from app.models.order import (
    Order,
    OrderChannel,
    OrderEvent,
    OrderLine,
    OrderLineModifier,
    OrderStatus,
)
from app.models.recipe import Recipe, RecipeModifierGroup, RecipeVersion
from app.models.sale import PaymentMethod, Sale
from app.models.user import User, UserRole
from app.times import format_timestamp
from app.units import format_cents, format_plates

CHANNEL_NAMES = [channel.value for channel in OrderChannel]

EDITABLE_ORDER_STATUSES: tuple[OrderStatus, ...] = (OrderStatus.RECEIVED, OrderStatus.ACCEPTED)

# The spec's cancellation window (3.4): an order that has not reached
# `handed_off` can be cancelled — at or after handing off, the order is
# the customer's and cancellation is refused.
CANCELLABLE_ORDER_STATUSES: tuple[OrderStatus, ...] = (
    OrderStatus.RECEIVED,
    OrderStatus.ACCEPTED,
    OrderStatus.FIRED,
    OrderStatus.READY,
)
# The clerk's boundary inside that window: a clerk cancels only before the
# order is `fired`; at or after `fired`, only a manager can (D3).
CLERK_CANCELLABLE_ORDER_STATUSES: tuple[OrderStatus, ...] = (
    OrderStatus.RECEIVED,
    OrderStatus.ACCEPTED,
)

# The spec's comp window (3.5): a comp zeroes the charge of an unpaid order,
# so every state before `paid` takes one; `paid` and `closed` are settled and
# `cancelled` is terminal, so a comp is refused from all three.
UNPAID_ORDER_STATUSES: tuple[OrderStatus, ...] = (
    OrderStatus.RECEIVED,
    OrderStatus.ACCEPTED,
    OrderStatus.FIRED,
    OrderStatus.READY,
    OrderStatus.HANDLED_OFF,
)

# The intake screen's working window (6.1, D8): every state an order is in
# while the clerk is still working it — from intake until it is settled,
# cancelled, or closed. The screen builds and edits the order while it is in
# the edit window (`received`/`accepted`) and keeps offering its lifecycle
# operations — fire, cancel, comp, settle — until it settles.
IN_PROGRESS_ORDER_STATUSES: tuple[OrderStatus, ...] = (
    OrderStatus.RECEIVED,
    OrderStatus.ACCEPTED,
    OrderStatus.FIRED,
    OrderStatus.READY,
    OrderStatus.HANDLED_OFF,
)

# D2: the allowed forward path — one step at a time. `cancelled` is terminal
# and reachable only through cancellation (3.4), never through a transition.
FORWARD_PATH: tuple[OrderStatus, ...] = (
    OrderStatus.RECEIVED,
    OrderStatus.ACCEPTED,
    OrderStatus.FIRED,
    OrderStatus.READY,
    OrderStatus.HANDLED_OFF,
    OrderStatus.PAID,
    OrderStatus.CLOSED,
)
FORWARD_PATH_NAMES = " → ".join(status.value for status in FORWARD_PATH)
STATUS_NAMES = [status.value for status in OrderStatus]

# D5: the payment methods each channel settles with. `whatsapp` and `counter`
# keep CASH/CARD/TRANSFER; PLATFORM is the uber_eats settlement method only,
# and an uber_eats order that names no method settles as PLATFORM — the
# platform collects the money, the clerk only records that it did.
CHANNEL_PAYMENT_METHODS: dict[OrderChannel, tuple[PaymentMethod, ...]] = {
    OrderChannel.WHATSAPP: (PaymentMethod.CASH, PaymentMethod.CARD, PaymentMethod.TRANSFER),
    OrderChannel.COUNTER: (PaymentMethod.CASH, PaymentMethod.CARD, PaymentMethod.TRANSFER),
    OrderChannel.UBER_EATS: (PaymentMethod.PLATFORM,),
}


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


def _parse_lines(lines: object) -> list[tuple[int, int, list[int]]]:
    """The ordered dish lines as `[(recipe_id, plates, modifier_option_ids)]`, one line per tap.

    Each line must carry a whole-number `recipe_id >= 1` and a whole-number
    `plates >= 1` (research R3: a plate is the smallest division of a dish).
    A line may carry `modifiers` (5.1) — the ids of the modifier options the
    customer selected; shape and whole-numberness are checked here, while
    whether each option exists and is one the dish offers is
    resolved inside the transaction, like a line's recipe id. An empty order
    is refused — an order that sells nothing is not an order — and a malformed
    line is refused by position, so the clerk sees which tap went wrong.
    """
    if not isinstance(lines, Sequence) or isinstance(lines, (str, bytes)) or not lines:
        raise DomainError(
            VALIDATION_ERROR,
            "lines must be a non-empty list of {recipe_id, plates} objects — an order with no dish lines is not an order",
        )

    parsed: list[tuple[int, int, list[int]]] = []
    for position, line in enumerate(lines, start=1):
        if not isinstance(line, Mapping):
            raise DomainError(
                VALIDATION_ERROR,
                f"line {position} must be an object with recipe_id and plates, got {type(line).__name__}",
            )
        recipe_id = _whole_number(f"line {position} recipe_id", line.get("recipe_id"), minimum=1)
        plates = _whole_number(f"line {position} plates", line.get("plates"), minimum=1)
        selections = _parse_modifier_ids(line.get("modifiers"), name=f"line {position} modifiers")
        parsed.append((recipe_id, plates, selections))
    return parsed


def _parse_modifier_ids(value: object, *, name: str) -> list[int]:
    """A line's modifier selections as option ids, optional and in tap order.

    `modifiers` is a list of whole-number `modifier_option_id`s >= 1 (5.1):
    the options the customer selected for this dish. A line with none simply
    carries none. Shape and whole-numberness are checked here; whether each
    option exists and is one the dish offers is resolved inside
    the transaction, like a line's recipe id.
    """
    if value is None:
        return []
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise DomainError(
            VALIDATION_ERROR,
            f"{name} must be a list of modifier option ids, got {type(value).__name__} ({value!r})",
        )
    return [
        _whole_number(f"{name} {position}", item, minimum=1) for position, item in enumerate(value, start=1)
    ]


def _whole_number(name: str, value: object, *, minimum: int) -> int:
    """A field the contract stores as a whole number, validated before any write."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise DomainError(VALIDATION_ERROR, f"{name} must be a whole number, got {type(value).__name__} ({value!r})")
    if value < minimum:
        raise DomainError(VALIDATION_ERROR, f"{name} must be >= {minimum}, got {value}")
    return value


def _resolve_priced_version(session: Session, recipe_id: object) -> RecipeVersion:
    """The version in force for `recipe_id`, or the refusal that names it.

    The dish must exist and have a saved version: the line snapshots the
    version in force at the moment it is recorded and its
    `selling_price_cents` (INV-3, INV-5) — a dish nobody has costed has no
    price to snapshot, and refusing beats inventing one (FR-014's spirit, and
    the sales record's rule).
    """
    recipe = session.get(Recipe, recipe_id)
    if recipe is None:
        raise DomainError(NOT_FOUND, f"recipe {recipe_id} does not exist")
    version = recipe.current_version
    if version is None:
        raise DomainError(
            NOT_FOUND,
            f"recipe {recipe.id} ({recipe.name}) has no saved version to price — "
            "save a version with a selling price on the recipe page first",
        )
    return version


def _offered_option_ids(session: Session, recipe_id: int) -> set[int]:
    """The option ids the dish offers right now: the visible options of its
    referenced, visible groups (shared-topping-catalog D2/D3/D4) — the same set
    `recipe_toppings` returns and the intake picker renders from, so a line can
    only select what the screen presented."""
    return set(
        session.scalars(
            select(ModifierOption.id)
            .join(ModifierGroup, ModifierOption.modifier_group_id == ModifierGroup.id)
            .join(RecipeModifierGroup, RecipeModifierGroup.modifier_group_id == ModifierGroup.id)
            .where(RecipeModifierGroup.recipe_id == recipe_id)
            .where(ModifierGroup.hidden.is_(False), ModifierOption.hidden.is_(False))
        )
    )


def _resolve_selections(
    session: Session,
    version: RecipeVersion,
    option_ids: Sequence[int],
    *,
    line_name: str,
) -> list[tuple[ModifierOption, int]]:
    """The selected option ids as `(option, snapshotted delta)` pairs, or the refusal.

    Every option must exist and be one the dish offers right now (D2/D3): a line
    can only select the options of the groups its dish references — the same set
    the intake picker renders from — and a hidden entry drops out of new orders
    (D4), so an option of a group the dish does not reference, or one the catalog
    hides, is not this line's to select. The delta is read here and snapshotted
    onto the selection row, so a later change to the option can never rewrite
    the recorded line (INV-5). The same option twice on one line is refused: a
    selection is a choice, not a quantity.
    """
    offered = _offered_option_ids(session, version.recipe_id)
    resolved: list[tuple[ModifierOption, int]] = []
    seen: set[int] = set()
    for option_id in option_ids:
        option = session.get(ModifierOption, option_id)
        if option is None:
            raise DomainError(NOT_FOUND, f"modifier option {option_id} does not exist")
        if option_id not in offered:
            raise DomainError(
                NOT_FOUND,
                f"{line_name} selects modifier option {option_id} ({option.name}), which recipe "
                f"{version.recipe_id} does not offer — a line can only select the options of the "
                "groups its dish references",
            )
        if option_id in seen:
            raise DomainError(
                VALIDATION_ERROR,
                f"{line_name} selects modifier option {option_id} ({option.name}) more than once — "
                "a selection is a choice, not a quantity",
            )
        seen.add(option_id)
        resolved.append((option, option.price_delta_cents))
    return resolved


def _line_total_cents(unit_price_cents: int, selections: Sequence[tuple[ModifierOption, int]], plates: int) -> int:
    """A line's whole charge: the unit price plus the selections' snapshotted
    deltas, times the plates (5.1) — exact, because every factor is an integer
    (research R3). The deltas are the resolved selections' snapshots, so the
    total is computed from what the line records, never from the catalog.
    """
    return (unit_price_cents + sum(delta for _option, delta in selections)) * plates


def _editable_order(session: Session, order_id: object) -> Order:
    """The order whose dish lines may still be edited, or the refusal.

    D7: lines are editable while the order is `received` or `accepted`; at
    `fired` they are frozen, and post-firing adjustment is limited to the
    manager-gated comp and cancellation (3.4, 3.5). `cancelled` is terminal,
    so it is frozen too.
    """
    order = session.get(Order, order_id)
    if order is None:
        raise DomainError(NOT_FOUND, f"order {order_id} does not exist")
    if order.status not in EDITABLE_ORDER_STATUSES:
        raise DomainError(
            VALIDATION_ERROR,
            f"order {order.id} is {order.status.value}; its dish lines can only be "
            "edited while the order is received or accepted — once fired, only a "
            "manager can comp or cancel it",
        )
    return order


def _order_line_of(session: Session, order: Order, order_line_id: object) -> OrderLine:
    """The line `order_line_id` of `order`, or the refusal that names it.

    A line that does not exist — or belongs to another order — is refused as
    not found within this order, so one order's ids never reach another's
    lines.
    """
    line = session.get(OrderLine, order_line_id)
    if line is None or line.order_id != order.id:
        raise DomainError(
            NOT_FOUND, f"order line {order_line_id} is not a line of order {order.id}"
        )
    return line


def _require_line_not_comped(session: Session, line: OrderLine) -> None:
    """Refuse an edit of a line the log already records as comped (3.5).

    A comp is the audit record of the charge that was zeroed: the line's
    snapshot (INV-5) and the comp amount are the financial record of that
    dish. Adjusting the plate count or removing the line afterwards would
    rewrite the record the comp event refers to — the charged total (sum of
    line totals minus sum of comp amounts) could fall below zero, and the
    event's line reference would dangle — so a comped line, and every line
    of an order comped as a whole, is frozen like a fired order's lines
    (D7).
    """
    comped = session.scalar(
        select(func.count())
        .select_from(OrderEvent)
        .where(
            OrderEvent.order_id == line.order_id,
            OrderEvent.comp_amount_cents.is_not(None),
            or_(
                OrderEvent.comp_order_line_id == line.id,
                OrderEvent.comp_order_line_id.is_(None),
            ),
        )
    )
    if comped:
        raise DomainError(
            VALIDATION_ERROR,
            f"order line {line.id} is comped — its charge is recorded in the event "
            "log, so a comped line can be neither adjusted nor removed",
        )


def _parse_status(value: object) -> OrderStatus:
    """The target state as the enum the database stores, or the refusal that
    names the set. Exact spec names, no case folding — as the channel is."""
    if isinstance(value, OrderStatus):
        return value
    if not isinstance(value, str):
        raise DomainError(
            VALIDATION_ERROR,
            f"target state must be one of {', '.join(STATUS_NAMES)}, got {type(value).__name__} ({value!r})",
        )
    try:
        return OrderStatus(value.strip())
    except ValueError:
        raise DomainError(
            VALIDATION_ERROR,
            f"target state {value!r} is not an order state; the states are {', '.join(STATUS_NAMES)}",
        ) from None


def _forward_step(current: OrderStatus) -> OrderStatus | None:
    """The one state `current` may move to on the forward path, or `None`
    when it is terminal (D2: `cancelled` and `closed` end the path)."""
    try:
        index = FORWARD_PATH.index(current)
    except ValueError:
        return None  # `cancelled` is terminal
    if index + 1 == len(FORWARD_PATH):
        return None  # `closed` ends the path
    return FORWARD_PATH[index + 1]


def forward_step(status: object) -> OrderStatus | None:
    """The one state `status` moves to next on the forward path, or `None` at a
    terminal state.

    The intake screen (6.1) labels this step with its own words and offers it
    as the order's next button; the transition endpoint remains the only write
    path (D2), so the screen never computes a move the service would refuse.
    """
    return _forward_step(_parse_status(status))


def _parse_reason(value: object, *, action: str, what: str) -> str:
    """The required reason as the text the audit trail stores.

    The reason is required free text (3.4's cancellation, 3.5's comp): an
    operation submitted without one is refused — the reason is what makes
    the event worth auditing. It is stored as given, without surrounding
    whitespace, and validated before the first row is written, as every
    other input rule is. `action` and `what` shape the refusal: a
    cancellation passes `action="cancellation"` and
    `what="the order is cancelled"`, a comp `action="comp"` and
    `what="the order line is comped"` or `what="the order is comped"`.
    """
    if not isinstance(value, str):
        raise DomainError(
            VALIDATION_ERROR,
            f"a {action} requires a reason: free text saying why {what}, "
            f"got {type(value).__name__} ({value!r})",
        )
    reason = value.strip()
    if not reason:
        raise DomainError(
            VALIDATION_ERROR,
            f"a {action} requires a reason: free text saying why {what}",
        )
    return reason


def _parse_settlement_method(value: object, channel: OrderChannel) -> PaymentMethod:
    """The method `channel` settles with, or the refusal naming the set.

    D5: `whatsapp` and `counter` settle with `CASH`, `CARD`, or `TRANSFER`;
    `PLATFORM` is the uber_eats settlement method only — and an uber_eats
    order that names no method settles as PLATFORM, because the platform
    collects the money and the clerk only records that it did. A method
    outside the channel's set is refused: PLATFORM never settles a walk-in,
    and CASH never settles a platform order.
    """
    allowed = CHANNEL_PAYMENT_METHODS[channel]
    allowed_names = ", ".join(method.value for method in allowed)
    if value is None:
        if channel is OrderChannel.UBER_EATS:
            return PaymentMethod.PLATFORM  # the platform settles; no method to name
        raise DomainError(
            VALIDATION_ERROR,
            f"a {channel.value} settlement requires a payment method — choose one of "
            f"{allowed_names}",
        )
    if isinstance(value, PaymentMethod):
        method = value
    elif isinstance(value, str):
        try:
            # Exact names, no case folding: as every other enum value, the
            # contract echoes the enum names and the UI sends them verbatim.
            method = PaymentMethod[value.strip()]
        except KeyError:
            raise DomainError(
                VALIDATION_ERROR,
                f"payment_method {value!r} is not a form of payment a {channel.value} "
                f"order settles with; choose one of {allowed_names}",
            ) from None
    else:
        raise DomainError(
            VALIDATION_ERROR,
            f"payment_method must be one of {allowed_names}, got {type(value).__name__} ({value!r})",
        )
    if method not in allowed:
        if method is PaymentMethod.PLATFORM:
            raise DomainError(
                VALIDATION_ERROR,
                f"PLATFORM is the uber_eats settlement method only — a {channel.value} "
                f"order settles with {allowed_names}",
            )
        raise DomainError(
            VALIDATION_ERROR,
            f"an uber_eats order settles through the platform — its settlement method "
            f"is PLATFORM, not {method.value}",
        )
    return method


def intake_order(session: Session, channel: object, lines: object, *, user_id: int) -> Order:
    """Record one intake: `channel` carrying `lines` of plates, submitted by `user_id`.

    Returns the flushed `Order` in the `received` state — pinned to the recipe
    versions in force at intake (INV-3), with its snapshot line prices, the
    modifier selections recorded on their lines with the deltas snapshotted at
    intake (5.1, INV-5), and their exact `line_total_cents`. Raises
    `DomainError` and writes nothing at all when the intake is refused: an
    unknown channel (400, naming the allowed set), empty or malformed lines or
    a plate count below one (400), an unknown dish (404), a dish with no saved
    version (404, naming the dish), an unknown modifier option (404), an
    option the dish does not offer (404), the same option
    selected twice on one line (400), selections that drive the line's charge
    below zero (400), or an unknown staff account (400, FR-003).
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
        # cannot disagree (INV-5). Every line — its version, its selections,
        # and the charge they add up to — is resolved before the first row is
        # written, so a refusal halfway through the list leaves nothing.
        now = utc_now()
        planned: list[tuple[RecipeVersion, int, list[tuple[ModifierOption, int]], int]] = []
        for position, (recipe_id, plate_count, selection_ids) in enumerate(parsed_lines, start=1):
            version = _resolve_priced_version(session, recipe_id)
            selections = _resolve_selections(session, version, selection_ids, line_name=f"line {position}")
            line_total = _line_total_cents(version.selling_price_cents, selections, plate_count)
            if line_total < 0:
                raise DomainError(
                    VALIDATION_ERROR,
                    f"line {position}: the selected modifiers drive the line's charge below zero "
                    f"({line_total} cents) — a line cannot cost less than nothing",
                )
            planned.append((version, plate_count, selections, line_total))

        order = Order(
            channel=parsed_channel,
            status=OrderStatus.RECEIVED,  # D2: every order starts here
            user_id=user_id,
            created_at=now,
        )
        session.add(order)
        session.flush()  # order.id keys every line

        for version, plate_count, selections, line_total in planned:
            line = OrderLine(
                order_id=order.id,
                recipe_version_id=version.id,
                plates=plate_count,
                unit_price_cents=version.selling_price_cents,
                # exact: whole-cent price and deltas times whole plates (research R3)
                line_total_cents=line_total,
            )
            session.add(line)
            session.flush()  # line.id keys its selections
            for option, delta in selections:
                session.add(
                    OrderLineModifier(
                        order_line_id=line.id,
                        modifier_option_id=option.id,
                        price_delta_cents=delta,  # snapshotted at intake (INV-5)
                    )
                )

        return order


def add_order_line(
    session: Session,
    order_id: int,
    recipe_id: object,
    plates: object,
    *,
    modifiers: object = None,
) -> OrderLine:
    """Add one dish line to an open order, snapshotted at the moment it is added.

    The order must still be in the edit window (D7: `received` or `accepted`).
    The new line pins the recipe version in force now and its
    `selling_price_cents` (INV-3, INV-5) — a dish re-costed after intake is
    priced at the new price on the added line, while the lines already on the
    order keep their own snapshots. `modifiers` (optional, 5.1) is the list of
    modifier option ids the customer selected: each selection is recorded with
    the option's price delta snapshotted now (INV-5), and the deltas join the
    line's charge per plate. Returns the flushed `OrderLine`. Raises
    `DomainError` and writes nothing when the recipe id or plate count is not
    a whole number >= 1 (400), the order does not exist (404), the order has
    left the edit window (400, naming it), the dish is unknown (404), the dish
    has no saved version (404, naming the dish), a modifier option is unknown
    or not one the dish offers (404), the same option is selected
    twice (400), or the selections drive the line's charge below zero (400).
    """
    parsed_recipe_id = _whole_number("recipe_id", recipe_id, minimum=1)
    parsed_plates = _whole_number("plates", plates, minimum=1)
    selection_ids = _parse_modifier_ids(modifiers, name="modifiers")
    with begin_immediate(session):
        order = _editable_order(session, order_id)
        version = _resolve_priced_version(session, parsed_recipe_id)
        selections = _resolve_selections(session, version, selection_ids, line_name="the added line")
        line_total = _line_total_cents(version.selling_price_cents, selections, parsed_plates)
        if line_total < 0:
            raise DomainError(
                VALIDATION_ERROR,
                "the added line: the selected modifiers drive the line's charge below zero "
                f"({line_total} cents) — a line cannot cost less than nothing",
            )
        line = OrderLine(
            order_id=order.id,
            recipe_version_id=version.id,
            plates=parsed_plates,
            unit_price_cents=version.selling_price_cents,
            # exact: whole-cent price and deltas times whole plates (research R3)
            line_total_cents=line_total,
        )
        session.add(line)
        session.flush()  # line.id keys its selections
        for option, delta in selections:
            session.add(
                OrderLineModifier(
                    order_line_id=line.id,
                    modifier_option_id=option.id,
                    price_delta_cents=delta,  # snapshotted at add time (INV-5)
                )
            )
        return line


def adjust_order_line(session: Session, order_id: int, order_line_id: int, plates: object) -> OrderLine:
    """Change the plate count of one line of an open order (D7).

    Only the plate count changes: the line keeps the price snapshot taken
    when it was recorded (INV-5), and `line_total_cents` is recomputed from
    that snapshot, the selections' snapshotted deltas (5.1), and the new count
    (research R3). The order must still be in the edit window, and the line
    must not be comped (3.5): a comped line — or a line of an order comped as
    a whole — has its charge recorded in the event log, so it is frozen like a
    fired order's lines. Returns the flushed `OrderLine`. Raises `DomainError`
    and writes nothing when the plate count is not a whole number >= 1 (400),
    the order does not exist (404), the order has left the edit window (400,
    naming it), the line is not a line of this order (404), or the line is
    comped (400).
    """
    parsed_plates = _whole_number("plates", plates, minimum=1)
    with begin_immediate(session):
        order = _editable_order(session, order_id)
        line = _order_line_of(session, order, order_line_id)
        _require_line_not_comped(session, line)
        line.plates = parsed_plates
        # The selections' snapshotted deltas join the recomputed total (5.1):
        # read fresh, never from a relationship cache, like the charged total.
        delta_total = (
            session.scalar(
                select(func.sum(OrderLineModifier.price_delta_cents)).where(
                    OrderLineModifier.order_line_id == line.id
                )
            )
            or 0
        )
        line.line_total_cents = (line.unit_price_cents + delta_total) * parsed_plates
        session.flush()
        return line


def remove_order_line(session: Session, order_id: int, order_line_id: int) -> None:
    """Remove one line from an open order (D7).

    The order must still be in the edit window, and the line must not be
    comped (3.5): a comped line — or a line of an order comped as a whole —
    has its charge recorded in the event log, so it is frozen like a fired
    order's lines. Removing the last line is allowed: an open order is work
    in progress, and the empty-order rule is intake's (3.1) — the clerk may
    still add the dish back. Raises `DomainError` and writes nothing when the
    order does not exist (404), the order has left the edit window (400,
    naming it), the line is not a line of this order (404), or the line is
    comped (400).
    """
    with begin_immediate(session):
        order = _editable_order(session, order_id)
        line = _order_line_of(session, order, order_line_id)
        _require_line_not_comped(session, line)
        session.delete(line)


def transition_order(session: Session, order_id: int, to_status: object, *, user_id: int) -> Order:
    """Move `order_id` one step along the forward path, made by `user_id` (D2).

    The only move allowed from a state is its successor in `received →
    accepted → fired → ready → handed_off → paid → closed`. Each allowed
    step appends exactly one `OrderEvent` — actor, `from_status` →
    `to_status`, timestamp — in the same `BEGIN IMMEDIATE` transaction as
    the state change (D2, the append-only pattern `StockMovement`
    established), so the log is the audit trail behind `Order.status`.
    Returns the flushed `Order`. Raises `DomainError` and writes nothing —
    no state change, no event — when the target is not a state (400,
    naming the set), the order does not exist (404), the actor does not
    exist (400), or the move is not the one allowed step: a skipped state,
    a backward move, a repeat of the current state, or any move from the
    terminal `cancelled` or `closed` (400, naming the path). Cancellation
    is not a transition: it is 3.4's operation, carrying the reason, the
    actor, and the permission gate, so `cancelled` is refused as a target.
    The move to `paid` is not a transition either: it is 3.6's settlement,
    carrying the payment method and the charged amount as the order's `Sale`,
    so `paid` is refused as a target.
    """
    target = _parse_status(to_status)
    if target is OrderStatus.CANCELLED:
        raise DomainError(
            VALIDATION_ERROR,
            "cancelling an order is a separate operation that records the reason, the "
            f"actor, and the permission gate; a transition moves an order only along "
            f"{FORWARD_PATH_NAMES}",
        )
    if target is OrderStatus.PAID:
        raise DomainError(
            VALIDATION_ERROR,
            "moving an order to paid is settlement — a separate operation that records "
            "the payment method and writes the charged amount as the order's Sale; "
            "settle the order instead of transitioning it",
        )
    with begin_immediate(session):
        order = session.get(Order, order_id)
        if order is None:
            raise DomainError(NOT_FOUND, f"order {order_id} does not exist")
        if session.get(User, user_id) is None:
            raise DomainError(
                VALIDATION_ERROR,
                f"user {user_id} does not exist; every transition must record its actor",
            )
        previous = order.status
        expected = _forward_step(previous)
        if expected is None:
            raise DomainError(
                VALIDATION_ERROR,
                f"order {order.id} is {previous.value}, which is terminal — no transition "
                "moves it further",
            )
        if target is not expected:
            raise DomainError(
                VALIDATION_ERROR,
                f"order {order.id} is {previous.value}; from there the only allowed move is "
                f"to {expected.value} — an order moves one state at a time along "
                f"{FORWARD_PATH_NAMES}, so {target.value} is refused",
            )
        order.status = target
        session.add(
            OrderEvent(
                order_id=order.id,
                actor_id=user_id,
                from_status=previous,
                to_status=target,
                created_at=utc_now(),
            )
        )
        session.flush()
        return order


def cancel_order(session: Session, order_id: int, reason: object, *, user_id: int) -> Order:
    """Cancel `order_id` with the required `reason`, made by `user_id` (3.4).

    Cancellation is not a transition: it is the operation that takes an
    order out of the forward path, and it carries what a transition does
    not — a required reason and a permission gate. An order that has not
    reached `handed_off` can be cancelled: a clerk cancels only before the
    order is `fired`; at or after `fired` only a manager can (D3); at or
    after `handed_off` — and from the terminal `cancelled` — cancellation
    is refused, as it is from any state past handing off.

    The allowed cancellation appends exactly one `OrderEvent` — actor,
    reason, `from_status` → `cancelled`, timestamp — in the same
    `BEGIN IMMEDIATE` transaction as the state change (D2, the append-only
    pattern `StockMovement` established), so the log records why the order
    was cancelled and by whom. Returns the flushed `Order`. Raises
    `DomainError` and writes nothing — no state change, no event — when the
    reason is missing or not free text (400), the order does not exist
    (404), the actor does not exist (400), or the permission gate refuses:
    a clerk at or after `fired` (400, naming the manager gate), an order at
    or after `handed_off` (400), or an order already `cancelled` (400).
    """
    parsed_reason = _parse_reason(reason, action="cancellation", what="the order is cancelled")
    with begin_immediate(session):
        order = session.get(Order, order_id)
        if order is None:
            raise DomainError(NOT_FOUND, f"order {order_id} does not exist")
        actor = session.get(User, user_id)
        if actor is None:
            raise DomainError(
                VALIDATION_ERROR,
                f"user {user_id} does not exist; every cancellation must record its actor",
            )
        previous = order.status
        if previous is OrderStatus.CANCELLED:
            raise DomainError(
                VALIDATION_ERROR,
                f"order {order.id} is already cancelled — cancellation is terminal, "
                "the order cannot be cancelled again",
            )
        if previous not in CANCELLABLE_ORDER_STATUSES:
            raise DomainError(
                VALIDATION_ERROR,
                f"order {order.id} is {previous.value}; an order can only be cancelled "
                "before it is handed_off — at or after handing off the order is the "
                "customer's, so cancellation is refused",
            )
        if previous not in CLERK_CANCELLABLE_ORDER_STATUSES and actor.role is not UserRole.MANAGER:
            raise DomainError(
                VALIDATION_ERROR,
                f"order {order.id} is {previous.value}; a clerk can cancel only before "
                "the order is fired — cancelling at or after fired requires a manager",
            )
        order.status = OrderStatus.CANCELLED
        session.add(
            OrderEvent(
                order_id=order.id,
                actor_id=user_id,
                from_status=previous,
                to_status=OrderStatus.CANCELLED,
                reason=parsed_reason,
                created_at=utc_now(),
            )
        )
        session.flush()
        return order


def charged_total_cents(session: Session, order: Order) -> int:
    """The order's charged total (D5): the sum of its line totals minus the
    sum of the comp amounts the log records against it.

    Read fresh, never from a relationship cache: inside the transaction that
    appends a comp, the log must include the comp just written. Settlement
    (3.6) writes this figure onto the `Sale`; it is computed, never stored on
    the order — a comp never rewrites a line (D5, INV-5), and a comped line
    is frozen against the edit window (3.5), so the figure never goes
    negative.
    """
    line_total = (
        session.scalar(
            select(func.sum(OrderLine.line_total_cents)).where(OrderLine.order_id == order.id)
        )
        or 0
    )
    comp_total = (
        session.scalar(
            select(func.sum(OrderEvent.comp_amount_cents)).where(OrderEvent.order_id == order.id)
        )
        or 0
    )
    return line_total - comp_total


def comp_order(
    session: Session,
    order_id: int,
    reason: object,
    *,
    user_id: int,
    order_line_id: int | None = None,
) -> OrderEvent:
    """Comp `order_id` — one line (`order_line_id`) or the whole order — with
    the required `reason`, made by the manager `user_id` (3.5).

    A comp is not a transition and not a line mutation: it appends exactly
    one `OrderEvent` carrying the comped scope — the line, or the whole
    order when `comp_order_line_id` is null — and the amount it zeroes (D5),
    in the same `BEGIN IMMEDIATE` transaction, the append-only pattern
    `StockMovement` established. The lines keep their intake snapshots
    (INV-5): the charge drops because the log records the comp, and the
    charged total — the sum of line totals minus the sum of comp amounts,
    `charged_total_cents` — is what settlement (3.6) writes onto the `Sale`.

    Only a manager can comp (D3), and only while the order is unpaid: every
    state before `paid` takes a comp; `paid` and `closed` are settled and
    `cancelled` is terminal, so a comp is refused from all three. The
    comped amount is whatever is still chargeable in the scope — the line's
    un-comped remainder, or the order's remaining charged total — so a
    scope already fully comped is refused and the charged total can never
    go negative. Returns the flushed `OrderEvent`. Raises `DomainError` and
    writes nothing — no event, no state change — when the reason is missing
    or not free text (400), the order does not exist (404), the actor does
    not exist (400), the actor is not a manager (400), the order is settled
    or terminal (400), the scope is not a line of this order (404), or the
    scope is already comped (400).
    """
    parsed_reason = _parse_reason(
        reason,
        action="comp",
        what="the order line is comped" if order_line_id is not None else "the order is comped",
    )
    with begin_immediate(session):
        order = session.get(Order, order_id)
        if order is None:
            raise DomainError(NOT_FOUND, f"order {order_id} does not exist")
        actor = session.get(User, user_id)
        if actor is None:
            raise DomainError(
                VALIDATION_ERROR,
                f"user {user_id} does not exist; every comp must record its actor",
            )
        if actor.role is not UserRole.MANAGER:
            raise DomainError(
                VALIDATION_ERROR,
                f"comping an order requires a manager — user {user_id} is a {actor.role.value}",
            )
        status = order.status
        if status is OrderStatus.PAID:
            raise DomainError(
                VALIDATION_ERROR,
                f"order {order.id} is paid; a comp zeroes the charge of an unpaid order, "
                "so comping is refused once the order is paid",
            )
        if status not in UNPAID_ORDER_STATUSES:
            raise DomainError(
                VALIDATION_ERROR,
                f"order {order.id} is {status.value}; there is no unpaid charge left to "
                "comp — comping is refused from paid, closed, and cancelled",
            )
        remaining = charged_total_cents(session, order)
        if remaining <= 0:
            raise DomainError(
                VALIDATION_ERROR,
                f"order {order.id} has no charge left to comp — its charged total is "
                "already zero",
            )
        if order_line_id is None:
            amount = remaining
            comped_line_id: int | None = None
        else:
            line = _order_line_of(session, order, order_line_id)
            line_comped = (
                session.scalar(
                    select(func.sum(OrderEvent.comp_amount_cents)).where(
                        OrderEvent.order_id == order.id,
                        OrderEvent.comp_order_line_id == line.id,
                    )
                )
                or 0
            )
            amount = line.line_total_cents - line_comped
            if amount <= 0:
                raise DomainError(
                    VALIDATION_ERROR,
                    f"order line {line.id} is already comped — its charge is zero, so "
                    "there is nothing left to comp on it",
                )
            comped_line_id = line.id
        event = OrderEvent(
            order_id=order.id,
            actor_id=user_id,
            # a comp is not a transition: it carries no from→to states (D5)
            reason=parsed_reason,
            created_at=utc_now(),
            comp_order_line_id=comped_line_id,
            comp_amount_cents=amount,
        )
        session.add(event)
        session.flush()
        return event


def settle_order(session: Session, order_id: int, payment_method: object, *, user_id: int) -> Sale:
    """Settle `order_id` on the move to `paid`, made by `user_id` (3.6).

    Settlement is not a transition and not a comp: it is the operation that
    moves an order to `paid`, and it is the only way an order reaches that
    state — `transition_order` refuses `paid` as a target, as it refuses
    `cancelled`. In one `BEGIN IMMEDIATE` transaction it writes the `Sale`
    that references the order (D1), moves the order `handed_off → paid`, and
    appends exactly one `OrderEvent` — actor, from→to — in the same
    transaction (D2, the append-only pattern `StockMovement` established).

    The `Sale` carries the charged amount — `charged_total_cents`, the sum of
    line totals minus the sum of comp amounts, read fresh so a comp recorded
    in the same breath is included (D5) — and the payment method the
    channel settles with (D5): `CASH`, `CARD`, or `TRANSFER` for a
    `whatsapp` or `counter` order; `PLATFORM` for an `uber_eats` order, which
    names no method because the platform collects the money. It writes no
    `SaleLine`: the order's lines and event log are the record of the dishes.

    Only an order in `handed_off` can be settled — that is the one state the
    path reaches `paid` from. `paid` and `closed` are already settled and
    `cancelled` is terminal, so all three are refused; an order that has not
    been handed off cannot be paid. Returns the flushed `Sale`. Raises
    `DomainError` and writes nothing — no state change, no event, no `Sale` —
    when the order does not exist (404), the actor does not exist (400), the
    order is not in `handed_off` (400), or the payment method is not one the
    order's channel settles with (400, naming the channel's methods).
    """
    with begin_immediate(session):
        order = session.get(Order, order_id)
        if order is None:
            raise DomainError(NOT_FOUND, f"order {order_id} does not exist")
        actor = session.get(User, user_id)
        if actor is None:
            raise DomainError(
                VALIDATION_ERROR,
                f"user {user_id} does not exist; every settlement must record its actor",
            )
        status = order.status
        if status is OrderStatus.PAID:
            raise DomainError(
                VALIDATION_ERROR,
                f"order {order.id} is already settled — an order is settled once, on "
                "the move to paid",
            )
        if status is OrderStatus.CLOSED:
            raise DomainError(
                VALIDATION_ERROR,
                f"order {order.id} is closed — it was settled on the move to paid, "
                "and a closed order is settled no more",
            )
        if status is OrderStatus.CANCELLED:
            raise DomainError(
                VALIDATION_ERROR,
                f"order {order.id} is cancelled — a cancelled order is never settled",
            )
        if status is not OrderStatus.HANDLED_OFF:
            raise DomainError(
                VALIDATION_ERROR,
                f"order {order.id} is {status.value}; an order is settled on the move "
                f"from handed_off to paid — move it along {FORWARD_PATH_NAMES} first",
            )
        method = _parse_settlement_method(payment_method, order.channel)
        total = charged_total_cents(session, order)
        now = utc_now()  # one instant for the event and the Sale: the same moment
        order.status = OrderStatus.PAID
        session.add(
            OrderEvent(
                order_id=order.id,
                actor_id=user_id,
                from_status=OrderStatus.HANDLED_OFF,
                to_status=OrderStatus.PAID,
                created_at=now,
            )
        )
        sale = Sale(
            user_id=user_id,
            created_at=now,
            payment_method=method,
            total_cents=total,
            order_id=order.id,  # D1: the settlement references the order
        )
        session.add(sale)
        session.flush()
        return sale


def _order_query():
    """The base query: orders with their clerk, lines, and event log loaded,
    dish joins ready, and each line's modifier selections with their options
    and groups loaded, so a row renders without a query per line."""
    return (
        select(Order)
        .options(
            selectinload(Order.user),
            selectinload(Order.lines).joinedload(OrderLine.recipe_version).joinedload(RecipeVersion.recipe),
            selectinload(Order.lines)
            .selectinload(OrderLine.modifier_selections)
            .joinedload(OrderLineModifier.modifier_option)
            .joinedload(ModifierOption.group),
            selectinload(Order.events).joinedload(OrderEvent.actor),
        )
    )


def order_row(session: Session, order: Order) -> dict[str, object]:
    """One order, in the shape the API answers and the intake screen prints.

    Nothing here is recomputed: the line prices and totals are the intake
    snapshots (INV-5), and the one figure computed — `charged_total` — is
    `charged_total_cents`, the sum of line totals minus the sum of the comp
    amounts the log records (D5), read fresh so a comp written in the same
    breath is included. Money renders as the contract's 2 dp strings and
    every timestamp through `format_timestamp` (research R3), exactly as
    `sale_row` does, so an order row and a sale row cannot disagree about
    what they mean. The event log is the order's audit trail (D2): one
    entry per transition and per comp, oldest first. Line entries carry the
    customer's modifier selections (5.1) — the option, its group, the
    snapshotted price delta, and whether the option is a substitution —
    rendered from what the line records.
    """
    return {
        "id": order.id,
        "channel": order.channel.value,
        "status": order.status.value,
        "user": {
            "id": order.user.id,
            "login_name": order.user.login_name,
            "display_name": order.user.display_name,
        },
        "created_at": format_timestamp(order.created_at),
        "charged_total": format_cents(charged_total_cents(session, order)),
        "lines": [
            {
                "id": line.id,
                "recipe_id": line.recipe_version.recipe_id,
                "recipe_name": line.recipe_version.recipe.name,
                "recipe_version_id": line.recipe_version_id,
                "version": line.recipe_version.version,
                "plates": line.plates,
                "unit_price": format_cents(line.unit_price_cents),
                "line_total": format_cents(line.line_total_cents),
                "modifiers": [
                    {
                        "modifier_option_id": selection.modifier_option_id,
                        "name": selection.modifier_option.name,
                        "group": selection.modifier_option.group.name,
                        "price_delta": format_cents(selection.price_delta_cents),
                        "is_substitution": selection.modifier_option.is_substitution,
                    }
                    for selection in line.modifier_selections
                ],
            }
            for line in order.lines
        ],
        "events": [
            {
                "id": event.id,
                "actor": {
                    "id": event.actor.id,
                    "login_name": event.actor.login_name,
                    "display_name": event.actor.display_name,
                },
                # a comp is not a transition: it carries no from→to states (D5)
                "from_status": event.from_status.value if event.from_status is not None else None,
                "to_status": event.to_status.value if event.to_status is not None else None,
                "reason": event.reason,
                "comp_order_line_id": event.comp_order_line_id,
                "comp_amount": (
                    format_cents(event.comp_amount_cents) if event.comp_amount_cents is not None else None
                ),
                "created_at": format_timestamp(event.created_at),
            }
            for event in order.events
        ],
    }


def list_orders(session: Session, *, channel: object = None, status: object = None) -> list[dict[str, object]]:
    """Every order, newest first, optionally filtered by channel and state (4.1).

    The filters are the intake and kitchen's two questions — "what came in
    through uber_eats" and "what is still pending" — and both are applied in
    the query, not by the caller. A filter value outside its set is refused
    by the same parser a transition uses, naming the allowed set, so a
    filter can never silently match nothing. `None` — and only `None`; the
    API turns an empty query value into `None` — leaves that side open.
    """
    query = _order_query()
    if channel is not None:
        query = query.where(Order.channel == _parse_channel(channel))
    if status is not None:
        query = query.where(Order.status == _parse_status(status))
    rows = session.execute(query.order_by(Order.created_at.desc(), Order.id.desc())).scalars()
    return [order_row(session, order) for order in rows]


def get_order_row(session: Session, order_id: int) -> dict[str, object]:
    """One order by id, in the same shape the list answers (4.1).

    This is the read the intake screen's reload and session-expiry restore
    (4.2) will use: the open order comes back exactly as it was left, lines,
    log, and charged total included. An unknown id is a 404, not an empty
    order.
    """
    order = session.execute(_order_query().where(Order.id == order_id)).scalar_one_or_none()
    if order is None:
        raise DomainError(NOT_FOUND, f"order {order_id} does not exist")
    return order_row(session, order)

def get_order(session: Session, order_id: int) -> Order:
    """The `Order` row with its lines and modifier selections loaded, or a
    404 refusal.

    The ticket page needs the row itself (not the money-rendered dict): a
    kitchen ticket prints dishes, plate counts, and the selected modifiers,
    never prices — exactly the reason `get_sale` exists for the sale ticket.
    """
    order = session.execute(_order_query().where(Order.id == order_id)).scalar_one_or_none()
    if order is None:
        raise DomainError(NOT_FOUND, f"order {order_id} does not exist")
    return order


def order_ticket_lines(order: Order) -> list[dict[str, object]]:
    """The dishes a kitchen ticket must show (5.3): the dish, its plate
    count, and the modifier options selected on the line — nothing else.

    A ticket is a work order, not a bill — no money figure appears on it, so
    the kitchen can neither see nor leak what a customer was charged: the
    option's price delta stays in the line's snapshot, off the ticket. Each
    line carries its own selections in the order they were recorded, so the
    same dish twice with different customizations prints twice, each with
    its own, and an unmodified line carries an empty list. Plate counts
    render as whole numbers (`app.units.format_plates`), exactly as the
    sale ticket's do.
    """
    return [
        {
            "recipe_name": line.recipe_version.recipe.name,
            "plates": format_plates(line.plates),
            "modifiers": [selection.modifier_option.name for selection in line.modifier_selections],
        }
        for line in order.lines
    ]


def open_order_row(session: Session, user_id: int) -> dict[str, object]:
    """The clerk's open order — the restore read of 4.2 (D8).

    "Open" is D7's edit window: an order whose dish lines can still be
    edited — `received` or `accepted` — attributed to `user_id`. The
    order is found by the clerk's account, never by a session, so a page
    reload and a session expiry followed by signing in again both
    restore the same order exactly as it was left: lines, event log,
    and charged total included. The newest open order answers when a
    clerk holds more than one — the intake screen builds one order at a
    time, and the list stays the way to see the rest. An order that has
    left the window — `fired` onward, or `cancelled` — is no longer the
    intake screen's to restore, and a clerk with no open order is a 404,
    not an empty order: the answer `get_order_row` gives an unknown id.
    """
    order = session.execute(
        _order_query()
        .where(Order.user_id == user_id, Order.status.in_(EDITABLE_ORDER_STATUSES))
        .order_by(Order.created_at.desc(), Order.id.desc())
    ).scalars().first()
    if order is None:
        raise DomainError(
            NOT_FOUND,
            f"clerk {user_id} has no open order — an order is open while it is received or accepted",
        )
    return order_row(session, order)


def working_order_row(session: Session, user_id: int) -> dict[str, object] | None:
    """The clerk's working order — the intake screen's read (6.1, D8).

    The newest order `user_id` holds that has not reached a terminal state:
    `received` through `handed_off` — an order in progress, from intake until
    it is settled, cancelled, or closed. The screen builds and edits it while
    it is in the edit window (`received`/`accepted`) and keeps offering its
    lifecycle operations — fire, cancel, comp, settle — until it settles, so
    the whole intake → fire → settle walk happens on one screen. A clerk
    holding no order in progress — or whose orders are all settled — gets
    `None`: the screen offers a new intake. Like the restore read, the order
    is found by the account, never by a session, so a page reload and a
    session expiry followed by signing in again both restore the same order
    exactly as it was left (4.2, D8).
    """
    order = session.execute(
        _order_query()
        .where(Order.user_id == user_id, Order.status.in_(IN_PROGRESS_ORDER_STATUSES))
        .order_by(Order.created_at.desc(), Order.id.desc())
    ).scalars().first()
    if order is None:
        return None
    return order_row(session, order)