"""SQLAlchemy entities for crePOS (one module per entity, per data-model.md).

`utc_now` is the shared default for every timestamp column: SQLite has no
`timestamptz`, so timestamps are stored as naive UTC and the API layer renders
them with an offset (contracts/http-api.md).
"""

from datetime import UTC, datetime


def utc_now() -> datetime:
    """The current UTC time."""
    return datetime.now(UTC)
