"""Failing-first tests for the numeric core (T005; research R3, INV-6).

Rules pinned here, quoted from research R3 / data-model.md:
* quantities are integers in minor units — `UNIT_SCALE` kg = 1_000_000 mg,
  L = 1_000 mL, pieces = 1 — "no floats anywhere in persistence";
* consumed quantities round UP ("rounds up, never truncates");
* money rounds HALF-UP to cents;
* totals sum already-rounded line values, never unrounded inputs.

RED until `src/app/units.py` (T007) exists.
"""

from decimal import Decimal

import pytest

from app.units import (
    DISPLAY_UNITS,
    UNIT_SCALE,
    ceil_quantity,
    format_display_quantity,
    resolve_display_unit,
    round_half_up,
    to_minor,
)

# --- UNIT_SCALE / to_minor ------------------------------------------------------


def test_unit_scale_is_the_minor_unit_divisor():
    assert UNIT_SCALE == {"kg": 1_000_000, "L": 1_000, "pieces": 1}


@pytest.mark.parametrize(
    ("value", "unit", "expected"),
    [
        ("10.000", "kg", 10_000_000),
        ("0.400", "L", 400),
        ("0.100", "kg", 100_000),
        ("5.000", "kg", 5_000_000),
        ("3", "pieces", 3),
        (5, "L", 5_000),
        (Decimal("1.5"), "L", 1_500),
        ("0.033334", "kg", 33_334),
    ],
)
def test_to_minor_converts_display_values_to_integer_minor_units(value, unit, expected):
    assert to_minor(value, unit) == expected


def test_to_minor_rejects_unknown_unit():
    with pytest.raises(ValueError, match="gallon"):
        to_minor("1.000", "gallon")


def test_to_minor_rejects_floats():
    # "Decimal in services, integers at rest" — a float input would silently
    # drift before it ever reached the database.
    with pytest.raises(TypeError, match="float"):
        to_minor(1.5, "kg")


def test_to_minor_rejects_quantities_finer_than_the_minor_unit():
    # Half a milligram cannot be stored; truncating it would drop stock.
    with pytest.raises(ValueError, match="minor unit"):
        to_minor("0.0000005", "kg")


def test_to_minor_round_trips_a_stored_minor_unit():
    assert to_minor("0.033334", "kg") == 33_334


# --- rounding: consumption rounds UP (INV-6) ----------------------------------


@pytest.mark.parametrize(
    ("quantity_per_batch", "plates", "plates_per_batch", "expected"),
    [
        (100_000, 1, 3, 33_334),  # quickstart Scenario H: not 33_333
        (1_000_000, 30, 20, 1_500_000),  # divides exactly
        (200_000, 1, 20, 10_000),
        (100_000, 7, 3, 233_334),
        (1_000, 1, 1_000, 1),
        (1_000_000, 1, 3, 333_334),
    ],
)
def test_ceil_quantity_rounds_up_never_truncates(quantity_per_batch, plates, plates_per_batch, expected):
    assert ceil_quantity(quantity_per_batch, plates, plates_per_batch) == expected


def test_ceil_quantity_never_under_deducts():
    # The deduction must cover the true share: quantity * plates / plates_per_batch
    # is always <= the returned value, and the difference is < 1 minor unit.
    for quantity, plates, batch in [(100_000, 1, 3), (400, 7, 20), (1_000_000, 41, 20)]:
        used = ceil_quantity(quantity, plates, batch)
        exact = Decimal(quantity) * plates / batch
        assert used >= exact > used - 1


def test_ceil_quantity_rejects_an_invalid_batch():
    with pytest.raises(ValueError, match="plates_per_batch"):
        ceil_quantity(100_000, 1, 0)


def test_ceil_quantity_rejects_floats():
    with pytest.raises(TypeError, match="float"):
        ceil_quantity(100_000, 1.5, 3)


# --- rounding: money rounds HALF-UP to cents (INV-6) --------------------------


@pytest.mark.parametrize(
    ("numerator", "scale", "expected"),
    [
        (60 * 33_334, 1_000_000, 2),  # 2.00004 cents -> 2 (Scenario H line cost)
        (5, 10, 1),  # 0.5 -> 1, not banker's rounding
        (25, 10, 3),  # 2.5 -> 3
        (4, 1_000, 0),
        (204, 1, 204),
        (90 * 1_500_000, 1_000_000, 135),
    ],
)
def test_round_half_up_rounds_money_to_whole_cents(numerator, scale, expected):
    assert round_half_up(numerator, scale) == expected


def test_round_half_up_rejects_a_zero_scale():
    with pytest.raises(ValueError, match="scale"):
        round_half_up(100, 0)


def test_totals_sum_already_rounded_line_values():
    # Two lines that each round to 1 cent from 0.5: summing the unrounded
    # numerators first would report 1 cent instead of 2 (INV-6).
    lines = [(1, 500), (1, 500)]  # (unit_cost_cents, quantity in minor units), scale = 1_000 (L)
    assert sum(round_half_up(cost * quantity, 1_000) for cost, quantity in lines) == 2
    assert round_half_up(sum(cost * quantity for cost, quantity in lines), 1_000) == 1


