"""Timestamp rendering: the database stores naive UTC, the contract requires an offset.

SQLite has no `timestamptz`, so every timestamp column round-trips as a naive
`datetime` holding a UTC wall-clock time (see `app.models.utc_now`). The API layer
is where the zone is put back: contracts/http-api.md requires "Times are ISO-8601
with offset", and rendering the stored value raw emits `"2026-11-21T19:05:44.827473"`,
which a client would read in its own local time.
"""

from datetime import UTC, datetime


def format_timestamp(value: datetime) -> str:
    """One stored timestamp as ISO-8601 with an explicit offset.

    A naive value is taken as UTC, which is how it was written; an aware value
    keeps the offset it already carries.
    """
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat()
