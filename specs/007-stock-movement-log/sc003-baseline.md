# SC-003 baseline: `/stock` rendered document height (T001)

Recorded **before any edit** (quickstart.md "SC-003 baseline"), 2026-12-02.

- Database: `/tmp/sc003-baseline/kitchen.db` — performance-suite seed scale
  (`seed_demo` + `seed_history` from `tests/integration/test_performance.py`):
  56,189 movements, 32 ingredients, 14,235 production entries (a year of history).
- Server: `python -m app.cli serve --db /tmp/sc003-baseline/kitchen.db --port 8000`,
  signed in as `chef`.
- Measurement: headless Chromium (omp-managed), viewport 1365×768 CSS px, dpr 1.25,
  collapsed default view (no `<details>` expanded).

| Metric | Value |
|---|---|
| `document.documentElement.scrollHeight` | **5614 px** |
| `document.body.scrollHeight` | 5566 px |

Pre-change markup present as expected: 32 `article.item` history panels,
`h2` headings = Record a movement / Set a minimum / Movement history.

T012 re-measures with this same db and viewport; result MUST be ≤ 5614 px.

## T012 re-measure (after the change), 2026-12-02

Same db (`/tmp/sc003-baseline/kitchen.db`), same server command, same headless
Chromium viewport 1365×768 CSS px / dpr 1.25, collapsed default view.

| Metric | Value | Baseline | Verdict |
|---|---|---|---|
| `document.documentElement.scrollHeight` | **2504 px** | 5614 px | **≤ baseline — SC-003 satisfied** |
| `document.body.scrollHeight` | 2456 px | 5566 px | — |

Measured 3× (reload between): 2504, 2504, 2504 px — stable.

Post-change markup present as expected: 1 `<details>` (collapsed, `open` = 0),
0 `article.item` history panels, `h2` headings = Record a movement / Set a
minimum / Movement log, 32 balance rows.
