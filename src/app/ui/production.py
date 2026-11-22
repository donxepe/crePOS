"""The production entry page (T037; FR-008, FR-003, SC-002; INV-1, INV-5, INV-6).

`GET /production` is the screen a cook uses to log a run: pick the dish, type the
plate count, submit. Like the stock and recipe pages there is no page-only write
route — the form posts JSON to `POST /api/production` (T036), the same endpoint an
API client hits, so the run goes through `services/production.py::log_production`
and its V-1 check inside one `BEGIN IMMEDIATE` transaction exactly as any other
client's request does (INV-1). A 409 comes back with the contract's shortfall rows
and the page prints them as a list: every ingredient short, what the run needs and
what is on the shelf (spec US3 scenario 2).

Nothing on the screen is computed in the browser. The log rows are
`services/production.py::production_row` — the identical renderer
`GET /api/production` uses — and the balances come from
`services/stock.py::list_stock`, the same rows `GET /api/ingredients` returns, so
the quantity and the total a cook reads are byte-for-byte the quantity the
movement booked (INV-1, INV-5, INV-6): "staff see what left stock, not a figure
that quietly differs from it". After a successful run the page reloads and re-reads
from the database rather than echoing what the browser just posted.

Only the picker ordering and the cap of the printed log are decided here; no
displayed number is derived in this module.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.auth import current_user, get_session
from app.models.ingredient import Ingredient
from app.models.production import ProductionEntry
from app.models.recipe import Recipe, RecipeLine, RecipeVersion
from app.services.production import list_production
from app.services.recipes import recipe_header
from app.services.stock import list_stock

# The page prints the tail of the log; the rest is linked, never hidden, so an
# older run stays reachable through the API's windowed query (FR-008).
RECENT_ENTRIES = 20


def dishes(session: Session) -> list[dict[str, object]]:
    """Every dish in the picker, with the version in force and its lines.

    Each row is `recipe_header` — the same object `GET /api/recipes` prints — so
    the batch size and cost shown beside the dish name are the API's, costed at
    the prices in force now (SC-002).
    """
    recipes = session.execute(
        select(Recipe)
        .options(
            selectinload(Recipe.current_version).selectinload(RecipeVersion.lines).joinedload(RecipeLine.ingredient)
        )
        .order_by(Recipe.name)
    ).scalars()
    return [recipe_header(session, recipe) for recipe in recipes]


def ingredient_units(session: Session) -> dict[int, str]:
    """`ingredient_id -> unit of measure`, for the shortfall list the 409 renders.

    The contract's shortfall rows carry `available` and `required` as bare 3 dp
    strings; the unit comes from here so the screen can say "needs 10.000 kg",
    which is the quantity the run would have booked (INV-6).
    """
    return {
        ingredient.id: ingredient.unit_of_measure
        for ingredient in session.execute(select(Ingredient).order_by(Ingredient.name)).scalars()
    }


def create_production_ui_router() -> APIRouter:
    """`GET /production`: the run form, the on-hand strip and the log."""
    router = APIRouter()

    @router.get("/production")
    def production_page(
        request: Request,
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[object, Depends(current_user)],
    ):
        """Log a run, and show exactly what previous runs took out of stock (FR-008)."""
        entries = list_production(session)[:RECENT_ENTRIES]
        total_entries = session.scalar(select(func.count()).select_from(ProductionEntry)) or 0
        balances = list_stock(session)
        return request.app.state.templates.TemplateResponse(
            request,
            "production.html",
            {
                "currency": request.app.state.config.currency,
                "user": user,
                "dishes": dishes(session),
                "entries": entries,
                "total_entries": total_entries,
                "recent_limit": RECENT_ENTRIES,
                "balances": balances,
                # ingredient id -> unit, so the shortfall rows a 409 returns
                # ("needs 10.000, has 8.500") can be printed with their unit.
                "units": ingredient_units(session),
            },
        )

    return router
