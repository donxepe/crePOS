"""Unit tests for the pure backup retention rule (database-backup task 3.3).

Pins `app.backup.retention` (design §"Cycle order and offsite honesty"; spec
"Retention keeps the documented set and protects the newest good copy"; frozen
data-model §Retention rule and INV-B3). The API these tests fix, which task
3.4 must implement:

- `select_kept(copies, now, offsite=None)` returns the kept verified copies:
  the frozen rule `newest 7 daily ∪ newest 4 weekly (one per ISO calendar
  week) ∪ newest 12 monthly (one per calendar month)`, plus the newest
  verified local copy and the newest verified offsite copy (the newest
  manifest copy whose `sha256` is in `offsite.mirrored_sha256`), which are
  never selected for deletion.
- `prune(copies, now, offsite=None)` returns the verified copies selected for
  deletion: manifest entries not in the kept set, chosen by age and count
  only — never by size. Only manifest entries can ever be selected, so
  unrelated files in the backup directory (stray copies, `.partial` files,
  `state.json`, `runs.jsonl`) are never deleted; the cycle unlinks exactly
  the returned entries.

These tests are RED against the current code: `app.backup.retention` is a
docstring-only stub, so neither name exists yet (task 3.4 implements them).
"""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from app.backup.retention import prune, select_kept
from app.backup.state import OffsiteRecord, VerifiedCopy

# One verified copy per day, 2026-10-18 (Sunday) through 2026-11-16 (Monday):
# 30 consecutive daily copies. `now` is a few hours after the newest copy.
THIRTY_DAYS = [date(2026, 10, 18) + timedelta(days=number) for number in range(30)]
NOW = datetime(2026, 11, 16, 12, 0, 0, tzinfo=UTC)
_PATH = "/backups/crepos/kitchen-{day}.db"

_ALL_30_PATHS = {_PATH.format(day=day.isoformat()) for day in THIRTY_DAYS}
# Newest 7 daily copies (Nov 10–16) ∪ newest 4 weekly picks (Nov 16, Nov 15,
# Nov 8, Nov 1 — one per ISO week) ∪ newest monthly picks (Oct 31, Nov 16 —
# one per calendar month). The weekly and monthly picks that fall inside the
# daily window overlap with it, so the union is 10 copies, not 23; the spec
# scenario requires the kept set to *contain* the picks and delete the rest.
_KEPT_30 = {
    _PATH.format(day=f"2026-11-{day:02d}") for day in range(10, 17)
} | {
    _PATH.format(day="2026-11-01"),  # newest copy of ISO week 44
    _PATH.format(day="2026-11-08"),  # newest copy of ISO week 45
    _PATH.format(day="2026-10-31"),  # newest copy of October
}
# "the rest are deleted": Oct 18–30, Nov 2–7, and Nov 9 — Nov 9 is only 7
# days before `now` yet is deleted purely because it is the 8th-newest copy
# and no week/month bucket picks it.
_DELETED_30 = _ALL_30_PATHS - _KEPT_30


def _copy(day: date, size: int = 1024) -> VerifiedCopy:
    """One manifest entry for `day`, with a per-day-unique SHA-256."""
    return VerifiedCopy(
        path=_PATH.format(day=day.isoformat()),
        created_at=f"{day.isoformat()}T03:00:12Z",
        size_bytes=size,
        sha256=f"{day.toordinal():064x}",
        source_row_counts={"ingredient": 3, "order": 12, "sale": 5},
    )


def _manifest(days: list[date], sizes: dict[date, int] | None = None) -> list[VerifiedCopy]:
    sizes = sizes or {}
    return [_copy(day, sizes.get(day, 1024)) for day in days]


# --- the documented retention set ------------------------------------------------


