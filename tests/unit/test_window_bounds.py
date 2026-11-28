"""Window bounds are UTC wall clock, not the server's local time (T045, FR-008, FR-012).

`parse_window_bound` is shared by `GET /api/production` and `GET /api/summaries/period`,
so a bound that drifts through the machine's timezone makes both endpoints disagree with
`created_at`, which `app.models.utc_now` writes as naive UTC. The pinned values below are
what a cook gets when the box asks for "the last 30 days": a bare date is the whole UTC
day, and an offset-bearing instant is converted to UTC (contracts/http-api.md, research
R3). This machine runs at UTC−06:00, so a naive bound re-zoned by `astimezone` would
arrive six hours late — every run booked before 06:00 UTC would fall out of "today".
"""

from datetime import datetime

import pytest

from app.api.parsing import parse_window_bound
from app.errors import DomainError


def test_bare_from_bound_is_the_start_of_the_utc_day():
    assert parse_window_bound("2026-11-22", "from", is_upper=False) == datetime(2026, 11, 22, 0, 0, 0)


def test_bare_to_bound_is_the_last_microsecond_of_the_utc_day():
    assert parse_window_bound("2026-11-22", "to", is_upper=True) == datetime(2026, 11, 22, 23, 59, 59, 999999)


def test_naive_datetime_bound_is_read_as_utc_not_as_local_time():
    """`from=2026-11-22T01:00:00` means 01:00 UTC, whatever zone the server is in."""
    assert parse_window_bound("2026-11-22T01:00:00", "from", is_upper=False) == datetime(2026, 11, 22, 1, 0, 0)


def test_offset_bound_is_normalised_to_utc():
    assert parse_window_bound("2026-11-22T14:00:00+02:00", "from", is_upper=False) == datetime(2026, 11, 22, 12, 0, 0)
    # a `+` lost in the query string is still the same instant
    assert parse_window_bound("2026-11-22T14:00:00 02:00", "from", is_upper=False) == datetime(2026, 11, 22, 12, 0, 0)


def test_upper_offset_bound_is_an_instant_not_a_day():
    """`to` only extends to end-of-day when it names a bare date; an instant is exact."""
    assert parse_window_bound("2026-11-22T14:00:00+02:00", "to", is_upper=True) == datetime(2026, 11, 22, 12, 0, 0)


def test_unreadable_bound_is_refused_naming_the_field():
    with pytest.raises(DomainError) as exc:
        parse_window_bound("22/11/2026", "from", is_upper=False)
    assert exc.value.code == "VALIDATION_ERROR"
    assert "from=" in exc.value.message
