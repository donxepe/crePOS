"""Retention selection and pruning, as pure functions (research R8; FR-003).

`select_kept(copies, now, offsite=None)` implements the frozen rule
`newest 7 daily ∪ newest 4 weekly (one per ISO calendar week) ∪ newest 12
monthly (one per calendar month)`: one pick per day/week/month inside the
window ending at `now`, newest pick per bucket, by age/count only — never by
size. It adds the two INV-B3 protected copies: the newest verified local copy
and the newest verified offsite copy (the newest manifest entry whose
`sha256` is in `offsite.mirrored_sha256`), which are never selected for
deletion. `prune` returns the manifest entries outside that kept set, so only
manifest entries can ever be named — unrelated files in the backup directory
(stray copies, `.partial` files, `state.json`, `runs.jsonl`) are never
selected; the cycle unlinks exactly the returned entries. Because the rule is
pure, it is unit-testable without a filesystem.
"""

from datetime import UTC, date, datetime, timedelta

from app.backup.state import OffsiteRecord, VerifiedCopy

_DAILY_BUCKETS = 7
_WEEKLY_BUCKETS = 4
_MONTHLY_BUCKETS = 12


def select_kept(
    copies: list[VerifiedCopy],
    now: datetime,
    offsite: OffsiteRecord | None = None,
) -> list[VerifiedCopy]:
    """The verified copies the retention rule keeps, newest first.

    Pure: no filesystem, no state writes. See the module docstring for the
    frozen rule and the two never-selected copies (INV-B3).
    """
    ordered = sorted(copies, key=lambda copy: (_when(copy), copy.path), reverse=True)
    kept_paths: set[str] = set()
    kept_paths |= _bucket_picks(ordered, _day_of, _day_window(now.date()))
    kept_paths |= _bucket_picks(ordered, _week_start_of, _week_window(now.date()))
    kept_paths |= _bucket_picks(ordered, _month_of, _month_window(now.date()))

    newest_local = ordered[0] if ordered else None
    newest_offsite = _newest_offsite(ordered, offsite)
    for protected in (newest_local, newest_offsite):
        if protected is not None:
            kept_paths.add(protected.path)

    # INV-B3 (frozen data-model): the never-delete clauses are asserted here,
    # inside the pure rule, so they are testable without a filesystem.
    assert newest_local is None or newest_local.path in kept_paths
    assert newest_offsite is None or newest_offsite.path in kept_paths

    return [copy for copy in ordered if copy.path in kept_paths]


def prune(
    copies: list[VerifiedCopy],
    now: datetime,
    offsite: OffsiteRecord | None = None,
) -> list[VerifiedCopy]:
    """The verified copies selected for deletion: manifest entries not kept.

    Selection is by age/count only, never by size, and only manifest entries
    are ever named, so the cycle can unlink exactly these and nothing else.
    """
    kept_paths = {copy.path for copy in select_kept(copies, now, offsite)}
    return [copy for copy in copies if copy.path not in kept_paths]


def _when(copy: VerifiedCopy) -> datetime:
    """One copy's `created_at` as a datetime (manifest times are UTC)."""
    created = datetime.fromisoformat(copy.created_at)  # py313 parses the trailing "Z"
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    return created


def _day_window(today: date) -> set[date]:
    """The newest `_DAILY_BUCKETS` calendar days ending at `today`."""
    return {today - timedelta(days=offset) for offset in range(_DAILY_BUCKETS)}


def _week_window(today: date) -> set[date]:
    """The Mondays of the newest `_WEEKLY_BUCKETS` ISO weeks ending at `today`
    (a date's Monday identifies its ISO week, so Mondays are safe bucket keys).
    """
    this_monday = today - timedelta(days=today.weekday())
    return {this_monday - timedelta(weeks=offset) for offset in range(_WEEKLY_BUCKETS)}


def _month_window(today: date) -> set[tuple[int, int]]:
    """The newest `_MONTHLY_BUCKETS` (year, month) pairs ending at `today`."""
    months: set[tuple[int, int]] = set()
    year, month = today.year, today.month
    for _ in range(_MONTHLY_BUCKETS):
        months.add((year, month))
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    return months


def _day_of(copy: VerifiedCopy) -> date:
    return _when(copy).date()


def _week_start_of(copy: VerifiedCopy) -> date:
    day = _when(copy).date()
    return day - timedelta(days=day.weekday())


def _month_of(copy: VerifiedCopy) -> tuple[int, int]:
    return (_when(copy).year, _when(copy).month)


def _bucket_picks(
    ordered: list[VerifiedCopy],
    bucket_of,
    eligible,
) -> set[str]:
    """Paths of the newest copy in each eligible bucket.

    `ordered` is newest first, so the first copy seen for a bucket is that
    bucket's newest copy; copies outside the window are ignored, even when
    the window has empty buckets (a gap stays a gap).
    """
    picks: dict = {}
    for copy in ordered:
        key = bucket_of(copy)
        if key in eligible and key not in picks:
            picks[key] = copy
    return {copy.path for copy in picks.values()}


def _newest_offsite(
    ordered: list[VerifiedCopy],
    offsite: OffsiteRecord | None,
) -> VerifiedCopy | None:
    """The newest manifest copy known to be mirrored offsite, if any."""
    if offsite is None or not offsite.mirrored_sha256:
        return None
    mirrored = set(offsite.mirrored_sha256)
    for copy in ordered:  # newest first: the first mirror match is the newest
        if copy.sha256 in mirrored:
            return copy
    return None