def test_thirty_verified_copies_reduce_to_the_newest_daily_weekly_monthly_copies():
    """Spec scenario "Thirty verified copies prune to the retention set": the
    kept set contains the newest 7 daily, 4 weekly, and 12 monthly picks and
    the rest are deleted — here exactly the 10 union picks over 30
    consecutive daily copies, partitioning the manifest."""
    copies = _manifest(THIRTY_DAYS)

    kept = {copy.path for copy in select_kept(copies, NOW)}
    deleted = {copy.path for copy in prune(copies, NOW)}

    assert kept == _KEPT_30
    assert deleted == _DELETED_30
    assert kept | deleted == _ALL_30_PATHS
    assert kept & deleted == set()


# --- age and count only, never size -------------------------------------------------


def test_deletion_is_by_age_and_count_never_by_size():
    """Frozen data-model: pruning is by age/count only, never by size — a
    huge old copy is deleted and a tiny recent copy is kept, and the kept set
    is unchanged by the size inversion."""
    sizes = {date(2026, 10, 18): 10 * 1024 * 1024, date(2026, 11, 10): 512}
    copies = _manifest(THIRTY_DAYS, sizes)

    kept = {copy.path for copy in select_kept(copies, NOW)}
    deleted = {copy.path for copy in prune(copies, NOW)}

    assert kept == _KEPT_30  # selection is identical regardless of size
    assert _PATH.format(day="2026-10-18") in deleted  # huge, but old: deleted
    assert _PATH.format(day="2026-11-10") in kept  # tiny, but recent: kept
    assert _PATH.format(day="2026-11-09") in deleted  # recent, deleted by count alone


# --- the two never-selected copies (INV-B3) -------------------------------------------


def test_the_newest_verified_local_copy_is_never_selected_for_deletion():
    """INV-B3 / spec "The newest good copies always survive": the newest
    verified local copy never appears in the deletion selection — here the
    newest of 30 copies, and a single-copy manifest where it is everything."""
    deleted = {copy.path for copy in prune(_manifest(THIRTY_DAYS), NOW)}
    assert _PATH.format(day="2026-11-16") not in deleted

    only = _manifest([date(2026, 11, 16)])
    assert prune(only, NOW) == []
    assert {copy.path for copy in select_kept(only, NOW)} == {_PATH.format(day="2026-11-16")}


def test_the_newest_verified_offsite_copy_is_never_selected_for_deletion():
    """INV-B3: the newest verified offsite copy survives pruning even when
    the age rule would delete it. An older mirrored copy is not protected —
    only the newest offsite copy is."""
    offsite = OffsiteRecord(
        status="current",
        last_sync_at="2026-11-05T03:00:31Z",
        destination="other-box@other.tailnet:/var/backups/crepos/",
        mirrored_sha256=[_copy(date(2026, 11, 3)).sha256, _copy(date(2026, 11, 5)).sha256],
    )

    deleted = {copy.path for copy in prune(_manifest(THIRTY_DAYS), NOW, offsite)}

    assert _PATH.format(day="2026-11-05") not in deleted  # newest mirrored: protected
    assert _PATH.format(day="2026-11-03") in deleted  # older mirrored: pruned as usual


# --- unrelated files --------------------------------------------------------------------


def test_unrelated_files_are_never_selected_for_deletion(tmp_path: Path):
    """Design: pruning only deletes verified copies in the manifest. A
    backup directory also holds files the manifest does not know about; the
    deletion selection only ever names manifest entries, so the cycle —
    which unlinks exactly the returned entries — never touches them."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    unrelated = [
        backup_dir / "kitchen-2024-01-01.db",  # stray copy, not in the manifest
        backup_dir / "kitchen-2026-11-16T030012Z.partial",  # interrupted snapshot
        backup_dir / "state.json",
        backup_dir / "runs.jsonl",
        backup_dir / "notes.txt",
    ]
    for path in unrelated:
        path.write_bytes(b"unrelated")

    copies = _manifest(THIRTY_DAYS)
    deleted = {copy.path for copy in prune(copies, NOW)}

    assert deleted == _DELETED_30
    assert not deleted & {str(path) for path in unrelated}
    assert deleted <= {copy.path for copy in copies}  # manifest entries only