# Proposal

## Why

The test suite carries 22,104 lines of test code against 9,599 lines of source
(2.3:1), and there is no `conftest.py` anywhere: 52 of 55 test files define their
own fixtures, and the same setup triad is copy-pasted across ~30 of them —
`db_path` (`tmp_path / "kitchen.db"`), `client` (the four `CREPOS_*` env vars plus
`TestClient(create_app())`), and `session` (`seed_demo` + login + assert). The only
differences are noise: ~20 unique `CREPOS_SECRET_KEY` strings
(`"stock-overview-only-secret"`, `"orders-contract-only-secret"`, …) that no test
asserts on, and per-file docstrings. Every new feature change must re-derive this
boilerplate, and a setup slip in a new file silently breaks per-test isolation
(constitution Principle III).

## What Changes

- Add shared pytest fixtures: a root `tests/conftest.py` registering the HTTP
-   tier fixtures (isolated `db_path`, app `client` over a throwaway database,
-   seeded logged-in `session`, `manager`/`clerk` role logins) for both the
-   integration and contract tiers, a `tests/unit/conftest.py` override for the
-   unit-tier SQLAlchemy `session`/`engine`/user fixtures, and a
-   `tests/helpers.py` holding the shared constants and the `login`/`add_manager`
-   helpers (copy-pasted in 5+ and 10 files respectively).
- Replace the per-file copies with the shared fixtures and delete the now-dead
  per-file fixture definitions in the same change (constitution Principle I: no
  shims, no dead code).
- Keep file-local what is genuinely file-specific: markup regexes, row parsers,
-  `_dish`-style builders, and one-off fixtures that appear in exactly one file
-  (`busy_db`, `milk_dish`, `zero_movement_session`). Database filenames are
-  inert noise — every test gets its own `tmp_path` database — so every
-  `db_path` fixture, named or not, normalizes to the shared one.
- No change to any test assertion, test name, or collected-test count (baseline:
  913 collected, 913 passed), and no change to `src/`, the API, or dependencies —
  a pure test-infrastructure refactor. Constitution Principle IV requires the
  existing suite to pass unchanged.
- Opt out of spec deltas with `skip_specs: true` in `.openspec.yaml`: nothing the
  living specs (`order-lifecycle`, `order-modifiers`) promise changes, and the
  suite's own behavior is pinned by the suite itself.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

None — no requirement changes. The refactor moves fixture definitions between
files; every test keeps its inputs, assertions, and isolation guarantees. The
`skip_specs: true` marker records the opt-out, as in the archived
`tap-first-dish-grid` and `intake-topping-picker` changes.

## Impact

- **Tests only**: ~33 integration/contract files and ~12 unit files lose their
-   fixture blocks; three new files: `tests/helpers.py`, root `tests/conftest.py`,
-   `tests/unit/conftest.py`. Test LOC drops; collected-test count and runtime
-   (~93 s) stay the same.
- **No source changes**: `src/`, the CLI, the API, and `requirements.txt` are
  untouched.
- **Assumptions recorded**: the per-file secret strings are not load-bearing (no
-   test asserts on them; the consolidated fixture uses one test secret);
-   `DEMO_LOGIN = "chef"` is uniform across all 33 defining files; the
-   file-local `add_manager` helper (10 copies, two shape variants, same user
-   row written) consolidates into one helper; the env-parsing unit tests that
-   deliberately set `"Euros"`/`"eur"` or `delenv` are test content, not
-   boilerplate, and stay untouched.
- **Docs**: no `docs/changelog.md` entry — the change has no user-visible effect
  (constitution Principle V applies to user-visible behavior).