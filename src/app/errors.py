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

`DomainError` is what the service layer raises when a mutation is refused —
`services/stock.py::apply_movement` is the first user. It carries the contract
code and the status that code maps to, so a route never has to translate a
service failure into an envelope itself; `app.main` renders it.
"""

from typing import Any

VALIDATION_ERROR = "VALIDATION_ERROR"
MISSING_PRICE = "MISSING_PRICE"
NOT_FOUND = "NOT_FOUND"
INSUFFICIENT_STOCK = "INSUFFICIENT_STOCK"

# contracts/http-api.md §Error format: the status each code is answered with.
CODE_STATUS = {
    VALIDATION_ERROR: 400,
    MISSING_PRICE: 400,
    NOT_FOUND: 404,
    INSUFFICIENT_STOCK: 409,
}


class DomainError(Exception):
    """A refused operation, in the contract's own vocabulary.

    `details` holds whatever the contract's `details` array needs: plain strings
    for validation refusals, and objects for the per-ingredient shortfalls a
    `INSUFFICIENT_STOCK` response carries (contracts/http-api.md §Error format).
    """

    def __init__(self, code: str, message: str, details: list[object] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or []
        self.status_code = CODE_STATUS.get(code, 400)

    def body(self) -> dict[str, Any]:
        """The response body this error must produce."""
        return envelope(self.code, self.message, self.details)


def envelope(code: str, message: str, details: list[object] | None = None) -> dict[str, Any]:
    """The contract's error body."""
    return {"error": {"code": code, "message": message, "details": details or []}}
