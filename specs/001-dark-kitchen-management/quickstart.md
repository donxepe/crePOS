# Quickstart Validation: Dark Kitchen Management

**Feature**: `specs/001-dark-kitchen-management` | **Date**: 2026-11-10

Run these scenarios after implementation to prove the feature works end-to-end.
Full API shapes: [`contracts/http-api.md`](contracts/http-api.md). Entities and
invariants: [`data-model.md`](data-model.md). Expected numbers are computed so
you can verify them by hand — a mismatch means a costing or deduction bug.

## Prerequisites

- mise (pins Python 3.13.18 and creates/activates the repo-root `.venv`), the repo
  checkout, no external services (SQLite is created locally).

```bash
mise install                # pinned Python 3.13.18 + uv
mise run venv               # create/activate .venv (mise-managed, never `python -m venv`)
mise run install            # uv pip install -r requirements.txt (pinned ==)
mise run crepos init --db kitchen.db         # creates schema + admin user
mise run crepos seed-demo                    # seeds items below (see Scenarios)
mise run crepos serve                        # web UI on http://127.0.0.1:8000
```

Startup reads four variables and refuses to run without them, naming the one that
is missing, the value it got and the fix (app factory, `src/app/main.py`):

| variable | value used here |
|---|---|
| `CREPOS_DB` | the single SQLite file, default `kitchen.db` |
| `CREPOS_BASE_URL` | `http://127.0.0.1:8000` — also the `Origin` the guard accepts |
| `CREPOS_CURRENCY` | one 3-letter ISO code, fixed at setup |
| `CREPOS_SECRET_KEY` | a long random string signing the session cookie; keep it out of the repo |

Every scenario assumes a logged-in session; the boilerplate below is the auth part
of every call, so omit it from the commands that follow. A session cookie is
`HttpOnly`/`SameSite=Lax` (`Secure` when `CREPOS_BASE_URL` is `https`) and lasts
12 hours of inactivity; **state-changing calls (POST/PUT/PATCH/DELETE) must carry
an `origin` matching the base URL** or they are rejected `UNAUTHORIZED`
(contracts/http-api.md §Auth, research R7).

```bash
curl -c cookies.txt -X POST localhost:8000/auth/login \
  -H 'origin: http://127.0.0.0:8000' -H 'content-type: application/json' \
  -d '{"login_name": "chef", "password": "kitchen-demo-password"}'   # seeded by seed-demo
```

## Demo seed data (what `seed-demo` loads)

| Ingredient | Unit | Min stock | Receipt | Price |
|---|---|---|---|---|
| Flour | kg | 2.0 | 10.000 | 0.60 |
| Milk | L | 1.0 | 4.000 | 0.90 |
| Butter | kg | 1.5 | 2.000 | 5.00 |
| Sugar | kg | 0.5 | 1.000 | 0.80 |

Recipe **Crêpe Classique**, batch = 20 plates, selling price 3.00/plate:
flour 1.000 / milk 0.400 L / butter 0.200 / sugar 0.100 per batch.
Per-batch cost = 0.60 + 0.36 + 1.00 + 0.08 = **2.04** (204 cents, exact) → per-plate
`round_half_up(204 ÷ 20)` = **0.10** → margin 300 − 10 = **2.90/plate**. All money is
integer cents; per-plate figures are cents too (INV-6), so nothing is displayed at
a precision the data cannot hold.

Recipe lines require a recorded price (FR-014), which `seed-demo` sets for all
four ingredients above.

## Scenario A — Receipts and balances (User Story 1)

```bash
curl -b cookies.txt localhost:8000/api/ingredients?low_stock=all
```
Expected: Flour `quantity "10.000"`, all `is_low_stock` false.
Check `GET /api/ingredients/{flour_id}/movements`: one RECEIPT of +10.000; balance equals the sum (INV-1).

## Scenario B — Production deducts stock and prices the batch (User Stories 2–3)

```bash
curl -b cookies.txt -X POST localhost:8000/api/production \
  -H 'origin: http://127.0.0.0:8000' -H 'content-type: application/json' -d '{"recipe_id": 1, "plates": 30}'
```
Expected 201: total cost **3.06** (= 1.5 × 2.04). Balances now flour 8.500, milk 3.400, butter 1.700, sugar 0.850.

## Scenario C — Insufficient stock blocks with zero state change (edge case)

