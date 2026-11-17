"""In-platform backup cycle (feature 002-db-backup).

One module per responsibility, per plan.md §Project Structure:

- config.py        startup configuration; fail fast on an unusable backup_dir
- connection.py    the only place SQLite connections are opened, pragmas set
- snapshot.py      online consistent copy via sqlite3.Connection.backup
- verify.py        integrity_check + load-bearing row counts + streaming SHA-256
- retention.py     pure selection/pruning of verified copies (7/4/12)
- offsite.py       rsync mirror to one fixed destination, status classification
- state.py         atomic state.json + append-only runs.jsonl codec
- cycle.py         subprocess entry point: snapshot -> verify -> prune -> sync
- scheduler.py     in-process thread that decides when a cycle is due
- restore_check.py verification of a restored copy, including INV-1 reconciliation

State lives outside kitchen.db (research R6), so FR-007 holds: backup history
stays readable when the kitchen database is gone.
"""
