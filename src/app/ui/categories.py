"""The manager-only categories screen (dish-categories 4.2).

`GET /categories` is where a manager curates the dish categories (design D6,
parallel to the toppings catalog screen): every category in the manager's
display order — retired ones included, badged, because the guarded retire
keeps the row (design D3) — each with the dishes that reference it, so the
screen names what a retirement will reach before the manager attempts it.
The listing is `category_listing`: ordered by `sort_order`, ties in creation
order, each row exactly `{id, name, sort_order, hidden, referenced_by}` with
the referencing dish names in name order.

Every control is a form posting JSON to the manager-gated endpoint that owns
the operation — `/api/categories…` (2.2) — via the shared `/static/app.js`,
so the page has no second write path (INV-1) and reloads after every write to
re-read the categories from the database. The retire form drives the guarded
retire and keeps the endpoint's own refusal: a category a dish still
references is refused until the dishes are moved out through the recipe
editor's picker (design D4's unblock path). The screen is manager territory
end to end: a clerk navigating here gets the page that states the refusal in
words and links back (the unknown-dish pattern), and every other caller keeps
the endpoints' own refusal — `manager_refusal`, the same error `manager_only`
raises. The nav link is manager-only too (`base.html`), so a clerk is never
offered the screen.

Like every other page, the route goes through `layout.render_page` (the
shell's `currency`, `user` and `page` are injected there) and
`layout.require_session`, so a browser navigation without a session gets the
`303 → /signin?next=…` redirect (contracts/pages.md §1) while API-shaped
requests keep the `401` envelope.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import get_session
from app.authz import manager_refusal
from app.models.category import Category
from app.models.recipe import Recipe
from app.models.user import User, UserRole
from app.ui.layout import _wants_html, render_page, require_session


def category_listing(session: Session) -> list[dict[str, object]]:
    """Every category in the manager's display order, retired ones included
    (the guarded retire keeps the row, design D3), each row exactly
    `{id, name, sort_order, hidden, referenced_by}` — the referencing dish
    names in name order, so the screen names what a retirement will reach.
    Ties in `sort_order` fall back to creation order (`id`), the order new
    categories append in (2.2)."""
    categories = session.execute(select(Category).order_by(Category.sort_order, Category.id)).scalars()
    # The key is the dish's `category_id` — nullable by column type (design D2),
    # but never None: the WHERE below keeps only dishes that carry one.
    references: dict[int | None, list[str]] = {}
    for category_id, dish_name in session.execute(
        select(Recipe.category_id, Recipe.name).where(Recipe.category_id.is_not(None)).order_by(Recipe.name)
    ).all():
        references.setdefault(category_id, []).append(dish_name)
    return [
        {
            "id": category.id,
            "name": category.name,
            "sort_order": category.sort_order,
            "hidden": category.hidden,
            "referenced_by": references.get(category.id, []),
        }
        for category in categories
    ]


def create_categories_ui_router() -> APIRouter:
    """`GET /categories`: the manager-only categories screen (4.2, D6)."""
    router = APIRouter()

    @router.get("/categories")
    def categories_page(
        request: Request,
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[User, Depends(require_session)],
    ):
        """The categories, manager-gated: a clerk gets the refusal page in words
        (the unknown-dish pattern) or the endpoints' own refusal envelope, verbatim."""
        if user.role is not UserRole.MANAGER:
            # The screen is manager territory end to end (D6): a browser navigation
            # gets the page that states the refusal and links back; every other
            # caller keeps `manager_only`'s own refusal, the same error it raises.
            if _wants_html(request):
                return render_page(request, "categories_forbidden.html", {"role": user.role.value})
            raise manager_refusal(user, subject="the dish categories")
        return render_page(request, "categories.html", {"categories": category_listing(session)})

    return router
