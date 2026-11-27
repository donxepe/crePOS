"""The sign-in route (T008; contracts/pages.md §3, research R1/R3).

`GET /signin` renders for anyone — no session is required — and carries the
validated `next` the browser will navigate to after a successful login. The
form itself posts to the existing `POST /auth/login` (research R1: exactly one
credential-verifying path, `app.auth.authenticate`; this page adds no second
login endpoint, so there is nothing here that touches credentials).

`next` is the redirect's open-redirect guard (research R3, contracts/pages.md
§3): the value must begin with a single `/`, must not begin with `//`, must
contain no scheme or authority, and must not be `/signin` itself — a rejected
value falls back to `/` and the page still renders. The rule is enforced here,
server-side, before the value reaches the template, so a crafted query string
can never send a cook off the kitchen's own origin.
"""

from typing import Annotated
from urllib.parse import urlparse

from fastapi import APIRouter, Query, Request

from app.ui.layout import SIGNIN_PATH, render_page


def safe_next(value: str | None) -> str:
    """The `next` this request may navigate to: an absolute same-origin path, or `/`.

    Rejected (research R3): a missing value, anything not starting with `/`,
    a protocol-relative `//host`, a value carrying a scheme or authority, and
    `/signin` itself (which would loop the browser back to the form). `urlparse`
    is what decides scheme/authority: `/stock?from=x` parses with no scheme and
    no netloc, while `https://evil.example` and `//evil.example` do not.
    """
    if value is None or not value.startswith("/"):
        return "/"
    if value.startswith("//"):
        return "/"
    parsed = urlparse(value)
    if parsed.scheme or parsed.netloc or parsed.path == SIGNIN_PATH:
        return "/"
    return value


def create_signin_router() -> APIRouter:
    """The one screen a cook signs in on; it posts to `/auth/login` (R1)."""
    router = APIRouter()

    @router.get("/signin")
    def signin(request: Request, next: Annotated[str | None, Query()] = None):
        """Render the sign-in page with the validated `next` for the template."""
        return render_page(request, "signin.html", {"next": safe_next(next)})

    return router
