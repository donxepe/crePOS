"""Atomic state codec: `state.json` + append-only `runs.jsonl` (research R6; contracts/backup-state.md §2–§3).

`state.json` carries `schema_version: 1`, `next_due`, `last_good_backup`,
`last_run`, `offsite`, `retention_counts`, written via temp file + `fsync` +
`os.replace()` so a crash never leaves a truncated file. Each line of
`runs.jsonl` is exactly one `ScheduledRun`.
"""
