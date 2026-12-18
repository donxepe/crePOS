"""Atomic state codec: `state.json` + append-only `runs.jsonl` (research R6;
contracts/backup-state.md §2–§3, with this change's manifest correction).

`state.json` carries `schema_version: 1`, `cadence`, `next_due`,
`last_good_backup`, `last_run`, `offsite`, `retention_counts`, and the
verified-copy manifest `verified_copies` — each entry keeps path, created
time, size, SHA-256, and `source_row_counts` for every application table so
pruning and `backup-verify` never guess from filenames. Writes are atomic
replacements (temp file + `fsync` + `os.replace()`), so an interrupted write
leaves the previous complete record intact; `runs.jsonl` is append-only, one
`ScheduledRun` per line. Unknown `schema_version` is never overwritten or
guessed at, and a corrupt file is refused, never repaired (design §"State is
a versioned file beside the copies"; constitution §I).

`check_last_good` is the usability gate for `last_good_backup`: a recorded
copy counts only while the file exists with the recorded size and SHA-256,
so a missing, truncated, or altered copy can never masquerade as a recovery
point.
"""

import dataclasses
import hashlib
import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

STATE_FILENAME = "state.json"
RUNS_FILENAME = "runs.jsonl"
SCHEMA_VERSION = 1
_CHUNK_BYTES = 64 * 1024


class StateError(Exception):
    """The state files cannot be read as recorded, or refuse our write.

    Callers surface this — API `unreadable-state`, scheduler refusal,
    actionable CLI error — and never guess past it."""


class UnknownSchemaError(StateError):
    """`state.json` carries a `schema_version` this build does not know.

    Never overwritten: the file may be the only history an upgrade left."""


@dataclass(frozen=True)
class GoodBackup:
    """The recorded last good backup: only usable while the file matches."""

    path: str
    created_at: str
    sha256: str
    size_bytes: int


@dataclass(frozen=True)
class RunRecord:
    """One `ScheduledRun` line of `runs.jsonl` (contract §3)."""

    run_id: str
    planned_at: str
    outcome: str
    reason: str | None
    duration_ms: int
    offsite_status: str | None
    copy_path: str | None


@dataclass(frozen=True)
class OffsiteRecord:
    """The last offsite sync result mirrored into `state.json`."""

    status: str
    last_sync_at: str
    destination: str
    mirrored_sha256: list[str]


@dataclass(frozen=True)
class VerifiedCopy:
    """One manifest entry of the verified-copy list.

    `source_row_counts` covers every application table so the restore check
    can compare a restored copy against its recorded reference (contract §5).
    """

    path: str
    created_at: str
    size_bytes: int
    sha256: str
    source_row_counts: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class BackupState:
    """The whole v1 record written to `state.json` by `write_state`."""

    schema_version: int
    cadence: str
    next_due: str
    last_good_backup: GoodBackup | None
    last_run: RunRecord | None
    offsite: OffsiteRecord | None
    retention_counts: dict[str, int]
    verified_copies: list[VerifiedCopy]


@dataclass(frozen=True)
class GoodCheck:
    """The result of `check_last_good`: usable only when reason is None."""

    usable: bool
    reason: str | None


