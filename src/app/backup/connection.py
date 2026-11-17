"""The single helper that opens SQLite connections with the required pragmas (research R9).

Every connection sets `PRAGMA foreign_keys=ON`, `PRAGMA busy_timeout=5000`,
`PRAGMA journal_mode=WAL` (source databases only) and `PRAGMA synchronous=FULL`
on write paths. FK enforcement is off by default in SQLite, so this helper is
the integrity fix, not a convenience wrapper.
"""
