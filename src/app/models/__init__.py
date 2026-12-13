"""SQLAlchemy entities for crePOS (one module per entity, per data-model.md).

Importing this package registers every entity on `app.db.Base.metadata`, which is
what startup needs before `create_all` runs. `utc_now` is the shared default for
every timestamp column: SQLite has no `timestamptz`, so timestamps are stored as
naive UTC and the API layer renders them with an offset (contracts/http-api.md).
"""

from datetime import UTC, datetime

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine, Inspector

from app.db import Base


def utc_now() -> datetime:
    """The current UTC time."""
    return datetime.now(UTC)


from app.models.category import Category
from app.models.ingredient import Ingredient, IngredientPrice, IngredientStock
from app.models.modifier import ModifierGroup, ModifierOption, ModifierOptionIngredient
from app.models.movement import MovementType, StockMovement
from app.models.order import (
    Order,
    OrderChannel,
    OrderEvent,
    OrderLine,
    OrderLineModifier,
    OrderStatus,
)
from app.models.production import ProductionEntry, ProductionLine
from app.models.recipe import Recipe, RecipeLine, RecipeModifierGroup, RecipeVersion
from app.models.sale import PaymentMethod, Sale, SaleLine
from app.models.user import User, UserRole

__all__ = [
    "Category",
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
    "OrderLineModifier",
    "OrderStatus",
    "PaymentMethod",
    "ProductionEntry",
    "ProductionLine",
    "Recipe",
    "RecipeLine",
    "RecipeModifierGroup",
    "RecipeVersion",
    "Sale",
    "SaleLine",
    "StockMovement",
    "User",
    "UserRole",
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


def _column_names(inspector: Inspector, table: str) -> set[str]:
    """The columns `table` carries — the idempotence probe a migration reads."""
    return {column["name"] for column in inspector.get_columns(table)}


def _migrate_order_lifecycle(engine: Engine) -> None:
    """Add the order-lifecycle foundation columns to an existing kitchen (1.3).

    Three additions, each idempotent — a column that already exists is left
    alone, and a table that does not exist is left to `create_schema`:

    - `user.role` (D3): every pre-change account becomes `MANAGER` so no
      current user is locked out of the manager-only transitions (3.4, 3.5);
      new accounts are created by the ORM as `clerk`. The stored text is the
      enum member's name — what `SQLAlchemyEnum` persists and resolves — so
      the backfill writes `MANAGER`, not the value `manager`.
    - `sale.order_id` (D1): the settlement link, nullable — the sales that
      predate orders keep `NULL` and stay valid.
    - `production_entry.order_line_id` (D6): the production link, nullable —
      unlinked batch production keeps `NULL` and is unchanged.

    The `REFERENCES` clauses may name tables that do not exist yet: SQLite
    resolves the target at DML time, and `create_all` below builds `order`
    and `order_line` before any row can point at them. Existing rows are
    never checked against the new links. SQLite supports `ADD COLUMN` of a
    nullable column directly, and of a `NOT NULL` column whose default fills
    the rows that exist today, so no table copy is needed. The `PLATFORM`
    payment method (D5) needs no DDL at all: the enum column carries no
    CHECK constraint, so an upgraded database accepts it as-is.
    """
    inspector = inspect(engine)
    tables = inspector.get_table_names()

    def _needs(table: str, column: str) -> bool:
        return table in tables and column not in _column_names(inspector, table)

    with engine.begin() as connection:
        if _needs("user", "role"):
            connection.execute(
                text("ALTER TABLE user ADD COLUMN role VARCHAR NOT NULL DEFAULT 'MANAGER'")
            )
        if _needs("sale", "order_id"):
            connection.execute(
                text('ALTER TABLE sale ADD COLUMN order_id INTEGER REFERENCES "order"(id)')
            )
        if _needs("production_entry", "order_line_id"):
            connection.execute(
                text(
                    'ALTER TABLE production_entry ADD COLUMN order_line_id '
                    'INTEGER REFERENCES "order_line"(id)'
                )
            )


# The current `ModifierGroup` shape, hand-written to mirror what `create_all`
# emits for the entity (catalog-group-creation-fix design D3): the anchor nullable,
# `hidden` present, one group of a given name per version. A kitchen rebuilt into
# this shape is recognised by the `create_all` below as already present and in
# agreement, so the two never drift.
_MODIFIER_GROUP_NEW = """CREATE TABLE modifier_group_new (
    id INTEGER NOT NULL,
    recipe_version_id INTEGER,
    name VARCHAR NOT NULL,
    hidden BOOLEAN NOT NULL DEFAULT 0,
    PRIMARY KEY (id),
    UNIQUE (recipe_version_id, name),
    FOREIGN KEY(recipe_version_id) REFERENCES recipe_version (id)
)"""


def _anchor_is_still_required(engine: Engine) -> bool:
    """Whether `modifier_group.recipe_version_id` is still `NOT NULL` (design D2).

    Nullability, not the presence of `hidden`, is the probe: a kitchen whose ADD
    COLUMN step already ran carries `hidden` *and* the legacy constraint, so
    probing for the column would wrongly skip the rebuild. A database with no
    `modifier_group` at all is left to `create_all`, the house idempotence rule.
    """
    inspector = inspect(engine)
    if "modifier_group" not in inspector.get_table_names():
        return False
    for column in inspector.get_columns("modifier_group"):
        if column["name"] == "recipe_version_id":
            return not column["nullable"]
    return False


def _detach_the_group_anchor(engine: Engine) -> None:
    """Rebuild `modifier_group` in place so a global group can be created
    (catalog-group-creation-fix design D1/D3/D4).

    `modifier_group` shipped (5a3743d) with `recipe_version_id INTEGER NOT NULL`:
    groups were per-version snapshots. The shared-topping-catalog rewire made the
    column nullable in the model, but SQLite cannot drop a `NOT NULL` in place, so
    the rewire's own migration only added the columns above and left the constraint
    behind. A kitchen that predates the rewire therefore refuses every global group —
    `POST /api/modifier-groups` fails with an `IntegrityError` and the catalog
    screen's "Create group" answers 500. This is that detach, healed automatically
    at startup: no operator runs SQL against a production database.

    The old shape is a strict subset of the new one (id, recipe_version_id, name,
    plus `hidden` appended by the ADD COLUMN step), so rows are copied with their
    ids preserved and nothing is rewritten or dropped: every `recipe_modifier_group`
    reference and order-line snapshot keeps resolving, and a legacy version-scoped
    group stays version-scoped.

    Foreign keys are switched off around the rebuild because the pragma is a no-op
    inside a transaction and `DROP TABLE` with it on runs an implicit `DELETE FROM`
    that would fire `recipe_modifier_group`'s reference to the table mid-rebuild.
    `foreign_key_check` runs afterwards and aborts loudly on any violation rather
    than leaving a half-healed schema, and the pragma is restored to ON before
    returning, so no connection is left weaker than `app.db` promises.
    """
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        connection.commit()  # the pragma autobegins; the rebuild owns its own transaction
        try:
            with connection.begin():
                connection.execute(text("DROP TABLE IF EXISTS modifier_group_new"))
                connection.execute(text(_MODIFIER_GROUP_NEW))
                connection.execute(
                    text(
                        "INSERT INTO modifier_group_new (id, recipe_version_id, name, hidden) "
                        "SELECT id, recipe_version_id, name, hidden FROM modifier_group"
                    )
                )
                connection.execute(text("DROP TABLE modifier_group"))
                connection.execute(text("ALTER TABLE modifier_group_new RENAME TO modifier_group"))
            violations = connection.execute(text("PRAGMA foreign_key_check")).all()
        finally:
            # Restored even when the rebuild raised, so no connection is ever left
            # weaker than `app.db` promises.
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
    if violations:
        # Quality Standards: fail fast with what failed, where, and how to fix it.
        raise RuntimeError(
            f"the modifier_group rebuild left broken catalog references: {violations} — "
            "the kitchen database is inconsistent; restore the backup snapshot taken "
            "before the upgrade (docs/backup.md) and report this"
        )


def _migrate_modifiers(engine: Engine) -> None:
    """Add the modifier columns an existing kitchen is missing (5.1; shared-topping-catalog 1.1).

    `modifier_option.is_substitution` (order-modifiers spec): the marker that
    lets an option express a substitution — removing one component and adding
    another ("Almond milk for dairy") — and that order lines record their
    selection of, with the price delta snapshotted at intake (5.1).

    `hidden` on both catalog tables (shared-topping-catalog D4): the soft-hide
    flag — a hidden group or option drops out of new orders without being
    deleted, and the lines that selected it keep their order-time snapshots.

    Idempotent like every migration here: a column that already exists is left
    alone, and a table that does not exist is left to `create_all` below. Every
    added column is `NOT NULL DEFAULT 0`, so SQLite fills the rows that exist
    today and every catalog entry a shipped kitchen already carries reads back
    unchanged — visible, ordinary. The `order_line_modifier` (5.1) and
    `recipe_modifier_group` (1.1) tables are new, so `create_all` builds them;
    no migration is needed for them.

    `modifier_group.recipe_version_id` is detached last (catalog-group-creation-fix
    D5): an existing table that still carries the legacy `NOT NULL` is rebuilt in
    place, because SQLite cannot drop it with `ALTER TABLE` and a kitchen that
    predates the rewire cannot create a global group until it is. The step runs
    here rather than in a new function — this function owns the catalog schema
    state — and after the ADD COLUMN steps, so an upgraded table already carries
    `hidden` by the time the copy reads it.
    """
    inspector = inspect(engine)
    tables = inspector.get_table_names()

    def _needs(table: str, column: str) -> bool:
        return table in tables and column not in _column_names(inspector, table)

    with engine.begin() as connection:
        if _needs("modifier_group", "hidden"):
            connection.execute(
                text("ALTER TABLE modifier_group ADD COLUMN hidden BOOLEAN NOT NULL DEFAULT 0")
            )
        if _needs("modifier_option", "is_substitution"):
            connection.execute(
                text("ALTER TABLE modifier_option ADD COLUMN is_substitution BOOLEAN NOT NULL DEFAULT 0")
            )
        if _needs("modifier_option", "hidden"):
            connection.execute(
                text("ALTER TABLE modifier_option ADD COLUMN hidden BOOLEAN NOT NULL DEFAULT 0")
            )

    if _anchor_is_still_required(engine):
        _detach_the_group_anchor(engine)


def _migrate_categories(engine: Engine) -> None:
    """Add the `recipe.category_id` link an existing kitchen is missing (dish-categories 1.2).

    The column is the dish's category (design D2): nullable, null means
    uncategorized, so every dish a shipped kitchen already carries reads back
    unchanged — grouping is opt-in per dish. The `category` table itself is
    new, so `create_all` below builds it; no migration is needed for it. The
    `REFERENCES` clause may name a table that does not exist yet: SQLite
    resolves the target at DML time, and `create_all` builds `category` before
    any row can point at it — the same idiom as the order-lifecycle links
    above. SQLite supports `ADD COLUMN` of a nullable column directly, so no
    table copy is needed.
    """
    inspector = inspect(engine)
    if "recipe" not in inspector.get_table_names():
        return
    if "category_id" in _column_names(inspector, "recipe"):
        return
    with engine.begin() as connection:
        connection.execute(
            text("ALTER TABLE recipe ADD COLUMN category_id INTEGER REFERENCES category(id)")
        )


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
    _migrate_order_lifecycle(engine)
    _migrate_modifiers(engine)
    _migrate_categories(engine)
    Base.metadata.create_all(engine)
