"""Cycle entry point, run as a short-lived subprocess: `python -m app.backup.cycle` (research R4).

Executes the contract order in contracts/backup-state.md §1 — snapshot → verify
→ prune → sync → append run record → atomically write state — and exits
non-zero with the failed copy deleted on any failure, so a failed cycle is never
reported as good.
"""
