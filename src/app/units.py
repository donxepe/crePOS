"""The numeric core: integer minor units and the two rounding rules (research R3, INV-6).

Money is integer cents; quantities are integers in the ingredient's minor unit
(kg -> milligrams, L -> millilitres, pieces -> one piece). One full unit of
measure is therefore a fixed divisor (`UNIT_SCALE`). Nothing in this module
accepts or returns a float: binary floats cannot divide exactly by a plate
count, and stock balances must reconcile exactly with the movement history
(INV-1). `Decimal` is used for the arithmetic, integers at rest.

Rounding policy, applied at every arithmetic site:
* consumed quantities and requirement projections round UP to the minor unit,
  so the deduction always covers the true share and no residue is dropped;
* money rounds HALF-UP to whole cents;
* totals sum already-rounded line values, never unrounded inputs.
"""

from decimal import Decimal, InvalidOperation

UNIT_SCALE: dict[str, int] = {"kg": 1_000_000, "L": 1_000, "pieces": 1}

# The units a balance may be *shown* in, per registered unit of measure. The
# registered unit (`Ingredient.unit_of_measure`) is fixed for the ingredient's
# lifetime and is what stock is stored and priced in; `display_unit` only changes
# how a quantity is rendered, never what is stored. Each entry maps a display
# label to the number of minor units per one display unit, and the registered
# unit is always present so "show in the registered unit" is the default.
#
# Only a sub-unit of the registered unit is offered: a kg item may be read in
# grams, never in litres. The smallest display unit of each measure is its minor
# unit, so a rendered display value is always a whole number — no rounding is
# ever introduced by choosing a display unit.
DISPLAY_UNITS: dict[str, dict[str, int]] = {
    "kg": {"kg": 1_000_000, "g": 1_000},
    "L": {"L": 1_000, "mL": 1},
    "pieces": {"pieces": 1},
}

# The unit a sub-recipe line is counted in. A recipe is not stock — it has no
# `IngredientStock` row and no `IngredientPrice` history — so it is never a key of
# `UNIT_SCALE`: an ingredient whose unit is "plates" would be a dish pretending to be
# a purchased item. A recipe line's `quantity_per_batch` is therefore a whole number
# of plates of the dish it names, and `format_plates` renders it as one.
PLATES = "plates"


def format_plates(count: int) -> str:
    """A plate count as the contract renders it: a whole number, no decimals.

    `format_quantity` is for stock quantities, which carry three decimals; a plate is
    the smallest thing a batch can be divided into, so "6" is the whole truth and
    "6.000" would imply a precision the model does not have.
    """
    return str(_as_minor_int("plates", count))


def _as_minor_int(name: str, value: object) -> int:
    """Reject float inputs, which cannot represent exact minor units."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer in minor units, got {type(value).__name__} ({value!r})")
    return value


def _scale_for(unit: str) -> int:
    try:
        return UNIT_SCALE[unit]
    except KeyError:
        supported = ", ".join(sorted(UNIT_SCALE))
        raise ValueError(f"unknown unit of measure {unit!r}; supported: {supported}") from None


def to_minor(value: str | int | Decimal, unit: str) -> int:
    """Convert a display quantity ("10.000" kg) into integer minor units."""
    scale = _scale_for(unit)
    if isinstance(value, float):
        raise TypeError(f"quantity must not be a float ({value!r}); pass a decimal string or integer")
    if isinstance(value, str):
        try:
            decimal_value = Decimal(value)
        except InvalidOperation:
            raise ValueError(f"quantity {value!r} is not a valid decimal number") from None
    elif isinstance(value, (int, Decimal)):
        decimal_value = Decimal(value)
    else:
        raise TypeError(f"quantity must be a decimal string, integer or Decimal, got {type(value).__name__}")

    minor = decimal_value * scale
    if minor != minor.to_integral_value():
        raise ValueError(
            f"quantity {value!r} {unit} is finer than one {unit} minor unit; stock is stored in whole minor units"
        )
    return int(minor)


def quantity_step(unit: str) -> int:
    """The smallest quantity the API can record for `unit`, in minor units.

    The contract renders quantities at 3 dp, so anything finer than 1/1000 of the
    unit (a gram for kg, a millilitre for L, one piece) cannot round-trip through
    the API: accepting it would store a balance the contract cannot display.
    """
    return max(1, _scale_for(unit) // 1000)


def to_cents(value: str | int | Decimal) -> int:
    """A contract money string ("2.04") as whole cents.

    Rejects anything finer than a cent (research R3): a value that cannot be
    rendered back at 2 dp would show a figure the contract cannot write.
    Negative money is rejected — every money column here is a cost, and the
    `unit_cost_cents >= 0` CHECK (T011) would refuse it anyway.
    """
    if isinstance(value, bool):
        raise TypeError(f"money must be a decimal amount, got {type(value).__name__}")
    try:
        amount = value if isinstance(value, Decimal) else Decimal(value)
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"money {value!r} is not a decimal amount, e.g. 3.00") from None
    if amount < 0:
        raise ValueError(f"money {value!r} must be >= 0")
    cents = amount * 100
    if cents != cents.to_integral_value():
        raise ValueError(f"money {value!r} is finer than one cent; money is stored in whole cents")
    return int(cents)


def format_cents(cents: int) -> str:
    """Render stored cents as the contract's 2 dp money string ("2.04", "0.00")."""
    minor = _as_minor_int("cents", cents)
    return str((Decimal(minor) / Decimal(100)).quantize(Decimal("0.01")))


