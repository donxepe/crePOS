# Feature 006 — Baseline Records

## T001 — Owner confirmation (HTML full-ledger surface)

**Status: marked done in `tasks.md`, but no signed record exists on disk.** As of
2026-11-30, `tasks.md` has T001 checked, yet neither this file nor any other
feature-006 artifact (spec.md Assumptions,
`.specify/assessments/ingredient-details-page/decision.md`, checklists) contains
the required confirmation with name + date. Either the owner's confirmation is
recorded here or T001 is reopened — before implementation tasks start.

## T002 — SC-002 baseline: `/stock` document height at the reference scale

Captured 2026-11-30 while `src/app/ui/templates/stock.html` was unmodified
(last commit touching it `646be7a`; working tree clean under `src/`). T015
re-measures post-change with this exact seed and method; the SC-002 bar is that
the new height ≤ **12,615 px**.

### Seed (identical for T015)

Code path, not a data copy — run in order against a fresh DB file:

1. `seed_demo(db, login_name="chef", password="kitchen-demo-password")`
   (`src/app/cli.py`)
2. `seed_history(db)` (`tests/integration/test_performance.py` — the
   performance suite's own module seed; see its `busy_db` fixture)

Resulting kitchen (deterministic — `seed_history` uses no RNG): **32
ingredients** (4 demo + 28 extras; spec/tasks say "~200", but the scale pinned
by the reference module is 32, inside plan.md's < 200 ceiling), **56,189 stock
movements** over a year of history, 11 users.

### Serving

```
CREPOS_DB=<fresh file> \
CREPOS_BASE_URL=http://127.0.0.1:8000 \
CREPOS_SECRET_KEY=<random> \
  .venv/bin/python -m app.cli serve --db <fresh file>
```

(uvicorn, single worker). Sign in as `chef` / `kitchen-demo-password` through
the HTML form at `/signin`, then load `GET /stock`.

### Measurement method

- Engine: managed headless Chromium driven via the eval `browser` namespace —
  Chrome/158.0.0.0 (UA `Mozilla/5.0 … Chrome/158.0.0.0 Safari/537.36`).
- Viewport **360×800**, device pixel ratio 1, default zoom/locale; no CSS
  overrides, nothing injected. 360 px is this feature's mobile design width
  (the manual passes use it); any fixed width would do for the comparison as
  long as pre and post match — this one is *the* SC-002 number.
- On `/stock`, after navigation with `load` fired and the page's own count line
  present: wait `document.fonts.ready`, settle 300 ms, read
  `document.documentElement.scrollHeight`. Two reads ~750 ms apart were
  identical (page has no images or lazy content; `app.js` adds nothing to the
  layout at rest).

### Result

| Viewport | Document height | Role |
|---|---|---|
| **360×800** | **12,615 px** | **the SC-002 baseline figure** |
| 1280×900 | 7,201 px | context only — not part of the comparison |

Page state at capture: `32 item(s) on file, 0 item(s) below minimum` — 32
`tr.stock-row`, 32 history `article.item`, all 32 `<details>` collapsed (no
item below minimum, so no open panels contributed height).