def write_state(backup_dir: Path, state: BackupState) -> None:
    """Atomically replace `state.json` with `state`.

    A successful write fully supersedes the prior record; an interrupted
    write (the `os.replace` step failing) surfaces as an error and leaves the
    previous complete `state.json` readable. An existing file with an unknown
    `schema_version` is never overwritten: the write is refused and the file
    stays byte-identical."""
    path = _state_path(backup_dir)
    _refuse_unknown_schema(path)
    payload = json.dumps(dataclasses.asdict(state), indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(dir=backup_dir, prefix=".state-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        # Never leave an orphaned temp file behind, and never swallow the
        # original failure (constitution §I).
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def load_state(backup_dir: Path) -> BackupState | None:
    """Read `state.json`; `None` means no state exists yet (not an error).

    Unreadable content raises `StateError`; an unknown `schema_version`
    raises `UnknownSchemaError`. Neither is ever guessed at."""
    path = _state_path(backup_dir)
    if not path.exists():
        return None
    raw = _read_json(path)
    if not isinstance(raw, dict):
        raise StateError(f"{path} is not a JSON object: refusing to guess at its shape")
    version = raw.get("schema_version")
    if version != SCHEMA_VERSION:
        raise UnknownSchemaError(
            f"{path} carries schema_version {version!r}, but this build writes and reads only "
            f"schema_version {SCHEMA_VERSION}: refusing to guess at or overwrite a record this "
            "build does not understand"
        )
    try:
        return BackupState(
            schema_version=version,
            cadence=raw["cadence"],
            next_due=raw["next_due"],
            last_good_backup=GoodBackup(**raw["last_good_backup"]) if raw.get("last_good_backup") else None,
            last_run=RunRecord(**raw["last_run"]) if raw.get("last_run") else None,
            offsite=OffsiteRecord(**raw["offsite"]) if raw.get("offsite") else None,
            retention_counts=dict(raw["retention_counts"]),
            verified_copies=[VerifiedCopy(**entry) for entry in raw["verified_copies"]],
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise StateError(f"{path} does not match the v1 state schema: {exc}") from exc


def append_run(backup_dir: Path, run: RunRecord) -> None:
    """Append exactly one `ScheduledRun` line; existing lines are never rewritten."""
    path = _runs_path(backup_dir)
    line = json.dumps(dataclasses.asdict(run)) + "\n"
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())


def load_runs(backup_dir: Path) -> list[RunRecord]:
    """All recorded runs, oldest-first; a missing `runs.jsonl` is empty."""
    path = _runs_path(backup_dir)
    if not path.exists():
        return []
    runs: list[RunRecord] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            runs.append(RunRecord(**json.loads(line)))
        except (json.JSONDecodeError, TypeError) as exc:
            raise StateError(f"{path} line {number} is not a valid run record: {exc}") from exc
    return runs


def check_last_good(backup_dir: Path, state: BackupState) -> GoodCheck:
    """Whether `state.last_good_backup` is usable right now.

    Usable only when the recorded file exists with the recorded size and
    SHA-256. Reasons, in check order: `absent` (no record), `missing` (no
    file), `size-mismatch`, `hash-mismatch`. A relative recorded path resolves
    against `backup_dir`, the only place copies are written."""
    good = state.last_good_backup
    if good is None:
        return GoodCheck(usable=False, reason="absent")
    path = Path(good.path)
    if not path.is_absolute():
        path = backup_dir / path
    if not path.is_file():
        return GoodCheck(usable=False, reason="missing")
    if path.stat().st_size != good.size_bytes:
        return GoodCheck(usable=False, reason="size-mismatch")
    if _sha256_file(path) != good.sha256:
        return GoodCheck(usable=False, reason="hash-mismatch")
    return GoodCheck(usable=True, reason=None)


def _state_path(backup_dir: Path) -> Path:
    return backup_dir / STATE_FILENAME


def _runs_path(backup_dir: Path) -> Path:
    return backup_dir / RUNS_FILENAME


def _refuse_unknown_schema(path: Path) -> None:
    """Guard `write_state` against clobbering a record from another build."""
    if not path.exists():
        return
    raw = _read_json(path)
    version = raw.get("schema_version") if isinstance(raw, dict) else None
    if version != SCHEMA_VERSION:
        raise UnknownSchemaError(
            f"{path} carries schema_version {version!r}, not {SCHEMA_VERSION}: refusing to "
            "overwrite a state file this build does not understand"
        )


def _read_json(path: Path) -> Any:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise StateError(f"cannot read {path}: {exc}") from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise StateError(f"{path} is not valid JSON: refusing to guess at a corrupt record") from exc


def _sha256_file(path: Path) -> str:
    """Streamed SHA-256 in 64 KiB chunks (contract §4: never whole-file)."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()