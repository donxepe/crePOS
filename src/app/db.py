"""The one place the kitchen database is opened: a single SQLite file, WAL, and
the transaction the stock mutation path uses (research R2, R5).

Every connection carries the pragmas that make the data model's guarantees real:
WAL so reads never block on a write, a 5 s `busy_timeout` so a contended writer
waits instead of erroring, and foreign-key enforcement, which SQLite leaves off
by default. `begin_immediate` is the transaction wrapper for the single stock
mutation path (`services/stock.py::apply_movement` and the production logger):
it takes the write lock at `BEGIN`, so a balance update and its movement rows
commit together or not at all (INV-1, INV-4).
"""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

BUSY_TIMEOUT_MS = 5000  # research R5: a concurrent writer blocks, never half-writes


class Base(DeclarativeBase):
    """Declarative base shared by the entities in `app/models/`."""


def _apply_pragmas(dbapi_connection, connection_record) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()


def build_engine(db_path: str | Path) -> Engine:
    """Create the engine for one database file, applying the required pragmas.

    Fails fast with an actionable message (constitution Quality Standards) when
    the path cannot be opened, rather than surfacing "unable to open database
    file" on the first request.
    """
    path = Path(db_path).expanduser()
    if not path.parent.is_dir():
        raise ValueError(
            f"database path {path} is not usable: {path.parent} is not a directory; "
            "create it or point --db at an existing one"
        )
    engine = create_engine(f"sqlite:///{path.resolve()}")
    event.listen(engine, "connect", _apply_pragmas)
    return engine


def session_factory(engine: Engine) -> sessionmaker[Session]:
    """The session factory every service and route uses for this engine."""
    return sessionmaker(bind=engine)


@contextmanager
def begin_immediate(session: Session) -> Iterator[Session]:
    """Run a block inside a `BEGIN IMMEDIATE` transaction.

    The write lock is taken at `BEGIN`, before any row is touched, so a second
    stock mutation waits (up to `BUSY_TIMEOUT_MS`) instead of racing. The block
    commits only if it returns cleanly: a validation failure or a lock timeout
    rolls the whole entry back, so a balance can never be updated while its
    movement row is lost.

    A block nested in a transaction the caller already opened — the production
    logger writing its entry rows and its movements through `apply_movement` in
    one transaction (T035) — reuses that transaction: SQLite refuses a `BEGIN`
    inside a `BEGIN`, and whoever opened it owns the commit, so the inner block
    neither commits nor rolls back on its own.

    Ownership is decided on the *driver's* transaction, not on `session.in_transaction()`:
    a session that has only *read* so far (the request session, after `current_user`
    loaded the user) has autobegun a deferred SQLite transaction that has not taken
    any lock yet. That one is still upgraded to `BEGIN IMMEDIATE` here and committed
    by this block; only a transaction the driver has really started belongs to the caller.
    """
    connection = session.connection()
    # `connection.connection` is the pool wrapper (`_ConnectionFairy`), which does not
    # expose `in_transaction`; the real driver connection does (Python 3.12+), and only
    # it reports a `BEGIN` the caller actually issued. A deferred autobegin from a read
    # leaves this False, so it is still upgraded to `BEGIN IMMEDIATE` here.
    if connection.connection.dbapi_connection.in_transaction:
        yield session
        return
    connection.execute(text("BEGIN IMMEDIATE"))
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
