"""SQLAlchemy entities for crePOS (one module per entity, per data-model.md).

Importing this package registers every entity on `app.db.Base.metadata`, which is
what startup needs before `create_all` runs. `utc_now` is the shared default for
every timestamp column: SQLite has no `timestamptz`, so timestamps are stored as
naive UTC and the API layer renders them with an offset (contracts/http-api.md).
"""

from datetime import UTC, datetime

from sqlalchemy.engine import Engine

from app.db import Base


def utc_now() -> datetime:
    """The current UTC time."""
    return datetime.now(UTC)


from app.models.ingredient import Ingredient, IngredientPrice, IngredientStock
from app.models.movement import MovementType, StockMovement
from app.models.production import ProductionEntry, ProductionLine
from app.models.recipe import Recipe, RecipeLine, RecipeVersion
from app.models.user import User

__all__ = [
    "Ingredient",
    "IngredientPrice",
    "IngredientStock",
    "MovementType",
    "ProductionEntry",
    "ProductionLine",
    "Recipe",
    "RecipeLine",
    "RecipeVersion",
    "StockMovement",
    "User",
    "create_schema",
]


def create_schema(engine: Engine) -> None:
    """Create every entity table on `engine`, idempotently (data-model.md).

    Importing this package is what puts the entities on `Base.metadata`, so the
    schema can only be built from here — startup (`app.main.create_app`) and
    `cli init` both call it instead of reaching into `Base` themselves.
    """
    Base.metadata.create_all(engine)
