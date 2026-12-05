# T001 Baseline — before any 008 edit

- **Date**: 2026-12-03
- **Branch**: `007-stock-movement-log` @ `96684d6`
- **Environment**: `.venv` Python 3.13 (mise-pinned)

## Commands

| Command | Result |
| --- | --- |
| `mise run lint` (`ruff check src tests`) | **All checks passed!** |
| `mise run test` (`python -m pytest -q tests`) | **488 passed, 0 failed** in 49.30 s |

## Pre-existing failures

**None.** The `tests/integration/test_signin_ui.py` reports-redirect assertions
called out in the task description pass on this branch — the suite is fully
green. Every failure from here on is attributable to the 008 change.

Only non-failure noise: a pre-existing `StarletteDeprecationWarning` from
`fastapi/testclient.py` ("Using `httpx` with `starlette.testclient` is
deprecated; install `httpx2` instead"). Not a test failure; not touched.
