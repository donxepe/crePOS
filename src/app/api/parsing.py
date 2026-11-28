"""The payload parsing every API route shares (research R3; contracts/http-api.md).

The contract speaks in decimal strings — `"10.000"` kg, `"2.04"` — while the database
stores integers: minor units and whole cents. Converting in one place means one
endpoint cannot accept a quantity in a form another endpoint would store
differently, and every refusal arrives as the contract envelope naming the field
the cook actually sent, never as Pydantic's 422 (constitution Principle III).

These are the only shapes the contract's requests use: a quantity with a unit, a
money amount, a plain whole-number count, and a `from`/`to` window bound — the bound
parser lives here too so the production log and the period summary cannot disagree
about what `to=2026-11-22` includes.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.errors import VALIDATION_ERROR, DomainError
from app.units import UNIT_SCALE, quantity_step, to_cents, to_minor

DATE_LENGTH = len("2026-11-22")
END_OF_DAY = timedelta(days=1) - timedelta(microseconds=1)


def parse_quantity(raw: object, unit: str, field: str) -> int:
    """A contract quantity as integer minor units, or a `VALIDATION_ERROR` naming the field.

    Anything finer than the unit's display step (3 dp) is refused rather than
    rounded: a balance the contract cannot render back is a balance a client
    cannot trust.
    """
    if not isinstance(raw, (str, int, Decimal)):
        raise DomainError(
            VALIDATION_ERROR, f"{field} must be a quantity like \"1.000\", got {type(raw).__name__} ({raw!r})"
        )
    try:
        minor = to_minor(raw, unit)
    except (ValueError, TypeError) as exc:
        raise DomainError(
            VALIDATION_ERROR, f"{field} {raw!r} is not a valid quantity for {unit}: {exc}"
        ) from None

    step = quantity_step(unit)
    if minor % step:
        raise DomainError(
            VALIDATION_ERROR,
            f"{field} {raw!r} {unit} is finer than the kitchen can record: quantities are stored to 3 decimal places",
            [f"smallest step for {unit}: {Decimal(step) / Decimal(UNIT_SCALE[unit])} {unit}"],
        )
    return minor


def parse_money(raw: object, field: str) -> int:
    """A contract money string as whole cents, refusing anything finer or negative."""
    if not isinstance(raw, (str, int, Decimal)):
        raise DomainError(VALIDATION_ERROR, f"{field} must be a money amount like \"2.04\", got {type(raw).__name__} ({raw!r})")
    try:
        return to_cents(raw)
    except (ValueError, TypeError) as exc:
        raise DomainError(VALIDATION_ERROR, f"{field} {raw!r} is not a valid money amount: {exc}") from None


def parse_count(raw: object, field: str, *, minimum: int) -> int:
    """A whole-number field (a plate count, an id) as an `int`.

    A JSON number is the contract's shape; a plain numeric string is accepted so a
    form submission does not have to pre-parse it. A float, a bool or a value below
    `minimum` is the request's mistake, said in the request's own terms.
    """
    if isinstance(raw, bool):
        raise DomainError(VALIDATION_ERROR, f"{field} must be a whole number, got {raw!r}")
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, str):
        try:
            value = int(raw)
        except ValueError:
            raise DomainError(VALIDATION_ERROR, f"{field} {raw!r} must be a whole number of plates or an id") from None
    else:
        raise DomainError(
            VALIDATION_ERROR, f"{field} must be a whole number, got {type(raw).__name__} ({raw!r})"
        )
    if value < minimum:
        raise DomainError(VALIDATION_ERROR, f"{field} must be >= {minimum}, got {value}")
    return value


def parse_window_bound(raw: str, field: str, *, is_upper: bool) -> datetime:
    """One `from`/`to` query value as a naive-UTC instant the stored timestamps compare with.

    `created_at` is written as naive UTC (`app.models.utc_now`) and rendered with an
    offset by `app.times.format_timestamp`; a bound with an offset is converted the
    other way. A bound without an offset is already a UTC wall clock, so it is used
    unchanged — calling `astimezone` on a naive value would re-zone it through the
    machine's own timezone and shift the window by hours (this machine is UTC−06:00).
    A bare date has no time: `from` then means the start of that UTC day and `to` its
    last microsecond, so the day is included whole rather than cut at midnight
    (FR-008, FR-012). A `+` in a query string arrives as a space unless the client
    percent-encoded it, so `T14:00:00+02:00` and `T14:00:00 02:00` are read as the same
    bound. Anything `fromisoformat` cannot read is refused with the shape a cook can
    copy.
    """
    text = raw.strip()
    value: datetime | None = None
    for spelling in (text, text.replace(" ", "+")):
        try:
            value = datetime.fromisoformat(spelling)
            break
        except ValueError:
            continue
    if value is None:
        raise DomainError(
            VALIDATION_ERROR,
            f"{field}={raw!r} is not a date or a datetime: use {field}=2026-11-22 "
            f"or {field}=2026-11-22T14:00:00+02:00",
            [f"{field} accepts a whole UTC day (2026-11-22) or an instant (2026-11-22T14:00:00+02:00)"],
        )

    if is_upper and len(text) == DATE_LENGTH:  # a bare date includes its whole UTC day
        value += END_OF_DAY
    if value.tzinfo is None:
        return value  # already the naive-UTC wall clock `created_at` is stored in
    return value.astimezone(UTC).replace(tzinfo=None)
