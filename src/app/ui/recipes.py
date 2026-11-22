"""The recipe editor and its version history (T030; SC-004, FR-006–FR-011, INV-3).

`GET /recipes` is the catalog: one row per dish with the current version's cost and
margin, plus the "new dish" form. `GET /recipes/{recipe_id}` is the editor for one
dish — name, plates per batch, selling price and ingredient lines — with its whole
version history underneath and the version in force marked as current. Everything
SC-004 asks for (a dish from an empty catalog to production-ready in under ten
minutes, "with no developer contact") is on these two screens: there is no step that
needs a developer, a config file or a restart.

Both forms post JSON straight to `POST /api/recipes` and `PUT /api/recipes/{recipe_id}`,
so the page has no second write path (INV-1): saving from the screen runs
`services/recipes.py::save_version`, which appends a version instead of editing one
(FR-007, INV-3) and refuses a line whose ingredient has no recorded price, naming it
(FR-014). After a save the page re-reads the dish from the database, so the "current"
badge comes from `Recipe.current_version_id` rather than from what the browser just
sent.

Every figure printed — cost per batch, cost per plate, margin, each line's quantity —
comes from `services/recipes.py::version_summary`, the renderer the recipe API uses,
and the ingredient picker from `services/stock.py::list_stock` (SC-002). Only the
history's newest-first ordering and the `is_current` flag are added here.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.auth import current_user, get_session
from app.errors import NOT_FOUND, DomainError
from app.models import Recipe, RecipeLine, RecipeVersion, utc_now
from app.services.costing import price_at
from app.services.recipes import recipe_header, version_summary
from app.services.stock import list_stock
from app.units import format_cents


def ingredient_options(session: Session) -> list[dict[str, object]]:
    """Every ingredient the line picker can offer, with the unit cost in force now.

    The cost is printed in the option label because FR-014 refuses to save a line for
    an ingredient nobody has ever bought: showing "no price recorded" here lets the
    cook fix the price before the save is refused rather than after.
    """
    now = utc_now()
    options = []
    for row in list_stock(session):
        ingredient_id = int(row["id"])
        unit_cost = price_at(session, ingredient_id, now)
        options.append(
            {
                "id": ingredient_id,
                "name": row["name"],
                "unit_of_measure": row["unit_of_measure"],
                "unit_cost": format_cents(unit_cost) if unit_cost is not None else None,
            }
        )
    return options


def version_history(session: Session, recipe: Recipe) -> list[dict[str, object]]:
    """Every version of `recipe`, newest first, each marked with whether it is current.

    Each row is the API's own summary, costed at that version's `created_at`, so an old
    version still shows the prices it was saved with (research R4). `is_current` is the
    only thing this page adds to it.
    """
    versions = session.execute(
        select(RecipeVersion)
        .options(selectinload(RecipeVersion.lines).joinedload(RecipeLine.ingredient))
        .where(RecipeVersion.recipe_id == recipe.id)
        .order_by(RecipeVersion.version.desc())
    ).scalars()
    current_version_id = recipe.current_version_id
    return [
        {**version_summary(session, version, version.created_at), "is_current": version.id == current_version_id}
        for version in versions
    ]


def _loaded_recipes(session: Session) -> list[Recipe]:
    return list(
        session.execute(
            select(Recipe)
            .options(
                selectinload(Recipe.current_version).selectinload(RecipeVersion.lines).joinedload(RecipeLine.ingredient)
            )
            .order_by(Recipe.name)
        ).scalars()
    )


def create_recipes_ui_router() -> APIRouter:
    """`GET /recipes` and `GET /recipes/{recipe_id}`: the catalog, the editor, the history."""
    router = APIRouter()

    @router.get("/recipes")
    def recipe_catalog(
        request: Request,
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[object, Depends(current_user)],
    ):
        """Every dish, its current version's cost and margin, and the new-dish form (SC-004)."""
        return request.app.state.templates.TemplateResponse(
            request,
            "recipes.html",
            {
                "currency": request.app.state.config.currency,
                "user": user,
                "recipe": None,
                "recipes": [recipe_header(session, recipe) for recipe in _loaded_recipes(session)],
                "ingredients": ingredient_options(session),
            },
        )

    @router.get("/recipes/{recipe_id}")
    def recipe_editor(
        request: Request,
        recipe_id: int,
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[object, Depends(current_user)],
    ):
        """One dish, editable, with its version history and the current version marked."""
        recipe = session.get(Recipe, recipe_id)
        if recipe is None:
            raise DomainError(NOT_FOUND, f"recipe {recipe_id} does not exist")
        return request.app.state.templates.TemplateResponse(
            request,
            "recipes.html",
            {
                "currency": request.app.state.config.currency,
                "user": user,
                "recipe": recipe_header(session, recipe),
                "history": version_history(session, recipe),
                "ingredients": ingredient_options(session),
            },
        )

    return router
