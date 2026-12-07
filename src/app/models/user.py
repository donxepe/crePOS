"""The staff account entity (data-model.md §User; research R7).

`login_name` is unique because it is the attribution key for every write:
`StockMovement.user_id` (T011) references it, so a movement cannot be recorded
against a name the database does not have (FR-003).

Passwords are hashed with the standard library only — `hashlib.pbkdf2_hmac`
with a random per-user salt — because the constitution's dependency rule
forbids pulling in a hashing package for one feature (research R7). The stored
value is self-describing so a later bump of `ITERATIONS` does not invalidate
accounts seeded with the old count:

    pbkdf2_sha256$<iterations>$<salt_hex>$<digest_hex>

Verification compares digests with `hmac.compare_digest`, so a wrong password
does not leak how many leading bytes matched.
"""

import hashlib
import hmac
import secrets
from datetime import datetime
from enum import Enum

from sqlalchemy import DateTime
from sqlalchemy import Enum as SQLAlchemyEnum
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models import utc_now

ALGORITHM = "pbkdf2_sha256"
ITERATIONS = 210_000  # OWASP's recommendation for PBKDF2-SHA256 (research R7)
SALT_BYTES = 16
MAX_ITERATIONS = 1_000_000  # upper bound on what a stored hash may ask for


class UserRole(Enum):
    """The staff roles (design D3; order-lifecycle change 1.3).

    Values equal the spec's role names — `clerk` and `manager`, like the
    order-lifecycle enums — and the text stored in the database is the
    member name, which is what SQLAlchemy's `Enum` persists and resolves:
    the 1.3 migration therefore backfills `'MANAGER'`, not the value
    `manager`. The role is the gate for the manager-only transitions —
    cancelling an order at or after `fired`, and comping (3.4, 3.5); every
    other transition is a clerk's.
    """

    CLERK = "clerk"
    MANAGER = "manager"


class User(Base):
    """One row per staff account; the account is created by `cli init` (T014)."""

    __tablename__ = "user"

    id: Mapped[int] = mapped_column(primary_key=True)
    login_name: Mapped[str] = mapped_column(unique=True)  # attribution key, FR-003
    display_name: Mapped[str] = mapped_column()  # shown in movement history
    password_hash: Mapped[str] = mapped_column()  # see the format above
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    # The staff role (D3): the manager-only transitions (cancel at/after
    # `fired`, comp — 3.4/3.5) read this. New accounts default to clerk;
    # the 1.3 migration backfills every pre-change account to manager, so
    # no current user is locked out.
    role: Mapped[UserRole] = mapped_column(SQLAlchemyEnum(UserRole), default=UserRole.CLERK)


def hash_password(password: str) -> str:
    """Return the self-describing PBKDF2 hash for `password`, freshly salted."""
    salt = secrets.token_bytes(SALT_BYTES)
    return f"{ALGORITHM}${ITERATIONS}${salt.hex()}${_digest(password, salt, ITERATIONS).hex()}"


def verify_password(password: str, password_hash: str) -> bool:
    """True only if `password` matches the stored `password_hash`."""
    try:
        algorithm, iterations_text, salt_hex, digest_hex = password_hash.split("$")
        iterations = int(iterations_text)
    except ValueError:
        return False
    if algorithm != ALGORITHM or not 0 < iterations <= MAX_ITERATIONS:
        return False
    try:
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except ValueError:
        return False
    return hmac.compare_digest(_digest(password, salt, iterations), expected)


def _digest(password: str, salt: bytes, iterations: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
