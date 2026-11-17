"""Verification of a restored copy before service resumes (FR-006, contracts/backup-state.md §5).

`PRAGMA integrity_check`, row-count comparison against `state.json`'s recorded
`source_row_counts`, and recomputation of INV-1 (balance == Σ movements) from the
movement rows. Exits non-zero with an actionable reason on mismatch, telling the
operator to restore the previous copy rather than serve.
"""
