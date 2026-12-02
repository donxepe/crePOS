# Quickstart & Validation: Ingredient Details Page

Feature branch: `006-ingredient-details-page` | Spec: [spec.md](./spec.md)

Validation guide only — implementation lives in `tasks.md`. Every check below is a
runnable scenario against the real endpoints; contracts and field names come from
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
python -m pytest -q tests/integration/test_ingredient_details_ui.py   # red, for the right reasons
python -m pytest -q tests/integration/test_stock_overview.py          # the /stock suite still green
python -m pytest -q tests/contract/test_stock_contract.py \
                      tests/integration/test_stock_flow.py            # API movement behavior pinned

```bash
python -m pytest -q tests/integration/test_ingredient_details_ui.py
python -m pytest -q tests/integration/test_stock_overview.py
python -m pytest -q tests/integration/test_performance.py
mise run lint
python -m pytest -q tests        # full suite, last, once
```

## Manual walkthrough (browser at http://127.0.0.1:8000)

1. **Row link (US3 / FR-006)** — `GET /stock`: each ingredient row shows exactly
   one new link (its name) to `/ingredients/{id}`; the R6 history panels, totals and
   the raw-ledger "...and N older movements" links look exactly as before.
2. **Page + balance (US1 / FR-001)** — follow a row link: heading shows the stored
   name; balance line matches that row's `/stock` figure character-for-character;
   ledger newest-first with type, signed quantity, who, when, cost/price marker,
   source ref.
3. **Paging (FR-002)** — make one ingredient long enough to page:

   ```bash
   # 55 receipts ⇒ the details page must render 50 rows + the "Load older" link
   for i in $(seq 1 55); do
     curl -s localhost:8000/api/ingredients/<id>/receipts \
       -H 'content-type: application/json' -b <cookie> \
       -d '{"quantity":"1","total_cost":"1.00"}' > /dev/null
   done
   ```

   Reload the page: 50 rows, one `Load older movements` link to
   `/ingredients/<id>?before=<last row id>`; following it shows strictly earlier
   rows (no overlap) and the terminus page has **no** older affordance. A hand-typed
   `?before=not-a-number` renders the newest page instead of erroring.
4. **Display unit (US2 / FR-004)** — on `/stock` no display-unit control exists any
   more; on the details page the select offers the applicable sub-units of the
   registered unit, preselected to the stored value; saving posts
   `PATCH /api/ingredients/<id>` `{"display_unit": …}` and both pages then show the
   new choice. An invalid value is refused with the endpoint's message and the
   select keeps its previous value.
5. **Unknown id (FR-007)** — `GET /ingredients/999999` renders the shared unknown-item
   page (shell, nav, message naming the id, link to `/stock`); `curl -i` without an
   HTML `Accept` gets `404` + the standard envelope.
6. **Zero-movement ingredient (FR-002)** — create one via the API, open its page: the
   empty state names the first action and links to `/stock`.

## SC-002 baseline (`/stock` height)

1. Before touching `stock.html`: with a db seeded to ~200 ingredients (the performance
   suite's seed is the reference scale — `tests/integration/test_performance.py`
   seeds demo + history into its tmp db), record `/stock`'s rendered document height
   (browser devtools or headless measure) and note it in the implementation PR.
2. After the change: re-measure with the same seed; MUST be ≤ baseline (two removed
   per-row blocks vs one added link).

## FR-010 performance gate

`tests/integration/test_performance.py` already bursts `GET /stock` and two write
paths under ten concurrent sessions at p95 ≤ 500 ms. The new route inherits the same
gate via an identical burst test against `GET /ingredients/{id}` on the same seeded
db (pattern: the file's `sessions` fixture + `_burst`). No performance engineering is
in scope — a failing gate here is investigated like any regression.

## Done when (spec "Done When", condensed)

- All four user stories' acceptance criteria verified by the targeted checks above and the manual walkthrough.
- `/stock` suite unchanged except the two permitted diffs; full suite green; lint clean.
- `contracts/pages.md` merged into the 003 contract in the same change as the code; SC-002 baseline recorded.