def format_quantity(minor_units: int, unit: str) -> str:
    """Render a stored minor-unit integer as the contract's 3 dp decimal string.

    Every supported unit's minor step is at most 1/1000 of the unit (kg -> mg,
    L -> mL, pieces -> 1), so the division is exact at 3 dp and no figure is
    rounded away: `"10.000"`, `"1.200"`, `"6.000"` (contracts/http-api.md).
    Negative values render with a leading sign, for movement deltas.
    """
    scale = _scale_for(unit)
    minor = _as_minor_int("quantity", minor_units)
    return str((Decimal(minor) / Decimal(scale)).quantize(Decimal("0.001")))


def resolve_display_unit(base_unit: str, display_unit: str | None) -> str:
    """The unit a quantity is shown in: the chosen display unit, else the registered one.

    `None` means "no preference has been set", which renders exactly as the
    registered unit — so an ingredient that has never been given a display
    preference reads identically to before this feature existed.
    """
    if display_unit is None:
        return base_unit
    _display_scale(base_unit, display_unit)
    return display_unit


def _display_scale(base_unit: str, display_unit: str) -> int:
    """Minor units per one `display_unit`, refusing a display unit that is not a sub-unit of `base_unit`."""
    try:
        scale = DISPLAY_UNITS[base_unit][display_unit]
    except KeyError:
        supported = ", ".join(sorted(DISPLAY_UNITS.get(base_unit, {}))) or "(none)"
        raise ValueError(
            f"display_unit {display_unit!r} is not a display unit for {base_unit!r}; supported: {supported}"
        ) from None
    return scale


def format_display_quantity(minor_units: int, base_unit: str, display_unit: str | None) -> str:
    """Render a stored minor-unit integer in the ingredient's preferred display unit.

    When no preference is set (or it is the registered unit) this is exactly
    `format_quantity`, so the default rendering is byte-identical to the contract's
    3 dp string. When a smaller unit is chosen the value is a whole number: every
    quantity is stored as a multiple of `quantity_step` (a gram for kg, a millilitre
    for L, one piece), and that step is a multiple of the display divisor, so the
    division is exact and nothing is rounded — `"5000"` mL, not `"5000.000"` mL.
    Negative values render with a leading sign, for movement deltas.
    """
    minor = _as_minor_int("quantity", minor_units)
    if display_unit is None or display_unit == base_unit:
        return format_quantity(minor, base_unit)
    scale = _display_scale(base_unit, display_unit)
    value = Decimal(minor) / Decimal(scale)
    if value != value.to_integral_value():
        raise ValueError(
            f"quantity {minor} minor units is finer than one {display_unit}; "
            "stock is stored in whole minor units of the registered measure"
        )
    return str(int(value))


def ceil_quantity(quantity_per_batch: int, plates: int, plates_per_batch: int) -> int:
    """Ingredient share for `plates` plates, rounded UP to the minor unit (INV-6).

    `quantity_per_batch` is already in minor units. Exact integer ceil division,
    so a residue such as a third of a gram is never silently dropped.
    """
    quantity = _as_minor_int("quantity_per_batch", quantity_per_batch)
    plate_count = _as_minor_int("plates", plates)
    batch = _as_minor_int("plates_per_batch", plates_per_batch)
    if batch < 1:
        raise ValueError(f"plates_per_batch must be >= 1, got {batch}")
    if plate_count < 0:
        raise ValueError(f"plates must be >= 0, got {plate_count}")
    if quantity < 0:
        raise ValueError(f"quantity_per_batch must be >= 0, got {quantity}")
    return (quantity * plate_count + batch - 1) // batch


def round_half_up(numerator: int, scale: int) -> int:
    """Round `numerator / scale` to a whole cent, halves rounding up (INV-6).

    `numerator` is `unit_cost_cents x quantity_in_minor_units`, `scale` is the
    ingredient's `UNIT_SCALE`. Exact integer arithmetic — no `Decimal` allocation on
    the summarising hot path (a period report rounds one value per movement), and
    identical to `Decimal` `ROUND_HALF_UP`: halves round away from zero.
    """
    top = _as_minor_int("numerator", numerator)
    bottom = _as_minor_int("scale", scale)
    if bottom <= 0:
        raise ValueError(f"scale must be > 0, got {bottom}")
    if top >= 0:
        return (top + bottom // 2) // bottom
    return -((-top + bottom // 2) // bottom)
