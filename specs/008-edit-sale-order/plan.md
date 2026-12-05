# Implementation Plan: Edit Order Before Recording Sale

**Branch**: `008-edit-sale-order` | **Date**: 2026-12-03 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `specs/008-edit-sale-order/spec.md`

## Summary

Let the clerk edit the pending order on the sales page before recording it:
per-line plate steppers (decrease from 1 removes the line), a per-line remove
button, and an explicit "Clear order" button — plus persistence of the edited
pending order in `sessionStorage` so a page reload or an expired-session
sign-in restores it exactly as left. The change is **client-side only**
(`sales.html`, `app.js`, `app.css`): the write path stays the single
`POST /api/sales` contract, and the amount charged stays the server's price
snapshot re-read after the reload (FR-009, INV-5, FR-012 of feature 005).

## Technical Context

**Language/Version**: Python 3.13.18 (mise-pinned) for the server; vanilla ES2020 for the page script (no framework, per feature 003 research R4 — one shared `app.js`)

**Primary Dependencies**: FastAPI + Jinja2 (unchanged); no new dependencies — the feature adds markup hooks and JS state handling only

**Storage**: SQLite (unchanged); the pending order lives in `sessionStorage` on the clerk's device only (spec assumption: no server-side pending-order storage)

**Testing**: pytest via `TestClient`; client-side behavior is pinned by the established convention — assertions on the markup and the `/static/app.js` / `/static/app.css` assets the server ships (`TestClient` runs no JavaScript; see `tests/integration/test_ui_feedback.py`), plus API-level flow tests proving the recorded sale matches the edited payload

**Target Platform**: Linux server serving responsive HTML to counter browsers

**Project Type**: web service (single app, `src/app`)

**Performance Goals**: edits are in-memory state changes; persistence is a `sessionStorage.setItem` per edit — no server round-trip until "Record sale" (spec assumption)

**Constraints**: one write path (`POST /api/sales`, INV-1); charged amount is the server's snapshot, never client-dictated (FR-009); edit controls meet the app's 44 px tap-target / keyboard / screen-reader bar (FR-012, feature 003 research R13)

**Scale/Scope**: 3 files changed (`sales.html`, `app.js`, `app.css`); no server code, no schema, no API change; ~4–6 new integration tests

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Assessment |
|---|---|
| I. Clarity and simplicity | PASS — reuses the existing cart state (`Map` keyed by recipe id), the existing `renderCart()` recomputation, and the existing `sessionStorage` plumbing pattern. One mechanism carries the pending order (see research R2); no second write path. |
| II. Test-first | PASS — tasks phase lands failing tests before the JS/markup changes (asset/markup assertions + API flow tests). |
| III. Integration coverage | PASS — end-to-end flows exercised through `TestClient`: edited payload recorded via `POST /api/sales`; refusal paths (empty order, dish without a saved version) already server-tested and re-asserted with edited payloads. JS behavior pinned per the established asset-assertion convention. |
| IV. Maintainability | PASS — clean cutover: the sales branch of the §7 expired-session refill (`refillCart` + the `entry.kind === "sales"` branch) is replaced by the single cart-persistence mechanism and deleted in the same change (no dead code). |
| V. Quality gates | PASS — `mise run test` and `mise run lint` green; docs/changelog entry for the user-visible change in the same change. |

No violations; no relaxations.

**Principles exercised**: I, II, III, IV, V.

## Project Structure

### Documentation (this feature)

```text
specs/008-edit-sale-order/
├── plan.md              # this file
├── research.md          # Phase 0 output
├── data-model.md        # Phase 1 output (client-side pending-order state)
├── quickstart.md        # Phase 1 output
└── contracts/
    └── pages.md         # Phase 1 output (markup hooks + persistence contract, pointer-style per 007)
```

### Source Code (repository root)

```text
src/app/ui/
├── templates/sales.html   # cart-row edit controls, "Clear order" button
├── static/app.js          # stepper/remove/clear handlers, cart persistence + restore
└── static/app.css         # edit-control styling at the 44 px tap-target bar
```

No changes under `src/app/api/`, `src/app/services/`, `src/app/models/`, or
`src/app/ui/sales.py` — the server contract and arithmetic are untouched.

**Structure Decision**: the feature lives entirely in the sales page's
presentation layer. `GET /sales` already renders everything needed (dishes,
prices, currency); `POST /api/sales` already accepts the edited order's shape.

## Complexity Tracking

No violations — section intentionally empty.
