"""The contract error envelope (contracts/http-api.md §Error format).

`{"error": {"code", "message", "details"}}` is the only shape a non-2xx response
may have, so it is built in one place: `app.auth` raises `UNAUTHORIZED` with the
inner object as `HTTPException.detail`, and `app.main`'s handlers wrap every
other failure — FastAPI's 404, Pydantic's 422, an unhandled exception — into the
same body.

Codes outside the contract's five (`VALIDATION_ERROR` 400, `MISSING_PRICE` 400,
`UNAUTHORIZED` 401, `NOT_FOUND` 404, `INSUFFICIENT_STOCK` 409) keep their status
and are labelled by class: a 4xx the API never intends is a bad request, a 5xx is
the server failing.
"""

from typing import Any


def envelope(code: str, message: str, details: list[str] | None = None) -> dict[str, Any]:
    """The contract's error body."""
    return {"error": {"code": code, "message": message, "details": details or []}}
