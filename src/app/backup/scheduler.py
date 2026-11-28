"""In-process scheduler thread (plan Option B; FR-001, research R3).

Computes the due time from `next_due` persisted in `state.json` — never from
process start — spawns the cycle subprocess, and records one `missed` run
(`reason: "app-not-running"`) for each cadence boundary crossed while the app was
down. It never holds a lock on `kitchen.db`.
"""
