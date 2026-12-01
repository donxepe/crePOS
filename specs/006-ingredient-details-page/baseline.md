# Feature 006 — Baseline Records

## T001 — Owner confirmation (HTML full-ledger surface)

**Confirmed 2026-11-30 by LZ** (owner, in-session): (1) the HTML full-ledger
surface at `GET /ingredients/{id}` is wanted for live reconciliation, replacing
raw-JSON consultation; (2) removing the display-unit toggle from `/stock` rows —
its sole home becomes the ingredient's details page — is unnoticeable. T001 is
satisfied; implementation proceeds.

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

## T015 — SC-002 re-measure after all markup changes

Captured 2026-11-30 at commit `7a57e2ec83` (US1–US3 landed), with the identical
seed (fresh DB: `seed_demo` + `seed_history` → 32 ingredients, 56,189 movements,
11 users — verified before serving) and the identical method (headless
Chromium, viewport 360×800, DPR 1, sign-in through the `/signin` HTML form,
`document.fonts.ready` + 300 ms settle, `scrollHeight`).

| Viewport | Document height | Baseline | Δ |
|---|---|---|---|
| **360×800** | **11,028 px** | 12,615 px | **−1,587 px** |

Two reads ~750 ms apart were identical (11,028 / 11,028). Page state matched
the baseline capture: `32 item(s) on file, 0 item(s) below minimum`, 32
`tr.stock-row`, all 32 `<details>` collapsed.

**SC-002 satisfied:** 11,028 px ≤ 12,615 px. The removed per-row display-form
blocks outweigh the added row-head link, as the quickstart predicted.
