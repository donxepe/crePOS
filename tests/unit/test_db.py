"""Tests for the SQLite setup (T008 -> src/app/db.py; research R2, R5).

Asserts externally observable behaviour only: the pragmas every connection
applies, what a `begin_immediate` block does to stored rows on success and on
failure, that a second writer is blocked while the first transaction is
open, and that schema init indexes the columns the history pages and the period
report read (T047, research R8). The writer test is the guarantee research R5
relies on: a stock mutation is never half-applied, so a balance and its movement
rows always move together (INV-1, INV-4).
"""

import threading
import time

import pytest
from sqlalchemy import text

from app.db import begin_immediate, build_engine, session_factory
from app.models import create_schema

HELD_SECONDS = 0.3

# The three query shapes the API and the period report actually issue (T047,
# research R8): the ingredient history cursor, the price in force at an instant,
# and a production window. Each must be resolved by the index schema init
# creates, not by walking the table.
INDEXED_QUERY_SHAPES: tuple[tuple[str, str, str], ...] = (
    (
        "an ingredient's newest-first movement history",
        ("SELECT id FROM stock_movement WHERE ingredient_id = 1 AND id < 100 "
         "ORDER BY id DESC LIMIT 20"),
        "ix_stock_movement_ingredient_id_id",
    ),
    (
        "the price in force at an instant",
        ("SELECT unit_cost_cents FROM ingredient_price "
         "WHERE ingredient_id = 1 AND effective_from <= datetime('now') "
         "ORDER BY effective_from DESC, id DESC LIMIT 1"),
        "ix_ingredient_price_ingredient_id_effective_from",
    ),
    (
        "the production entries in a period",
        ("SELECT id FROM production_entry "
         "WHERE created_at >= datetime('now', '-30 days')"),
        "ix_production_entry_created_at",
    ),
)


def _pragma(session, name: str):
    return session.execute(text(f"PRAGMA {name}")).scalar()


@pytest.fixture()
def engine(tmp_path):
    return build_engine(tmp_path / "kitchen.db")


def _make_table(factory) -> None:
    with factory() as session:
        session.execute(text("CREATE TABLE IF NOT EXISTS widget (x INTEGER)"))
        session.commit()


def test_wal_mode_and_busy_timeout_are_set_on_every_connection(engine):
    with session_factory(engine)() as session:
        assert str(_pragma(session, "journal_mode")) == "wal", (
            "stock writes must not block readers (research R2)"
        )
        assert _pragma(session, "busy_timeout") == 5000, (
            "a contended writer must wait 5 s before failing, not error immediately (R5)"
        )
        assert _pragma(session, "foreign_keys") == 1, "SQLite does not enforce foreign keys by default"


def test_a_begin_immediate_block_commits_on_success(engine):
    factory = session_factory(engine)
    _make_table(factory)

    with begin_immediate(factory()) as session:
        session.execute(text("INSERT INTO widget (x) VALUES (1)"))
        session.execute(text("INSERT INTO widget (x) VALUES (2)"))

    with factory() as session:
        assert session.execute(text("SELECT COUNT(*) FROM widget")).scalar() == 2


def test_a_failed_block_rolls_back_the_whole_transaction(engine):
    factory = session_factory(engine)
    _make_table(factory)

    with pytest.raises(RuntimeError), begin_immediate(factory()) as session:
        session.execute(text("INSERT INTO widget (x) VALUES (1)"))
        session.execute(text("INSERT INTO widget (x) VALUES (2)"))
        raise RuntimeError("mutation rejected by the service layer")

    with factory() as session:
        assert session.execute(text("SELECT COUNT(*) FROM widget")).scalar() == 0, (
            "INV-1: a mutation that fails must leave neither a movement nor a balance change"
        )


def test_a_nested_begin_immediate_reuses_the_callers_transaction(engine):
    """The production logger writes its entry rows and its movements through
    `apply_movement` in one transaction (T035); the inner `begin_immediate` must
    join the caller's transaction rather than commit or roll back its own.

    The nesting is detected on the *driver's* transaction, not on
    `session.in_transaction()`: a read-only autobegin must still be upgraded to
    `BEGIN IMMEDIATE`, but a `BEGIN` the caller really issued must be reused.
    If the inner block committed independently, an outer failure after a
    successful inner write would leave a half-applied mutation (breaks INV-1).
    """
    factory = session_factory(engine)
    _make_table(factory)

    # An inner failure must roll back the outer's pending work too: they are one transaction.
    with pytest.raises(RuntimeError), begin_immediate(factory()) as session:
        session.execute(text("INSERT INTO widget (x) VALUES (1)"))
        with begin_immediate(session):
            session.execute(text("INSERT INTO widget (x) VALUES (2)"))
            raise RuntimeError("inner mutation rejected")

    with factory() as session:
        assert session.execute(text("SELECT COUNT(*) FROM widget")).scalar() == 0, (
            "the inner block must not commit the outer's rows on its own"
        )

    # And a successful nested pair commits together, once.
    with begin_immediate(factory()) as session:
        session.execute(text("INSERT INTO widget (x) VALUES (3)"))
        with begin_immediate(session):
            session.execute(text("INSERT INTO widget (x) VALUES (4)"))

    with factory() as session:
        assert session.execute(text("SELECT COUNT(*) FROM widget")).scalar() == 2


def test_a_second_writer_waits_for_the_open_transaction_instead_of_interleaving(engine):
    """`BEGIN IMMEDIATE` takes the write lock at BEGIN, before any row is written.

    With a deferred `BEGIN` the second writer's transaction would open instantly
    and only collide at its first write, which is exactly the half-applied
    mutation R5 forbids. Holding a transaction with no writes and timing a second
    one proves the lock is taken up front.
    """
    factory = session_factory(engine)
    _make_table(factory)

    def hold_open() -> None:
        with begin_immediate(factory()):
            time.sleep(HELD_SECONDS)

    holder = threading.Thread(target=hold_open)
    holder.start()
    time.sleep(0.05)  # let the holder take the lock

    start = time.perf_counter()
    with begin_immediate(factory()) as session:
        session.execute(text("INSERT INTO widget (x) VALUES (1)"))
        waited = time.perf_counter() - start
    holder.join()

    assert waited >= HELD_SECONDS - 0.15, (
        f"second writer started after {waited:.3f}s; the lock must be held for the "
        f"~{HELD_SECONDS}s the first transaction was open"
    )


def test_an_unusable_database_path_fails_fast_with_an_actionable_message(tmp_path):
    with pytest.raises(ValueError, match="kitchen.db"):
        build_engine(tmp_path / "does-not-exist" / "kitchen.db")


def test_schema_init_indexes_the_reads_the_reports_and_history_depend_on(tmp_path):
    """Every read the ledger and the period report issue must seek, not scan (R8, FR-012).

    SQLite indexes nothing on a bare foreign key, so without these three indexes a
    year of movements and price rows is walked row by row on every history page and
    every report. `EXPLAIN QUERY PLAN` is the observable check.

    `create_schema` runs twice on purpose: the second pass sees tables that already
    exist and must still add the indexes to a database created before them, which is
    the upgrade path for a kitchen already running on `kitchen.db`.
    """
    engine = build_engine(tmp_path / "kitchen.db")
    create_schema(engine)
    create_schema(engine)

    with session_factory(engine)() as session:
        for label, sql, index_name in INDEXED_QUERY_SHAPES:
            plan = "\n".join(
                row[-1] for row in session.execute(text(f"EXPLAIN QUERY PLAN {sql}"))
            )
            assert index_name in plan, f"{label} walks the table instead of seeking: {plan}"
