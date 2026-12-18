"""The single helper that opens SQLite connections with the required pragmas
(research R9; design §"Snapshot and verification").

Every connection the backup cycle opens goes through here, so FK enforcement
(off by default in SQLite) and the busy timeout are never left to chance. The
cycle only ever reads the source and the copies: `open_read_connection` is
`mode=ro`, which is the guarantee that the snapshot can never hold a write
lock on `kitchen.db` and that kitchen writes are never blocked by a backup.
The one write path is the fresh `.partial` copy itself:
`open_write_connection` carries `PRAGMA synchronous=FULL` for durability and
deliberately stays off WAL, so a copy is a single file with no `-wal` sibling
(contracts/backup-state.md §1). `journal_mode` is never switched here: the
source database's WAL mode is the application's own setting (`src/app/db.py`).
"""

import sqlite3
from pathlib import Path

BUSY_TIMEOUT_MS = 5000


def open_read_connection(db_path: Path) -> sqlite3.Connection:
    """A dedicated read-only connection to `db_path` for backup reads.

    The caller owns the connection and closes it (`contextlib.closing`); the
    source connection is held only for the duration of the copy.
    """
    conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    return conn


def open_write_connection(db_path: Path) -> sqlite3.Connection:
    """A writable connection for the fresh copy file the cycle creates.

    Used only for the `.partial` destination: `synchronous=FULL` makes the
    copy's commits durable, and the default journal keeps the copy a single
    file. The caller owns the connection and closes it.
    """
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA synchronous=FULL")
    return conn
