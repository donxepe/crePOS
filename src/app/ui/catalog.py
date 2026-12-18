"""The manager-only customization catalog screen (shared-topping-catalog task 5.1).

`GET /catalog` is where a manager curates the shared catalog (design D5): every
catalog group with its options — hidden entries included, because the soft-hide
retains the data (D4) — each option's price delta rendered signed the way the
picker prints it, its substitution marker, what it consumes, and the dishes that
reference it, so a manager sees what an edit will reach before making it. The
listing reads the catalog groups themselves (`recipe_version_id` is null — the
legacy version anchor the catalog replaced), never a version snapshot, and prints
nothing it computes: deltas are `format_cents` of the stored cents and
consumption quantities `format_quantity` of the stored minor units, the same
renderers the catalog endpoints answer with (FR-012).

Every control is a form posting JSON to the manager-gated endpoint that owns the
operation — `/api/modifier-groups…` (task 2.1) — via the shared `/static/app.js`,
so the page has no second write path (INV-1) and reloads after every write to
re-read the catalog from the database. The screen is manager territory end to
end: a clerk navigating here gets the page that states the refusal in words and
links back (the unknown-dish pattern), and every other caller keeps the
endpoints' own refusal — `manager_refusal`, the same error `manager_only`
raises. The nav link is manager-only too (`base.html`), so a clerk is never
offered the screen.

Like every other page, the route goes through `layout.render_page` (the shell's
`currency`, `user` and `page` are injected there) and `layout.require_session`,
so a browser navigation without a session gets the `303 → /signin?next=…`
redirect (contracts/pages.md §1) while API-shaped requests keep the `401`
envelope.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.auth import get_session
from app.authz import manager_refusal
from app.models.modifier import ModifierGroup, ModifierOption, ModifierOptionIngredient
from app.models.recipe import Recipe, RecipeModifierGroup
from app.models.user import User, UserRole
from app.ui.layout import _wants_html, render_page, require_session
from app.units import format_cents, format_quantity


def _signed(delta: str) -> str:
    """A price delta as the intake picker prints it: "+0.50"; a negative one keeps
    `format_cents`' own minus (the same rule `recipe_toppings` renders by)."""
    return delta if delta.startswith("-") else f"+{delta}"


def catalog_listing(session: Session) -> list[dict[str, object]]:
    """Every catalog group in name order, hidden entries included (D4: the soft-hide
    retains the data, so the screen shows what is hidden, not only what is offered),
    each with its options in id order — the option's name, its whole-cent delta and
    the signed rendering of it, the substitution marker, its hidden flag, and its
    consumption rows as the endpoint renders them — plus the dishes that reference
    the group, so the screen names what a live edit will reach (design D4's risk
    note: the UI labels the change as applying to every referencing dish)."""
    groups = session.execute(
        select(ModifierGroup)
        .where(ModifierGroup.recipe_version_id.is_(None))
        .order_by(ModifierGroup.name)
        .options(
            selectinload(ModifierGroup.options)
            .joinedload(ModifierOption.ingredients)
            .joinedload(ModifierOptionIngredient.ingredient)
        )
    ).scalars()
    references: dict[int, list[str]] = {}
    for group_id, dish_name in session.execute(
        select(RecipeModifierGroup.modifier_group_id, Recipe.name)
        .join(Recipe, Recipe.id == RecipeModifierGroup.recipe_id)
        .order_by(Recipe.name)
    ).all():
        references.setdefault(group_id, []).append(dish_name)
    return [
        {
            "id": group.id,
            "name": group.name,
            "hidden": group.hidden,
            "referenced_by": references.get(group.id, []),
            "options": [
                {
                    "id": option.id,
                    "name": option.name,
                    "price_delta_cents": option.price_delta_cents,
                    "price_delta": _signed(format_cents(option.price_delta_cents)),
                    "is_substitution": option.is_substitution,
                    "hidden": option.hidden,
                    "consumption": [
                        {
                            "ingredient": row.ingredient.name,
                            "quantity": format_quantity(row.quantity_per_batch, row.ingredient.unit_of_measure),
                            "unit": row.ingredient.unit_of_measure,
                        }
                        for row in option.ingredients
                    ],
                }
                for option in group.options
            ],
        }
        for group in groups
    ]


def create_catalog_ui_router() -> APIRouter:
    """`GET /catalog`: the manager-only customization catalog screen (5.1, D5)."""
    router = APIRouter()

    @router.get("/catalog")
    def catalog_page(
        request: Request,
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[User, Depends(require_session)],
    ):
        """The catalog, manager-gated: a clerk gets the refusal page in words (the
        unknown-dish pattern) or the endpoints' own refusal envelope, verbatim."""
        if user.role is not UserRole.MANAGER:
            # The screen is manager territory end to end (D5): a browser navigation
            # gets the page that states the refusal and links back; every other
            # caller keeps `manager_only`'s own refusal, the same error it raises.
            if _wants_html(request):
                return render_page(request, "catalog_forbidden.html", {"role": user.role.value})
            raise manager_refusal(user, subject="the customization catalog")
        return render_page(request, "catalog.html", {"groups": catalog_listing(session)})

    return router
