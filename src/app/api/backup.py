"""Backup HTTP surface: `GET /api/backup/status`, `GET /api/backup/runs`, `PUT /api/backup/config`.

Implements contracts/backup-api.md. Reads only `state.json` / `runs.jsonl` — no
endpoint ever opens `kitchen.db` (INV-B5). `state` is derived from outcome plus
age versus cadence, never stored; a missing or unknown-schema state file yields
HTTP 503 with `state: "unreadable-state"`, never a guessed "healthy".
"""
