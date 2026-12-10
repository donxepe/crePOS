"""The recipe editor and its version history (T030; SC-004, FR-006–FR-011, INV-3).

`GET /recipes` is the catalog: one row per dish with the current version's cost and
margin, plus the "new dish" form. `GET /recipes/{recipe_id}` is the editor for one
dish — name, plates per batch, selling price and ingredient lines — with its whole
version history underneath and the version in force marked as current. Everything
SC-004 asks for (a dish from an empty catalog to production-ready in under ten
minutes, "with no developer contact") is on these two screens: there is no step that
needs a developer, a config file or a restart.

The editor also carries the dish's **topping groups** section (shared-topping-catalog
6.1): every catalog group in name order, badged hidden when it is (D4), with its
visible option count and whether this dish references it (D2), and a toggle that
attaches or detaches the group through the reference endpoints (2.2) — the same
join `recipe_toppings` follows, so the toggle and the intake picker cannot disagree.

Both forms post JSON straight to `POST /api/recipes` and `PUT /api/recipes/{recipe_id}`
via the shared `/static/app.js`, so the page has no second write path (INV-1):
saving from the screen runs `services/recipes.py::save_version`, which appends a
version instead of editing one (FR-007, INV-3) and refuses a line whose ingredient
has no recorded price, naming it (FR-014). After a save the page re-reads the dish
from the database, so the "current" badge comes from `Recipe.current_version_id`
rather than from what the browser just sent.

Both forms also carry a **category picker** (dish-categories 4.3, design D4,
D7): "Uncategorized" first, then every non-retired category in the manager's
display order, the dish's current category selected — so a manager can move a
dish out of its category before retiring it, the unblock path the guarded
retire (D3) needs.

Every figure printed — cost per batch, cost per plate, margin, each line's quantity —
comes from `services/recipes.py::version_summary`, the renderer the recipe API uses,
and the ingredient picker from `services/stock.py::list_stock` (SC-002). Only the
history's newest-first ordering, the `is_current` flag and each line's *current*
unit price (the picker's price in force, shown beside a saved line so the cook sees
an FR-014 refusal coming) are added here.

T016 (feature 003) wires both routes through `layout.render_page` — the shell's
`currency`, `user` and `page` are injected there — and `layout.require_session`, so
a browser navigation without a session gets the `303 → /signin?next=…` redirect
(contracts/pages.md §1, research R2) while API-shaped requests keep the `401`
envelope. An id with no stored dish now splits on `Accept` (research R2, the
data-model validation table): an HTML request gets a `200` page stating the dish
is unknown and linking back to the catalogue; every other caller keeps raising
`DomainError(NOT_FOUND)`, rendered as the `404` envelope exactly as before.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.auth import get_session
from app.errors import NOT_FOUND, DomainError
from app.models import (
    Category,
    ModifierGroup,
    Recipe,
    RecipeLine,
    RecipeModifierGroup,
    RecipeVersion,
    utc_now,
)
from app.services.costing import price_at, version_cost
from app.services.recipes import recipe_header, version_summary
from app.services.stock import list_stock
from app.ui.layout import _wants_html, render_page, require_session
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


def recipe_options(session: Session) -> list[dict[str, object]]:
    """Every saved dish the line picker can offer as a sub-recipe, with its plate cost.

    A recipe is not stock: it has no balance and no price history, so the figure the
    picker prints is what one plate of it costs at today's prices — the number a save
    will use. A dish with no saved version is not offered, because `save_version`
    refuses a line naming one; the cook saves it first, which is the same fix FR-014
    asks for an unpriced ingredient.
    """
    now = utc_now()
    return [
        {
            "id": recipe.id,
            "name": recipe.name,
            "version": recipe.current_version.version,
            "cost_per_plate": format_cents(version_cost(session, recipe.current_version, now).plate_cents),
        }
        for recipe in _loaded_recipes(session)
        if recipe.current_version is not None
    ]


def category_options(session: Session) -> list[dict[str, object]]:
    """Every category the recipe forms' picker can offer (dish-categories D4,
    D7): the non-retired ones in the manager's display order — the same
    ordering `ui/categories.py::category_listing` uses, ties in creation order
    — each row `{id, name}`. A retired category is never offered (spec R5),
    and the picker's own empty "Uncategorized" option is what lets a dish be
    moved out of a category before it is retired (D4)."""
    categories = session.execute(
        select(Category).where(Category.hidden.is_(False)).order_by(Category.sort_order, Category.id)
    ).scalars()
    return [{"id": category.id, "name": category.name} for category in categories]


def editor_header(session: Session, recipe: Recipe) -> dict[str, object]:
    """The header for the editor, with each saved line's *current* cost added.

    `recipe_header` prints the version in force costed at today's prices, but a line
    row also needs its source's cost in force to be readable without opening the
    picker (T016): the cook must see "no price recorded" on the line itself before
    submitting a save the endpoint would refuse (FR-014). A nested dish has no price
    row of its own, so its figure is the cost of one plate of it now — the number the
    next save will use, which is what this version's snapshotted sub-recipe version is
    not.

    Both figures come from `ingredient_options` and `recipe_options` — the same
    `price_at` and `version_cost` the picker prints — so a line and its option can
    never disagree.
    """
    header = recipe_header(session, recipe)
    ingredient_prices = {int(option["id"]): option["unit_cost"] for option in ingredient_options(session)}
    dish_costs = {int(option["id"]): option["cost_per_plate"] for option in recipe_options(session)}
    header["lines"] = [
        {
            **line,
            "unit_cost": (
                dish_costs.get(int(line["recipe_id"]))
                if line["kind"] == "recipe"
                else ingredient_prices.get(int(line["ingredient_id"]))
            ),
        }
        for line in header["lines"]
    ]
    return header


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


def topping_group_options(session: Session, recipe: Recipe) -> list[dict[str, object]]:
    """Every catalog group in name order, with what the recipe page's toggle needs.

    The section lists the whole catalog — hidden entries included, badged the way
    the catalog screen lists them (D4: the soft-hide retains the data, and a dish
    may still reference a group that is hidden now) — each with its name, its
    hidden flag, how many options it visibly offers, and whether this dish
    references it (D2). The page computes nothing: these are the stored rows the
    reference endpoints (2.2) read and write, and the same join `recipe_toppings`
    follows, so the toggle and the intake picker cannot disagree.
    """
    groups = session.execute(
        select(ModifierGroup)
        .where(ModifierGroup.recipe_version_id.is_(None))
        .order_by(ModifierGroup.name)
        .options(selectinload(ModifierGroup.options))
    ).scalars()
    referenced_ids = set(
        session.execute(
            select(RecipeModifierGroup.modifier_group_id).where(RecipeModifierGroup.recipe_id == recipe.id)
        ).scalars()
    )
    return [
        {
            "id": group.id,
            "name": group.name,
            "hidden": group.hidden,
            "referenced": group.id in referenced_ids,
            "option_count": sum(1 for option in group.options if not option.hidden),
        }
        for group in groups
    ]


def _loaded_recipes(session: Session) -> list[Recipe]:
    return list(
        session.execute(
            select(Recipe)
            .options(
                selectinload(Recipe.current_version).selectinload(RecipeVersion.lines).joinedload(RecipeLine.ingredient),
                selectinload(Recipe.category),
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
        user: Annotated[object, Depends(require_session)],
    ):
        """Every dish, its current version's cost and margin, and the new-dish form (SC-004)."""
        return render_page(
            request,
            "recipes.html",
            {
                "recipe": None,
                "recipes": [recipe_header(session, recipe) for recipe in _loaded_recipes(session)],
                "ingredients": ingredient_options(session),
                "nested_dishes": recipe_options(session),
                "categories": category_options(session),
            },
        )

    @router.get("/recipes/{recipe_id}")
    def recipe_editor(
        request: Request,
        recipe_id: int,
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[object, Depends(require_session)],
    ):
        """One dish, editable, with its version history and the current version marked.

        An unknown id answers by `Accept` (research R2, data-model validation table):
        a browser navigation gets the "dish unknown" page with a link back to the
        catalogue; every other caller keeps the `404` `NOT_FOUND` envelope of
        `http-api.md` verbatim.
        """
        recipe = session.get(Recipe, recipe_id)
        if recipe is None:
            if _wants_html(request):
                return render_page(request, "recipe_unknown.html", {"recipe_id": recipe_id})
            raise DomainError(NOT_FOUND, f"recipe {recipe_id} does not exist")
        return render_page(
            request,
            "recipes.html",
            {
                "recipe": editor_header(session, recipe),
                "history": version_history(session, recipe),
                "ingredients": ingredient_options(session),
                "nested_dishes": recipe_options(session),
                "topping_groups": topping_group_options(session, recipe),
                "categories": category_options(session),
            },
        )

    return router
