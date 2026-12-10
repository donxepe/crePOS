# Tasks

## 1. Baseline

- [x] 1.1 Record the green baseline per tier: run `python -m pytest -q tests/unit`, `python -m pytest -q tests/integration`, and `python -m pytest -q tests/contract` standalone, plus the full suite. Verify: all green before any edit; collected counts are unit 427 / integration 303 / contract 183, total 913 (the parity numbers every later task checks against).

## 2. Shared fixtures foundation

- [x] 2.1 Create `tests/helpers.py`: constants (`BASE_URL`, `ORIGIN`, `DEMO_LOGIN`, `DEMO_PASSWORD`, one `TEST_SECRET_KEY`), the `login(client, login_name, password)` helper, `add_manager(db_path, login_name, password)` (one standard body writing the MANAGER `User` row, design D1), and the `make_client(db_path, monkeypatch, **env_overrides)` / `seed_and_login(...)` factories (design D2). Verify: `ruff check tests` clean and `python -m pytest --collect-only -q tests` still collects 913 — nothing is wired in yet.
- [x] 2.2 Create root `tests/conftest.py`: the HTTP fixtures `db_path`, `client`, `session` (seeded demo chef, logged in, with today's assert and failure message), `seeded_client`, and the `manager`/`clerk` TestClient fixtures, built from `helpers` (design D1, D3). Verify: `pytest --collect-only -q tests` still collects 913; per-tier counts 427/303/183; full suite still green — local fixtures override the root ones, so behavior is unchanged at this step.
- [x] 2.3 Create `tests/unit/conftest.py`: `session` (SQLAlchemy `Session` over `build_engine` + `create_schema`, overriding the root's by directory scoping), `engine`, and the `clerk`/`manager` `User`-row fixtures (design D1). Verify: collection unchanged (913); unit tier collects 427; suite green.

## 3. Integration tier cutover

- [x] 3.1 In every integration file defining the standard triad (find them: `grep -rl "def db_path" tests/integration`), compare each fixture body against the shared shape per design D4, then delete the local `db_path`/`client`/`session` definitions and let the root conftest serve them; where a test body calls `login`, replace the local `def login` with `from helpers import login`. Fixtures with behavioral divergence (design D4) stay file-local. Verify: `python -m pytest -q tests/integration` collects 303 and passes.
- [x] 3.2 In the integration files with role fixtures (`grep -rl "def manager\|def clerk" tests/integration`), delete the local `manager`/`clerk` fixtures that match the shared shape and the local `add_manager` definitions in favor of `helpers.add_manager`; the two-client manager pattern stays file-local but is built from the shared factories (design D3). Verify: the integration tier collects 303 and passes; `grep -A3 "def db_path\|def manager\|def clerk" tests/integration` shows only the documented file-local remainders.

## 4. Contract tier cutover

- [x] 4.1 Same cutover in the contract files (`grep -rl "def db_path" tests/contract` — 8 files): triad, role fixtures, and `add_manager` copies, per design D4. Verify: `python -m pytest -q tests/contract` collects 183 and passes.

## 5. Unit tier cutover

- [x] 5.1 In the unit files defining the `session`/`engine`/user fixtures (find them: `grep -rl "def session\|def engine" tests/unit`), delete the local definitions in favor of `tests/unit/conftest.py`, keeping local setup only in the SUT files named in design Non-Goals (`test_db.py`, `test_modifier_schema.py`, `test_order_schema.py`, `test_order_lifecycle_migration.py`, `test_recipe_line_migration.py` — confirm each tests the DB functions themselves, per D4). Verify: `python -m pytest -q tests/unit` collects 427 and passes.

## 6. Parity and dead-code audit

- [x] 6.1 Full-suite parity: `python -m pytest -q tests` collects exactly 913 and passes 913; `ruff check src tests` clean; report the test-LOC delta (`wc -l tests/*/*.py | tail -1` vs the 22,104 baseline). Verify: all numbers match the task 1.1 baseline and the LOC dropped.
- [x] 6.2 Dead-code audit (constitution Principle I): grep for leftover boilerplate — `tmp_path / "…db"` fixture definitions outside the documented one-offs, `monkeypatch.setenv("CREPOS_` blocks outside `tests/helpers.py`, local `def login`/`def add_manager` copies, and unused imports in cut-over files. Verify: zero matches outside the documented exclusions and the suite is green.

## Workflow follow-up

- No `docs/changelog.md` entry — the change has no user-visible effect (proposal, Impact).
- Archive the change after the project's review requirements are satisfied (constitution Principle V).
- Verify the archived result.