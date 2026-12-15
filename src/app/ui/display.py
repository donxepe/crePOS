"""Render-side display helpers: the staff screens' own language (critique F5).

The API contract keeps ISO-8601 with offset (contracts/http-api.md §Times) and
the stored enums are machine names; the pages must print neither. These helpers
turn a stored timestamp or enum value into the words a cook reads — minute
precision with the zone named, lifecycle states and channels in their kitchen
form — and never raise on input they do not recognise: a page must not die
over a label. Every helper is registered as a Jinja filter in
`app.main.create_app` and used only by the templates.
"""

from datetime import UTC, datetime

# The enums the pages print, in their kitchen form. Unknown values fall back to
# a readable form of the stored text rather than a refusal: the ledger's names
# may outlive a page's map, and a label must never be the reason a page fails.
_CHANNEL_LABELS = {
    "whatsapp": "WhatsApp",
    "uber_eats": "Uber Eats",
    "counter": "Counter",
}

_STATUS_LABELS = {
    "received": "Received",
    "accepted": "Accepted",
    "fired": "Fired",
    "ready": "Ready",
    "handed_off": "Handed off",
    "paid": "Paid",
    "closed": "Closed",
    "cancelled": "Cancelled",
}

_MOVEMENT_LABELS = {
    "RECEIPT": "Receipt",
    "PRODUCTION_USAGE": "Production",
    "WASTE": "Waste",
    "CORRECTION": "Correction",
}

_PAYMENT_LABELS = {
    "CASH": "Cash",
    "CARD": "Card",
    "TRANSFER": "Transfer",
    "PLATFORM": "Platform",
}


def _parsed(value: object) -> datetime | None:
    """The value as a datetime — a stored string, or the datetime itself.

    Contexts differ: API rows carry ISO-8601 strings while ORM-built page
    contexts carry datetimes. Both are the same stored instant.
    """
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def human_time(value: object) -> str:
    """One stored timestamp as `YYYY-MM-DD HH:MM UTC` — minute precision, zone named.

    A naive value is the stored UTC wall clock (app.models.utc_now); an aware
    value is converted. Microseconds and the offset suffix are dropped: the page
    is read by a cook, not by a parser. Unparseable input comes back unchanged
    rather than raising.
    """
    parsed = _parsed(value)
    if parsed is None:
        return value
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def iso_time(value: object) -> str:
    """The stored timestamp as ISO-8601 with an explicit offset, for `datetime=` attributes.

    The stored wall clock is UTC; a naive value gets the offset attached rather
    than left implicit, because a browser parses an offset-less string as local
    wall time and would then print the right digits under the wrong zone.
    Unparseable text comes back unchanged.
    """
    parsed = _parsed(value)
    if parsed is None:
        return value
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.isoformat()


def _label(value: str, mapping: dict[str, str]) -> str:
    """The mapped kitchen word, or a readable form of the stored text."""
    text = str(value)
    return mapping.get(text, text.replace("_", " ").capitalize())


def channel_label(value: str) -> str:
    """An order channel as the kitchen says it (WhatsApp, not `whatsapp`)."""
    return _label(value, _CHANNEL_LABELS)


def status_label(value: str) -> str:
    """An order status as a lifecycle step, not a stored enum."""
    return _label(value, _STATUS_LABELS)


def movement_label(value: str) -> str:
    """A stock movement kind in plain words (Receipt, not `RECEIPT`)."""
    return _label(value, _MOVEMENT_LABELS)


def payment_label(value: str) -> str:
    """A payment method as the money arrived, in plain words."""
    return _label(value, _PAYMENT_LABELS)