# Quickstart & Validation: Stock Movement Log

Feature branch: `007-stock-movement-log` | Spec: [spec.md](./spec.md)

Validation guide only — implementation lives in `tasks.md`. Every check below is a runnable scenario
against the real endpoints; contracts and field names come from
[contracts/pages.md](./contracts/pages.md) and [data-model.md](./data-model.md).

## Prerequisites

```bash
mise sync                      # python 3.13.18 + .venv (mise.toml is the source of truth)
rm -f kitchen.db
mise run crepos init --db kitchen.db        # schema + admin account
mise run crepos seed-demo                   # demo ingredients, recipes, history
mise run crepos serve                       # http://127.0.0.1:8000  (admin/admin)
```

## Test-first gate (Principle II — before any implementation lands)

The new checks MUST fail against current code first:

```bash
python -m pytest -q tests/integration/test_stock_overview.py   # red for the new global-log assertions
```

After implementation, the full set of checks:

```bash
python -m pytest -q tests/integration/test_stock_overview.py
python -m pytest -q tests/contract/test_stock_contract.py \
                      tests/integration/test_stock_flow.py            # API movement behavior pinned
python -m pytest -q tests/integration/test_performance.py
mise run lint
python -m pytest -q tests        # full suite, last, once
```

## Manual walkthrough (browser at http://127.0.0.1:8000)

1. **Global log (US1 / FR-001, FR-002, FR-003)** — `GET /stock`: the old per-ingredient
   "Movement history" section is gone. In its place a single "Movement log" section, **collapsed by
   default** (`<details>` with no `open` attribute). Expand it: the most recent 200 movements across
   all ingredients, newest-first, each entry showing the ingredient (as a link to its details page),
   type, signed quantity with its unit, unit cost (or "no price recorded"), user, timestamp, and
   source reference when present.
2. **Row link (US2 / FR-005, FR-006)** — each ingredient row in the balance table shows exactly one
   link (its name) to `/ingredients/{id}`. The details links no longer live in any history heading.
   Follow one link and confirm the details page renders for that ingredient.
3. **Empty state (US1 / FR-008)** — a kitchen with no movements shows a clear empty state in the
   log naming the first action (record a receipt, waste, or correction).
4. **Bounded log (FR-001)** — with more than 200 movements recorded, only the 200 most recent
   appear in the global log; the oldest is still reachable via its ingredient's details page.
5. **Unchanged surface (US3 / FR-007)** — the balance table columns (ingredient, on hand, minimum,
   status), the low-stock badges, the filter controls, and the movement-entry / minimum cards are
   unchanged.

## SC-003 baseline (`/stock` height)

1. Before touching `stock.html`: with a db seeded to the performance suite's scale
   (`tests/integration/test_performance.py` seeds demo + a year of history into its tmp db), record
   `/stock`'s rendered document height (browser devtools or headless measure) and note it in the
   implementation PR.
2. After the change: re-measure with the same seed; MUST be ≤ baseline. The change removes the
   per-ingredient history panels and adds one collapsed `<details>` block plus one link per row, so
   the collapsed (default) view should be at or below the pre-change height.

## FR-010 performance gate

`tests/integration/test_performance.py` already bursts `GET /stock` under ten concurrent sessions
at p95 ≤ 500 ms against a seeded db of ~55,000 movements. The global log is the read most likely to
grow with history, so it is exercised by that same `/stock` burst — no new performance test is needed.
No performance engineering is in scope; a failing gate here is investigated like any regression.

## Done when (spec "Done When", condensed)

- All three user stories' acceptance criteria verified by the targeted checks above and the manual
  walkthrough.
- `/stock` suite updated to pin the new global-log markup and drop the removed-history assertions;
  full suite green; lint clean.
- `contracts/pages.md` merged into the 003 contract in the same change as the code; SC-003 baseline
  recorded.
