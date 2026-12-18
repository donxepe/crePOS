"""The shared staff service (staff-accounts design D1/D2): one implementation
of the staff mutation rules the CLI, the API, and the UI all inherit.

The rules, pinned by the delta spec and exercised identically on every
surface:

* a role input is accepted only as the spec's values `clerk` and `manager` —
  never the internal enum member names (design D4) — and anything else is
  refused naming the accepted values, leaving the stored role unchanged;
* an add refuses a duplicate `login_name` naming the existing account, with
  nothing created (the attribution key stays one row per name, FR-003);
* the last-manager guard is a count query here (design D2): a role change
  whose result would leave zero `manager` accounts is refused naming the
  situation, while adding an account with the `manager` role is never
  blocked, so a clerk-only kitchen recovers;
* a password is stored only as the project's PBKDF2 hash (`hash_password`)
  and never echoed.

Services in this house flush and leave the commit to the caller, so a route
or CLI command owns transaction boundaries; refusals are raised in the
contract's own vocabulary (`DomainError`) so no surface has to translate.
"""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.errors import NOT_FOUND, VALIDATION_ERROR, DomainError
from app.models.user import User, UserRole, hash_password

# The accepted role inputs: the spec's values, mapped to their enum members
# (design D4 — the internal member names like `CLERK` are never accepted).
_ACCEPTED_ROLES = {member.value: member for member in UserRole}


def _role_or_refuse(role: str) -> UserRole:
    """The enum member for an accepted role input, refusing anything else.

    The refusal names the accepted values (`clerk`, `manager`) so every
    surface reports the same rule.
    """
    member = _ACCEPTED_ROLES.get(role)
    if member is None:
        accepted = ", ".join(member.value for member in UserRole)
        raise DomainError(
            VALIDATION_ERROR,
            f"role {role!r} is not accepted; accepted values are: {accepted}",
        )
    return member


def _row(user: User) -> dict[str, object]:
    """The account's row as the surfaces show it: id, login name, display
    name, and the role as the spec's value — never the password hash."""
    return {
        "id": user.id,
        "login_name": user.login_name,
        "display_name": user.display_name,
        "role": user.role.value,
    }


def list_staff(session: Session) -> list[dict[str, object]]:
    """Every account with its login name, display name, and role."""
    users = session.scalars(select(User).order_by(User.id)).all()
    return [_row(user) for user in users]


def add_staff(
    session: Session, login_name: str, display_name: str, password: str, role: str
) -> dict[str, object]:
    """Create one account and hand its row back to the caller.

    The role is validated first, then the login name: a duplicate is refused
    naming the existing account with nothing created (FR-003). Adding with
    the `manager` role is never blocked — the last-manager guard only guards
    role *changes*, so a clerk-only kitchen recovers (design D2).
    """
    member = _role_or_refuse(role)
    existing = session.scalar(select(User).where(User.login_name == login_name))
    if existing is not None:
        raise DomainError(
            VALIDATION_ERROR,
            f"login name {login_name!r} is already taken by account {existing.id}",
        )
    user = User(
        login_name=login_name,
        display_name=display_name,
        password_hash=hash_password(password),
        role=member,
    )
    session.add(user)
    session.flush()  # user.id is needed by the row handed back
    return _row(user)


def set_role(session: Session, user_id: int, role: str) -> dict[str, object]:
    """Change an account's role and hand the updated row back.

    An unknown account is refused (`NOT_FOUND`), an unaccepted role is
    refused naming the accepted values, and any change whose result would
    leave zero `manager` accounts is refused naming the situation (design
    D2) — the guard is the count query below, so every surface inherits it
    identically. A refused change leaves the stored role unchanged.
    """
    user = session.get(User, user_id)
    if user is None:
        raise DomainError(NOT_FOUND, f"staff account {user_id} does not exist")
    member = _role_or_refuse(role)
    if user.role is UserRole.MANAGER and member is UserRole.CLERK:
        managers = session.scalar(
            select(func.count()).select_from(User).where(User.role == UserRole.MANAGER)
        )
        if managers <= 1:
            raise DomainError(
                VALIDATION_ERROR,
                "the kitchen needs at least one manager account; this change "
                "would leave it with none",
            )
    user.role = member
    session.flush()
    return _row(user)


def reset_password(session: Session, user_id: int, password: str) -> dict[str, object]:
    """Store a new password for an account as the project's PBKDF2 hash and
    hand the row back — the new password authenticates immediately and the
    old one is rejected; the plaintext is never stored or echoed."""
    user = session.get(User, user_id)
    if user is None:
        raise DomainError(NOT_FOUND, f"staff account {user_id} does not exist")
    user.password_hash = hash_password(password)
    session.flush()
    return _row(user)