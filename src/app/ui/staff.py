"""The manager-only staff accounts screen (staff-accounts task 6.2, design D6).

`GET /staff` is where a manager manages the kitchen's accounts: every account
in creation order, each row carrying its login name, display name, and role as
the spec's value, and offering changing the role and resetting the password.
The listing is the shared staff service's own (`app.services.staff.list_staff`)
— the same rows `GET /api/staff` answers with — so the page prints nothing it
computes and never a second write or derivation path (INV-1); the password hash
is not part of a row and is never rendered.

Every control is a form posting JSON to the manager-gated endpoint that owns
the operation — `/api/staff/{id}/role` and `/api/staff/{id}/password` (task
5.2) — via the shared `/static/app.js`, so the page has no second write path
and reloads after every write to re-read the accounts from the database. The
screen is manager territory end to end: a clerk navigating here gets the page
that states the refusal in words and links back (the unknown-dish pattern), and
every other caller keeps the endpoints' own refusal — `manager_refusal`, the
same error the staff endpoints raise. The nav link is manager-only too
(`base.html`), so a clerk is never offered the screen.

Like every other page, the route goes through `layout.render_page` (the shell's
`currency`, `user` and `page` are injected there) and `layout.require_session`,
so a browser navigation without a session gets the `303 → /signin?next=…`
redirect (contracts/pages.md §1) while API-shaped requests keep the `401`
envelope.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.auth import get_session
from app.authz import manager_refusal
from app.models.user import User, UserRole
from app.services.staff import list_staff
from app.ui.layout import _wants_html, render_page, require_session


def create_staff_ui_router() -> APIRouter:
    """`GET /staff`: the manager-only staff accounts screen (6.2, D6)."""
    router = APIRouter()

    @router.get("/staff")
    def staff_page(
        request: Request,
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[User, Depends(require_session)],
    ):
        """The staff accounts, manager-gated: a clerk gets the refusal page in
        words (the unknown-dish pattern) or the endpoints' own refusal envelope,
        verbatim."""
        if user.role is not UserRole.MANAGER:
            # The screen is manager territory end to end (D6): a browser navigation
            # gets the page that states the refusal and links back; every other
            # caller keeps the endpoints' own refusal, the same error they raise.
            if _wants_html(request):
                return render_page(request, "staff_forbidden.html", {"role": user.role.value})
            raise manager_refusal(user, subject="the staff accounts")
        return render_page(request, "staff.html", {"accounts": list_staff(session)})

    return router