# --- hand-checked figures from quickstart --------------------------------------


def test_demo_recipe_batch_cost_is_204_cents():
    # flour 0.60/kg x 1.000 kg + milk 0.90/L x 0.400 L + butter 5.00/kg x 0.200 kg
    # + sugar 0.80/kg x 0.100 kg = 204 cents, exact.
    lines = [(60, "kg", "1.000"), (90, "L", "0.400"), (500, "kg", "0.200"), (80, "kg", "0.100")]
    batch_cost = sum(
        round_half_up(unit_cost * to_minor(quantity, unit), UNIT_SCALE[unit])
        for unit_cost, unit, quantity in lines
    )
    assert batch_cost == 204
    assert round_half_up(batch_cost, 20) == 10  # cost per plate, 20 plates/batch


def test_logging_30_plates_costs_306_cents():
    # Scenario B: 30 plates of a 20-plate batch -> 1.5 batches of each line.
    lines = [(60, "kg", 1_000_000), (90, "L", 400), (500, "kg", 200_000), (80, "kg", 100_000)]
    total = 0
    for unit_cost, unit, quantity_per_batch in lines:
        used = ceil_quantity(quantity_per_batch, 30, 20)
        total += round_half_up(unit_cost * used, UNIT_SCALE[unit])
    assert total == 306


def test_one_plate_of_a_three_plate_batch_leaves_no_residue():
    # Scenario H: ceil(100_000 mg x 1 / 3) = 33_334 mg; cost 2 cents.
    used = ceil_quantity(100_000, 1, 3)
    assert used == 33_334
    assert round_half_up(60 * used, UNIT_SCALE["kg"]) == 2


def test_no_result_is_a_float():
    values = [
        UNIT_SCALE["kg"],
        to_minor("10.000", "kg"),
        ceil_quantity(100_000, 1, 3),
        round_half_up(2_000_040, 1_000_000),
    ]
    assert all(isinstance(value, int) and not isinstance(value, float) for value in values)


# --- preferred display unit ---------------------------------------------------


def test_display_units_are_sub_units_of_the_registered_unit():
    """A registered unit may be shown in itself or a smaller sub-unit, never a larger or unrelated one."""
    assert DISPLAY_UNITS == {
        "kg": {"kg": 1_000_000, "g": 1_000},
        "L": {"L": 1_000, "mL": 1},
        "pieces": {"pieces": 1},
    }
    for base, options in DISPLAY_UNITS.items():
        assert base in options, "the registered unit is always a valid display choice"
        for divisor in options.values():
            assert divisor <= UNIT_SCALE[base], "a display unit is never larger than the registered one"


def test_resolve_display_unit_defaults_to_the_registered_unit():
    assert resolve_display_unit("kg", None) == "kg"
    assert resolve_display_unit("kg", "g") == "g"
    assert resolve_display_unit("L", "mL") == "mL"


def test_resolve_display_unit_rejects_a_unit_that_is_not_a_sub_unit():
    with pytest.raises(ValueError, match="not a display unit"):
        resolve_display_unit("kg", "L")
    with pytest.raises(ValueError, match="not a display unit"):
        resolve_display_unit("L", "g")


def test_no_preference_renders_exactly_as_the_registered_unit():
    # An ingredient that has never opted in must read byte-identically to before.
    assert format_display_quantity(10_000_000, "kg", None) == "10.000"
    assert format_display_quantity(400, "L", None) == "0.400"
    assert format_display_quantity(7, "pieces", None) == "7.000"
    assert format_display_quantity(-2_000, "L", None) == "-2.000"


@pytest.mark.parametrize(
    ("minor", "base", "display", "expected"),
    [
        (10_000_000, "kg", "g", "10000"),
        (1_000_000, "kg", "g", "1000"),
        (1_500_000, "kg", "g", "1500"),
        (-2_500_000, "kg", "g", "-2500"),
        (1_000, "L", "mL", "1000"),
        (400, "L", "mL", "400"),
        (-350, "L", "mL", "-350"),
        (7, "pieces", "pieces", "7.000"),
    ],
)
def test_display_quantity_renders_the_stored_integer_in_the_chosen_unit(minor, base, display, expected):
    """The smaller display unit renders a whole number: the stored step divides the divisor exactly."""
    assert format_display_quantity(minor, base, display) == expected


def test_display_quantity_never_rounds_a_value():
    # 1.5 kg is 1500 g exactly, not 1500.000 and not a truncated 1499.
    assert format_display_quantity(to_minor("1.5", "kg"), "kg", "g") == "1500"
    assert format_display_quantity(to_minor("0.75", "L"), "L", "mL") == "750"


def test_display_quantity_rejects_a_display_unit_that_is_not_a_sub_unit():
    with pytest.raises(ValueError, match="not a display unit"):
        format_display_quantity(1_000_000, "kg", "mL")
