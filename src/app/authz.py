"""The manager gate (staff-accounts design D3): the one refusal every
manager-only surface gives.

The gate had grown a copy per surface — `api/modifiers.py` and
`api/categories.py` each defined their own `manager_refusal`, and their screens
(`ui/catalog.py`, `ui/categories.py`) imported the endpoint's copy so a
non-HTML caller got the endpoints' refusal verbatim. The staff endpoints need
the same clerk refusal — the delta spec pins that sameness — so the builder
lives here once: each surface names the territory it gates (`subject`), and
the envelope (`VALIDATION_ERROR`, "managing <subject> requires a manager —
user <id> is a <role>") is built in one place, in the contract's own error
vocabulary (contracts/http-api.md §Error format).
"""

from app.errors import VALIDATION_ERROR, DomainError
from app.models.user import User


def manager_refusal(user: User, *, subject: str) -> DomainError:
    """The refusal a manager-only surface gives a clerk: the territory, the
    user, and the role they hold — the same error every surface raises, so the
    screen's own gate states exactly what the endpoints answer."""
    return DomainError(
        VALIDATION_ERROR,
        f"managing {subject} requires a manager — user {user.id} is a {user.role.value}",
    )
