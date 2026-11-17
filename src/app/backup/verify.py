"""Verification chain for a snapshot (research R5; FR-002, contracts/backup-state.md §4).

A copy is verified only when `PRAGMA integrity_check` is `ok`, row counts on
`ingredients`, `recipe_version`, `stock_movement` and `production_entry` equal
the counts captured at snapshot time, and SHA-256 has been computed streaming in
64 KiB chunks. Returns `(verified, reason)` with reasons drawn from data-model
§ScheduledRun.
"""
