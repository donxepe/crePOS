# Design

## Context

See proposal.md — Why. Current state that shapes the approach:

- No `conftest.py` exists anywhere in `tests/`. 52 of 55 test files define their
  own `@pytest.fixture` blocks.
- The HTTP-tier triad (`db_path` → `client` → `session`) is duplicated in ~33
  integration/contract files. `client` bodies are identical except for the
  `CREPOS_SECRET_KEY` string (~20 unique values, none asserted on); every file
  sets the same four env vars (`CREPOS_DB`, `CREPOS_BASE_URL`,
  `CREPOS_CURRENCY="EUR"`, `CREPOS_SECRET_KEY`) — 36 occurrences each, verified.
  Some files set the env vars inside `db_path` instead of `client` (e.g.
  `test_shared_catalog_e2e.py`, `test_order_intake_ui.py`) — same values, same
  result.
- `session` fixtures all seed the quickstart demo (`DEMO_LOGIN = "chef"`,
  `DEMO_PASSWORD = "kitchen-demo-password"`, 33 files each) and log in over
  `ORIGIN = {"Origin": "http://testserver"}`.
- `BASE_URL`, `ORIGIN`, `DEMO_*` constants and a `login(client, name, password)`
  helper are copy-pasted per file; the `login` helper alone is defined in 5+
  files and called from 11 test bodies — it must stay importable by test
  modules, not only usable inside fixtures.
- `add_manager(db_path, login_name, password)` is defined in 10 files in two
  shape variants (inline `build_engine`/`session_factory`, or via a file-local
  `db()` context helper) that write the same MANAGER `User` row.
- Integration files that touch the database directly do so through inline
  `build_engine(db_path)` + `session_factory` blocks inside test helpers (e.g.
  `test_orders_persistence.py`) — reaching state no API exposes. That is test
  content, not fixture boilerplate.
- Unit tier: `session` (SQLAlchemy `Session` over `build_engine` +
  `create_schema`), `engine`, and `clerk`/`manager` `User`-row fixtures repeat
  across ~15 unit files.
- Name collision: unit-tier `session` is a SQLAlchemy `Session`; HTTP-tier
  `session` is a `TestClient`. Same name, different types, different tiers.
- Constitution: Principle III pins isolation (every test gets its own database
  in `tmp_path`); Principle IV requires refactor-only changes to leave the suite
  passing unchanged; Principle I requires obsolete symbols deleted in the same
  change (no shims).

## Goals / Non-Goals

**Goals:**

- One source of truth for the standard test setup, so a new feature change
  inherits isolation and seeding without re-deriving them.
- Keep fixture *names* and test signatures identical — the diff is fixture
  definitions deleted from test files plus new conftest/helpers files; test
  bodies and assertions are untouched (except replacing a local `login` def
  with the shared import where a body calls it).
- Collected-test parity: 913 before, 913 after; 913 passed after.
- Delete every per-file fixture the shared ones replace (no dead code left).

**Non-Goals:**

