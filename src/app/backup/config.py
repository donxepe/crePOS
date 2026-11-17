"""Startup configuration for the backup cycle (FR-008, data-model §BackupConfiguration).

Cadence is restricted to `daily` | `hourly` (default `daily`); retention is
fixed at {daily: 7, weekly: 4, monthly: 12}; `backup_dir` must exist and be
writable at startup, otherwise startup fails fast with an actionable message
naming what failed, where, and how to fix it. `offsite_destination` is nullable.
"""
