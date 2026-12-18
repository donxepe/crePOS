"""Startup configuration for the backup cycle (FR-008, data-model §BackupConfiguration).

Cadence is restricted to `daily` | `hourly` (default `daily`); retention is
fixed at {daily: 7, weekly: 4, monthly: 12}; `backup_dir` must exist and be
writable at startup, otherwise startup fails fast with an actionable message
naming what failed, where, and how to fix it. `offsite_destination` is nullable.

An unset (or empty) `CREPOS_BACKUP_DIR` leaves backups disabled — `from_env`
returns `None` without validating the other variables, so a half-configured
environment never starts a cycle. A configured destination requires `rsync` on
`PATH`; remote reachability is runtime status, not a startup check (design
§Configuration and precedence; spec "Backup configuration fails fast at
startup").
"""

import os
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

CADENCES: tuple[str, ...] = ("daily", "hourly")
DEFAULT_CADENCE = "daily"


@dataclass(frozen=True)
class BackupConfig:
    """The validated backup configuration of one kitchen.

    Instances exist only when backups are configured: `CREPOS_BACKUP_DIR`
    unset means the kitchen has no automatic copies and `from_env` yields
    `None` instead of an instance.
    """

    backup_dir: Path
    cadence: str = DEFAULT_CADENCE
    offsite_destination: str | None = None

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "BackupConfig | None":
        """Parse and validate the backup environment, failing fast with what,
        where and how to fix it. `None` means backups are disabled."""
        backup_dir_value = env.get("CREPOS_BACKUP_DIR", "").strip()
        if not backup_dir_value:
            # Disabled even when cadence/offsite are present: a cycle must not
            # start from a half-configured environment.
            return None

        backup_dir = _validated_dir(backup_dir_value)
        cadence = _validated_cadence(env.get("CREPOS_BACKUP_CADENCE", ""))
        offsite_destination = env.get("CREPOS_OFFSITE", "").strip()
        if offsite_destination and shutil.which("rsync") is None:
            raise ValueError(
                f"CREPOS_OFFSITE={offsite_destination!r} is configured but `rsync` is not on PATH: "
                "the offsite mirror cannot run without it — install rsync on the app container's "
                "host path, or leave CREPOS_OFFSITE unset and keep backups local only"
            )
        return cls(
            backup_dir=backup_dir,
            cadence=cadence,
            offsite_destination=offsite_destination or None,
        )


def _validated_dir(value: str) -> Path:
    """The backup directory must exist and be writable, or startup stops."""
    path = Path(value.strip())
    if not path.is_dir():
        raise ValueError(
            f"CREPOS_BACKUP_DIR={value!r} is not an existing directory: automatic database backups "
            "write their snapshots there — create the directory (e.g. mkdir -p /backups/crepos) or "
            "leave CREPOS_BACKUP_DIR unset and backups stay off"
        )
    if not os.access(path, os.W_OK):
        raise ValueError(
            f"CREPOS_BACKUP_DIR={value!r} is not writable: automatic backups must be able to write "
            "their snapshots there — fix the directory's permissions, or leave CREPOS_BACKUP_DIR "
            "unset and backups stay off"
        )
    return path


def _validated_cadence(value: str) -> str:
    """The cadence is `daily` (default) or `hourly`; anything else is refused
    naming both accepted values."""
    cadence = value.strip() or DEFAULT_CADENCE
    if cadence not in CADENCES:
        raise ValueError(
            f"CREPOS_BACKUP_CADENCE={value!r} is not a backup cadence: it must be one of "
            f"{', '.join(CADENCES)} — fix the value or leave it unset for the default ({DEFAULT_CADENCE})"
        )
    return cadence