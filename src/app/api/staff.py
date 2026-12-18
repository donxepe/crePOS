"""The staff accounts: manager-gated listing, adding, role change, and password
reset (staff-accounts task 5.2; design D1/D3/D4).

This router is a thin adapter over the shared staff service
(`app.services.staff`): the role validation, the duplicate-login refusal, the
last-manager guard, and the PBKDF2-only password storage are the service's, so
the API inherits them identically from the CLI (design D1). The clerk gate is
the shared `manager_refusal` (`app.authz`, design D3) — the same refusal the
catalog and categories surfaces give — and payloads are parsed by hand like
every other router here, so a wrong type is the request's mistake, not a 422.
Passwords are accepted in request bodies but never echoed: the responses carry
only the row the service builds (id, login name, display name, role).
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.auth import current_user, get_session
from app.authz import manager_refusal
from app.db import begin_immediate
from app.errors import VALIDATION_ERROR, DomainError
from app.models.user import User, UserRole
from app.services.staff import add_staff, list_staff, reset_password, set_role

# The fields each endpoint accepts, for the extra-field refusal that names them.
ADD_FIELDS = ("login_name", "display_name", "password", "role")
ROLE_FIELDS = ("role",)
PASSWORD_FIELDS = ("password",)


class StaffAdd(BaseModel):
    """`{login_name, display_name, password, role}`; `extra="allow"` on purpose
    so an unknown key is refused by name instead of ignored."""

    model_config = ConfigDict(extra="allow")

    login_name: object | None = None
    display_name: object | None = None
    password: object | None = None
    role: object | None = None


class RoleChange(BaseModel):
    """`{role}` — the accepted values (`clerk`, `manager`) are the service's
    rule (design D4); this model only carries the field."""

    model_config = ConfigDict(extra="allow")

    role: object | None = None


class PasswordReset(BaseModel):
    """`{password}` — stored only as the project's PBKDF2 hash, never echoed."""

    model_config = ConfigDict(extra="allow")

    password: object | None = None


def manager_only(user: Annotated[User, Depends(current_user)]) -> User:
    """The staff accounts are manager territory: a clerk is refused with the
    shared gate (design D3) before any handler runs, and an anonymous caller is
    refused by `current_user` itself."""
    if user.role is not UserRole.MANAGER:
        raise manager_refusal(user, subject="the staff accounts")
    return user


def _reject_extra_fields(extra: dict[str, object] | None, *, endpoint: str, allowed: tuple[str, ...]) -> None:
    """Name every field this payload does not accept, instead of ignoring it."""
    if not extra:
        return
    sent = ", ".join(sorted(extra))
    raise DomainError(
        VALIDATION_ERROR,
        f"{endpoint} accepts only {', '.join(allowed)}; {sent} is not a field of this request",
        [f"sent: {sent}"],
    )


def _required_text(raw: object, field: str) -> str:
    """A non-empty string field, passed through as sent: a wrong type or an
    empty value is the request's mistake, refused here so the service never
    sees it (the password is never stripped — it is a credential, not a label).
    """
    if not isinstance(raw, str) or not raw.strip():
        raise DomainError(
            VALIDATION_ERROR,
            f"{field} must be a non-empty string, got {type(raw).__name__} ({raw!r})",
        )
    return raw


def _role_text(raw: object) -> str:
    """The role input as a string; the accepted values and the refusal naming
    them are the service's rule (design D4), not this router's."""
    if not isinstance(raw, str):
        raise DomainError(
            VALIDATION_ERROR,
            f"role must be a string, got {type(raw).__name__} ({raw!r})",
        )
    return raw


def create_staff_router() -> APIRouter:
    """`GET`/`POST /api/staff` and `PUT /api/staff/{id}/role|/password`
    (design D4), all manager-gated."""
    router = APIRouter(prefix="/api/staff")

    @router.get("")
    def list_accounts(
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[User, Depends(manager_only)],
    ) -> list[dict[str, object]]:
        """Every account with its login name, display name, and role — the
        service's listing, never the password hash."""
        return list_staff(session)

    @router.post("", status_code=201)
    def add_account(
        payload: StaffAdd,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[User, Depends(manager_only)],
    ) -> dict[str, object]:
        """Create one account. The role validation and the duplicate-login
        refusal (naming the existing account) are the service's; adding a
        `manager` is never blocked, so a clerk-only kitchen recovers."""
        _reject_extra_fields(payload.model_extra, endpoint="adding a staff account", allowed=ADD_FIELDS)
        login_name = _required_text(payload.login_name, "login_name")
        display_name = _required_text(payload.display_name, "display_name")
        password = _required_text(payload.password, "password")
        role = _role_text(payload.role)
        with begin_immediate(session):
            return add_staff(session, login_name, display_name, password, role)

    @router.put("/{user_id}/role")
    def change_role(
        user_id: int,
        payload: RoleChange,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[User, Depends(manager_only)],
    ) -> dict[str, object]:
        """Change an account's role. The last-manager guard is the service's
        count query (design D2), so the API refuses it naming the situation
        exactly as the CLI does."""
        _reject_extra_fields(payload.model_extra, endpoint="changing a staff role", allowed=ROLE_FIELDS)
        role = _role_text(payload.role)
        with begin_immediate(session):
            return set_role(session, user_id, role)

    @router.put("/{user_id}/password")
    def reset_account_password(
        user_id: int,
        payload: PasswordReset,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[User, Depends(manager_only)],
    ) -> dict[str, object]:
        """Replace an account's password: the new one authenticates at sign-in
        immediately, the old is rejected, and no response echoes the plaintext
        (the service stores only the PBKDF2 hash)."""
        _reject_extra_fields(payload.model_extra, endpoint="resetting a staff password", allowed=PASSWORD_FIELDS)
        password = _required_text(payload.password, "password")
        with begin_immediate(session):
            return reset_password(session, user_id, password)

    return router