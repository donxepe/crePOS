"""The payload parsing every API route shares (research R3; contracts/http-api.md).

The contract speaks in decimal strings — `"10.000"` kg, `"2.04"` — while the database
stores integers: minor units and whole cents. Converting in one place means one
endpoint cannot accept a quantity in a form another endpoint would store
differently, and every refusal arrives as the contract envelope naming the field
the cook actually sent, never as Pydantic's 422 (constitution Principle III).

These are the only three shapes the contract's request bodies use: a quantity with
a unit, a money amount, and a plain whole-number count.
"""

from decimal import Decimal

from app.errors import VALIDATION_ERROR, DomainError
from app.units import UNIT_SCALE, quantity_step, to_cents, to_minor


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