- No renaming of tests, fixtures used in test signatures, or constants that are
  test content (e.g. a file's `MANAGER_LOGIN = "boss"` stays in that file).
- No new tests, no assertion changes, no `src/` changes, no dependencies.
- No parallelization (`pytest-xdist`), no fixture-behavior changes.
- Inline `session_factory` blocks that reach DB state no API exposes stay
  file-local (they are test content, not setup boilerplate).
- Files where the database functions are the system under test keep their local
  setup: `tests/unit/test_db.py`, `test_modifier_schema.py`,
  `test_order_schema.py`, `test_order_lifecycle_migration.py`, and
  `test_recipe_line_migration.py` test `build_engine`/`create_schema`/migrations
  themselves — their engine scaffolding is test content, not boilerplate.
- One-off fixtures stay file-local: `busy_db`/`sessions` (module-scoped,
  heap-frozen performance test in `test_performance.py`) and
  `zero_movement_session` (an `init_database` variant with its own seeding
  content), `milk_dish`.

## Decisions

### D1: One root `tests/conftest.py` for the HTTP fixtures, a `tests/unit/conftest.py` override, and `tests/helpers.py` for the shared pieces

- `tests/helpers.py` holds the non-fixture shared pieces: `BASE_URL`, `ORIGIN`,
  `DEMO_LOGIN`/`DEMO_PASSWORD`, one test secret constant, the `login()` helper,
  `add_manager(db_path, login_name, password)` (one standard body writing the
  MANAGER `User` row), and the `make_client(db_path, monkeypatch, **env_overrides)`
  / `seed_and_login(...)` factories. Test modules import it (`from helpers import
  login`) where bodies call `login`; pytest puts `tests/` on `sys.path` when it
  imports the root conftest, so the import resolves from every tier.
- `tests/conftest.py` (root) imports the helpers and registers the HTTP
  fixtures: `db_path`, `client`, `session` (seeded demo chef, logged in),
  `seeded_client` (seeded, not logged in), and the `manager`/`clerk`
  TestClient fixtures. It is visible to both `tests/integration/` and
  `tests/contract/`, whose triad definitions are identical.
- `tests/unit/conftest.py` registers the unit fixtures: `session` (SQLAlchemy
  `Session` over a fresh schema — overriding the root's by directory scoping),
  `engine`, and `clerk`/`manager` `User`-row fixtures.

*Why:* the `session` name collision (SQLAlchemy vs TestClient) is resolved by
pytest's nearest-conftest scoping — unit tests see the unit `session`, HTTP
tiers see the TestClient one — with no renames anywhere. Keeping fixture names
stable means zero edits to test function signatures; the reviewable diff is
deletions plus three small new files. One root conftest covers two identical
tiers instead of duplicating the triad in two conftests.

*Alternative rejected:* three per-tier conftests — duplicates the identical
HTTP triad in integration and contract, and adds nothing the scoping does not
already give.

*Alternative rejected:* one root conftest without the unit override — the unit
`session`/`clerk`/`manager` names would collide with the HTTP ones for unit
tests, forcing renames in every unit test signature.

### D2: One shared test secret, with an override escape hatch

The consolidated `client` factory sets `CREPOS_SECRET_KEY` to one constant
(e.g. `"test-secret-key"`) instead of ~20 per-file strings. Verified: no test
asserts on `CREPOS_*` values or the secret, and the four env-var sets are
otherwise identical (36 occurrences each). `make_client` accepts optional
keyword overrides so a future test that genuinely needs a different secret
(e.g. a cookie/signing edge case) can set one without reintroducing a
copy-pasted fixture.

### D3: `session` keeps its exact behavior; role fixtures come in two shapes

The shared `session` fixture reproduces today's body exactly: `seed_demo` with
the demo chef, login POST over `ORIGIN`, `assert login.status_code == 200` kept
(including the failure message). Role coverage:

- `manager` / `clerk` fixtures for the common shape — seed demo, optionally
  `add_manager`, log in on the fixture's own client, using the standard
  manager credentials.
- The two-client pattern (manager on a second client over the same database,
  where the clerk client exists only for seeding — 2 files) stays file-local but
  is built from the shared factories; a login overwrites a client's cookie, so
  the two-client shape cannot collapse into one fixture without changing
  behavior.
- Role fixtures bound to a non-standard identity stay file-local: `MANAGER_LOGIN`
  is `"manager"` in 8 files and `"boss"` in 2 — both are test content, and a
  file whose tests depend on its own manager identity keeps its fixture.

### D4: Consolidate exact duplicates; treat only inert noise as divergent

Each file's fixtures are compared against the shared definition during
implementation. Differences that are **inert noise** — normalize to the shared
fixture: the secret string, the database filename (`intake.db`, `catalog.db`,
… — every test gets its own `tmp_path` database regardless of name), which
fixture sets the env vars (`db_path` vs `client` — same values, same result),
and docstrings.

Differences that are **behavioral** — keep the fixture file-local: extra or
different env values, different seeding content (`init_database` vs
`seed_demo`), module scope (`tmp_path_factory`), the two-client cookie pattern,
a non-standard role identity the tests depend on, and SUT scaffolding in the
migration/schema files named in Non-Goals.

### D5: Verification is suite parity, not new tests

Principle II does not apply to a refactor with no new behavior: the gate is the
existing suite. `python -m pytest -q tests` must collect exactly 913 and pass
913 (baseline measured on `main`: 913 collected, 913 passed, ~93 s), each tier
green standalone (unit 427 / integration 303 / contract 183), plus
`ruff check src tests`. A final grep audit confirms no leftover copy-pasted
boilerplate remains.

## Risks / Trade-offs

- [A file's fixture diverges behaviorally but gets replaced by the generic one]
  → D4's inert-vs-behavioral classification and per-file comparison step; the
  913-parity run is the backstop — any behavior drift fails a test.
- [Unit/HTTP `session` scoping mistake (wrong fixture visible to a tier)] →
  the unit override in D1; per-tier collection counts checked after the change
  (unit 427 / integration 303 / contract 183).
- [`from helpers import login` fails to resolve in some tier] → pytest inserts
  `tests/` into `sys.path` via the root conftest's import; verified by the first
  tier run that replaces a local `login` def.
- [Secret consolidation breaks something that depends on a per-file secret] →
  verified no assertions on secrets/env; the parity run proves it; D2's override
  hatch covers future cases.
- [Dead fixture definitions left behind (Principle I violation)] → explicit
  cleanup task per tier plus the grep audit in D5.
- [Performance test's module-scoped fixtures interact with the root conftest] →
  `busy_db`/`sessions` stay file-local (Non-Goals); untouched.

## Migration Plan

Single change on one branch; commits grouped per tier. Rollback is `git
revert`; there is no runtime, data, or deployment impact — only `tests/`
changes.

## Open Questions

None.