```bash
curl -b cookies.txt -X POST localhost:8000/api/production \
  -H 'origin: http://127.0.0.0:8000' -H 'content-type: application/json' -d '{"recipe_id": 1, "plates": 200}'
```
Expected **409** `INSUFFICIENT_STOCK` listing flour shortfall (needs 10.000, has 8.500) and the others; re-check Scenario A — balances unchanged (contract conformance #3).

## Scenario D — Waste, then low-stock flag (User Story 1)

```bash
curl -b cookies.txt -X POST localhost:8000/api/ingredients/{butter_id}/waste \
  -H 'origin: http://127.0.0.0:8000' -H 'content-type: application/json' -d '{"quantity": "0.5", "reason": "expired"}'
curl -b cookies.txt localhost:8000/api/ingredients?low_stock=all
```
Expected: butter balance 1.200 with `is_low_stock: true` (min 1.5); waste value at entry-time price = **2.50**.

## Scenario E — Price change moves margins, not history (User Story 4)

```bash
curl -b cookies.txt -X POST localhost:8000/api/ingredients/{butter_id}/prices \
  -H 'origin: http://127.0.0.0:8000' -H 'content-type: application/json' -d '{"unit_cost": "5.50"}'
curl -b cookies.txt localhost:8000/api/recipes
```
Expected: Crêpe Classique batch cost now **2.14**, per-plate `round_half_up(214 ÷ 20)` = **0.11**, margin 300 − 11 = **2.89**. But `GET /api/production` still shows the Scenario B entry at 3.06 — entry-time snapshots (INV-5), not recomputed prices.

## Scenario F — Period summary (User Story 4)

```bash
curl -b cookies.txt 'localhost:8000/api/summaries/period?from=<today-T>&to=<today>'
```
Bounds are whole UTC days (T045): on a host whose clock is not UTC, `<today>` is
`date -u +%Y-%m-%d` — a local-date window reads `[]` for the day's runs.
Expected today: production cost by dish Crêpe Classique **3.06**; waste value **2.50**; ending stock value at *current* prices = **15.44** (flour 8.500 kg at 0.60 = 5.10, milk 3.400 L at 0.90 = 3.06, butter 1.200 kg at 5.50 = 6.60, sugar 0.850 kg at 0.80 = 0.68).

## Scenario G — Recipe versioning (User Story 2)

```bash
curl -b cookies.txt -X PUT localhost:8000/api/recipes/1 \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"plates_per_batch": 20, "selling_price": "3.50", "lines": [{"ingredient_id": {flour}, "quantity_per_batch": "1.1"}, ...all four lines...]}'
```
Expected: version 2 created; `GET /api/production` still references version 1 quantities; old summaries untouched (INV-3).

## Scenario H — Fractional batch residue (rounding policy, INV-6)

Create a second recipe with `plates_per_batch: 3` and flour
`quantity_per_batch: "0.100"` (flour price 0.60/kg), then log **1 plate**:

```bash
curl -b cookies.txt -X POST localhost:8000/api/production \
  -H 'origin: http://127.0.0.0:8000' -H 'content-type: application/json' -d '{"recipe_id": 2, "plates": 1}'
```

Hand calculation under INV-6: `ceil(100000 mg × 1 ÷ 3)` = **33334 mg** → flour
balance drops by exactly **33334 mg** (rendered `"0.033"` kg at 3 dp — the
stored minor-unit integer is authoritative); line cost
`round_half_up(60 × 33334 ÷ 1_000_000)` = **0.02**. Re-check the movement
history: the recorded deduction is 33334 mg, not 33333 — the third of a gram
is never silently dropped, and the balance still equals the movement sum
(INV-1). The 3 dp JSON rendering cannot show a milligram (`"0.033"` is both
33333 and 33334 mg), so the residue is read from the stored integers:

```bash
sqlite3 kitchen.db "select quantity_signed from stock_movement where type='PRODUCTION_USAGE' and source_ref='2';"  # -33334
sqlite3 kitchen.db "select quantity from ingredient_stock where ingredient_id=1;"                                # 8466666 = 10000000 - 1500000 - 33334
```

Also prove FR-014: `POST /api/ingredients` for a new ingredient (no price), then
`POST /api/recipes` using it → **400** `MISSING_PRICE` naming the ingredient,
and `GET /api/ingredients` shows its balance untouched.

## Full test suite

```bash
mise run test      # python -m pytest -q tests — unit + integration + contract (Principles II–V gate)
mise run lint      # ruff check src tests
```
All green is required before merge (Principle V quality gate). The same two
commands are the PR gate in `.github/workflows/ci.yml`: `mise install --locked`
(installs exactly the tools in `mise.lock`), `mise run install`, `mise run test`,
`mise run lint` — the mise-pinned 3.13.18 and the repo-root `.venv`, with no
CI-specific overrides.
