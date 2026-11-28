"""Online consistent snapshot of kitchen.db (research R2, R4; FR-001).

Opens a dedicated source connection and calls `source.backup(destination)` —
stdlib, streams pages, peak RSS bounded and independent of database size, and
never holds a write lock (INV-B6). The destination file is fresh, named
`kitchen-<UTC ISO-8601>-<app_version>.db`.
"""
