"""SQLAlchemy entities for crePOS (one module per entity, per data-model.md).

Importing this package registers every entity on `app.db.Base.metadata`, which is
what startup needs before `create_all` runs. `utc_now` is the shared default for
every timestamp column: SQLite has no `timestamptz`, so timestamps are stored as
naive UTC and the API layer renders them with an offset (contracts/http-api.md).
"""

from datetime import UTC, datetime

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from app.db import Base


def utc_now() -> datetime:
    """The current UTC time."""
    return datetime.now(UTC)


from app.models.ingredient import Ingredient, IngredientPrice, IngredientStock
from app.models.modifier import ModifierGroup, ModifierOption, ModifierOptionIngredient
from app.models.movement import MovementType, StockMovement
from app.models.order import Order, OrderChannel, OrderEvent, OrderLine, OrderStatus
from app.models.production import ProductionEntry, ProductionLine
from app.models.recipe import Recipe, RecipeLine, RecipeVersion
from app.models.sale import PaymentMethod, Sale, SaleLine
from app.models.user import User

__all__ = [
    "Ingredient",
    "IngredientPrice",
    "IngredientStock",
    "ModifierGroup",
    "ModifierOption",
    "ModifierOptionIngredient",
    "MovementType",
    "Order",
    "OrderChannel",
    "OrderEvent",
    "OrderLine",
    "OrderStatus",
    "PaymentMethod",
    "ProductionEntry",
    "ProductionLine",
    "Recipe",
    "RecipeLine",
    "RecipeVersion",
    "Sale",
    "SaleLine",
    "StockMovement",
    "User",
    "create_schema",
]


# Feature 004 gave `recipe_line` a second source: a line may now name a sub-recipe
# instead of an ingredient. SQLite can neither add a CHECK constraint to an existing
# table nor drop a NOT NULL, so a kitchen that already exists has its table rebuilt
# in place; a fresh database gets the new shape straight from `create_all` below.
_RECIPE_LINE_NEW = """CREATE TABLE recipe_line_new (
    id INTEGER NOT NULL,
    recipe_version_id INTEGER NOT NULL,
    ingredient_id INTEGER,
    sub_recipe_version_id INTEGER,
    quantity_per_batch INTEGER NOT NULL,
    PRIMARY KEY (id),
    CHECK (quantity_per_batch > 0),
    CHECK ((ingredient_id IS NOT NULL AND sub_recipe_version_id IS NULL)
        OR (ingredient_id IS NULL AND sub_recipe_version_id IS NOT NULL)),
    FOREIGN KEY(recipe_version_id) REFERENCES recipe_version (id),
    FOREIGN KEY(ingredient_id) REFERENCES ingredient (id),
    FOREIGN KEY(sub_recipe_version_id) REFERENCES recipe_version (id)
)"""


def _migrate_recipe_lines(engine: Engine) -> None:
    """Rebuild `recipe_line` in place so it can hold sub-recipe lines (feature 004).

    Idempotent: a database whose table already carries `sub_recipe_version_id` is
    left alone, and a database with no table at all is left to `create_schema`.
    Every existing row keeps its id, version, ingredient and quantity — the old
    shape is a strict subset of the new one, so no data is rewritten or dropped.
    """
    inspector = inspect(engine)
    if "recipe_line" not in inspector.get_table_names():
        return
    if "sub_recipe_version_id" in {column["name"] for column in inspector.get_columns("recipe_line")}:
        return

    with engine.begin() as connection:
        # `foreign_keys` is ON per connection (`app.db._apply_pragmas`); nothing
        # references `recipe_line`, so dropping it cannot orphan a row.
        connection.execute(text("DROP TABLE IF EXISTS recipe_line_new"))
        connection.execute(text(_RECIPE_LINE_NEW))
        connection.execute(
            text(
                "INSERT INTO recipe_line_new (id, recipe_version_id, ingredient_id, quantity_per_batch) "
                "SELECT id, recipe_version_id, ingredient_id, quantity_per_batch FROM recipe_line"
            )
        )
        connection.execute(text("DROP TABLE recipe_line"))
        connection.execute(text("ALTER TABLE recipe_line_new RENAME TO recipe_line"))


def _migrate_ingredient_display_unit(engine: Engine) -> None:
    """Add the `display_unit` column so a kitchen that already exists can set a display preference.

    Idempotent: a database whose `ingredient` table already carries `display_unit`
    is left alone, and a database with no table at all is left to `create_schema`.
    The column is nullable with no default, so every existing row keeps reading in
    its registered unit — the new feature changes nothing for a kitchen that has
    not opted in. SQLite supports `ADD COLUMN` of a nullable column directly, so
    unlike the `recipe_line` rebuild above no table copy is needed.
    """
    inspector = inspect(engine)
    if "ingredient" not in inspector.get_table_names():
        return
    if "display_unit" in {column["name"] for column in inspector.get_columns("ingredient")}:
        return
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE ingredient ADD COLUMN display_unit TEXT"))


def create_schema(engine: Engine) -> None:
    """Create every entity table on `engine`, idempotently (data-model.md).

    Importing this package is what puts the entities on `Base.metadata`, so the
    schema can only be built from here — startup (`app.main.create_app`) and
    `cli init` both call it instead of reaching into `Base` themselves.

    An existing database is migrated first, then `create_all` fills in whatever is
    still missing: the migration runs before `create_all` so that a rebuilt table
    is recognised as already present rather than recreated.
    """
    _migrate_recipe_lines(engine)
    _migrate_ingredient_display_unit(engine)
    Base.metadata.create_all(engine)
