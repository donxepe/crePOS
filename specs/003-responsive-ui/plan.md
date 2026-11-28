# Implementation Plan: Responsive Kitchen Interface

**Branch**: `003-responsive-ui` | **Date**: 2026-11-26 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `specs/003-responsive-ui/spec.md`

## Summary

Replace the five standalone, desktop-width page templates with one shared layout
(`base.html` + one stylesheet) that works from a 360 px phone to a desktop, and add the
sign-in/sign-out screen the app does not have today. Everything is presentation: the
JSON endpoints, the auth token format, the Origin guard, the ledger arithmetic and the
exactness rules are untouched, and the existing HTML-shape assertions in
`tests/integration/test_*_ui.py` stay green as the no-regression proof.

Two behaviours are genuinely new, both driven by the phone requirement:

1. **`GET /signin`** — a real sign-in page. It posts to the existing
   `POST /auth/login`, so there is exactly one login path and the JSON contract is not
   extended (research R1).
2. **`Accept`-negotiated page auth** — a page requested by a browser without a session
   redirects `303` to `/signin?next=<path>`; the same request without an HTML `Accept`
   keeps today's `401` JSON envelope, which five test files and `http-api.md §Auth` pin
   (research R2).

The dashboard's `#backup-status` section becomes an honest placeholder paragraph instead
of four empty divs: feature `002-db-backup` is specced but its code is docstring-only
stubs (`src/app/api/backup.py`, `src/app/backup/*.py`), so nothing can fill them
(research R7; user decision).

## Technical Context

**Language/Version**: Python 3.13.18, pinned in `mise.toml` (constitution §Tooling & Environment)

**Primary Dependencies**: `fastapi==0.163.2` (routing + Starlette `StaticFiles`, already
present), `jinja2==3.1.6` (templates), `uvicorn==0.54.0`. **No new dependency** — no JS or
CSS build tooling is added (constitution Quality Standards: dependency justification).

**Storage**: unchanged — the single SQLite file (`kitchen.db`, WAL, SQLAlchemy 2.1.9).
This feature writes nothing new.

**Testing**: `pytest==9.2.0` with `fastapi.testclient.TestClient` asserting rendered HTML
(the established pattern: regexes over markup classes, `data-*` attributes, form field
names, and figure text compared against the JSON API). Responsive layout is verified in
a real browser tab at 360 / 768 / 1280 px, not in tests — no browser-automation
dependency is added.

**Target Platform**: browsers on Android/iOS phones (smallest 360 px viewport), tablet
768 px, desktop 1280 px; light and dark device themes. Served by one uvicorn process on
the kitchen network.

**Project Type**: single web service — one process serving a JSON API plus the
server-rendered staff UI (`src/app`), with the CLI entry point `app.cli`.

**Performance Goals**: existing limit holds and is asserted: `GET /stock` under 500 ms
p95 across 10 concurrent staff sessions (`tests/integration/test_performance.py:549-603`,
plan 001). One extra `/static/app.css` request per page load in a browser is cached after
the first page; the server-side render cost is unchanged (no new query is added — the
dashboard's low-stock count reuses `list_stock`).

**Constraints**: no client-side framework; progressive enhancement only (a page with JS
disabled still renders all figures and links, and `/signin` still works as a page);
`HttpOnly` session cookie stays unreadable by scripts; every state-changing request keeps
passing the Origin guard; no page may require horizontal scrolling at 360 px.

**Scale/Scope**: 5 templates rewritten (1,008 lines today), 1 new `base.html`, 1 new
`app.css`, ~1 new page route (`/signin`), ~90 lines of shared page JavaScript replacing
the three per-template scripts, docs (`docs/user-guide.md` §2 and the pages table) plus a
changelog entry. Existing suites: 5 UI integration files, 1 auth file, 1 shell file,
1 performance file.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Gate | Status |
|---|---|---|
| I — Clarity, no dead code | Delete the four empty `#backup-status` divs (nothing has ever filled them) and the four duplicated `<style>` blocks; no dual phone/desktop template tree, no compatibility shim for the old markup. | PASS |
| II — Test-First | Red-first tests before implementation for every new observable behaviour: `GET /signin` renders, the HTML-`Accept` redirect with `next`, `next` rejected when it is not a same-origin path, the low-stock-only open history, the dashboard identity + low-stock count, and the sign-in page refusing bad credentials. Browser-only behaviours (FR-003 retention, FR-004 refill, FR-010 filter, FR-024 in-flight control) run under the relaxation recorded in spec.md "Constitution Compliance"; their markup hooks are still test-asserted. Existing HTML-shape tests are updated only where the markup contract legitimately changes. | PASS |
| III — Integration coverage | One end-to-end flow on a phone-sized screen before merge: sign in → record a receipt → log a run → read the resulting balance and margin (`quickstart.md` §3, SC-005/SC-010). No real external network; `TestClient` plus a manual browser pass. | PASS |
| IV — Six-month maintainability, clean cutover | One `base.html` + one stylesheet replaces five inline stylesheets in the same change; every page route keeps its URL and context keys, so no caller changes; `app.auth` exposes one `authenticate()` helper used by both the JSON endpoint and the sign-in page — no second login implementation. | PASS |
| V — Quality gates, Definition of Done | `mise run lint` and `mise run test` green; `docs/user-guide.md` §2 rewritten (the "no login form on any page" sentences become false), pages table updated for `/signin`, changelog entry in the same change. | PASS |
| Quality Standards — dependencies | No dependency added: `StaticFiles` comes from Starlette, which FastAPI already vendors. | PASS |
| Tooling & Environment (mise) | No `mise.toml`, `requirements.txt` or Python-version change; verification runs inside the mise venv. | PASS |
| Dev Workflow | Lands as a PR with this spec/plan reference, one human review, docs + changelog. | PASS |

**Gates**: no violations, so **Complexity Tracking** is not required. Two spec wording
decisions were resolved with the user rather than relaxed silently: the backup section
keeps an honest placeholder instead of real backup state (FR-020 clause; 002 is
unimplemented), and stock history opens only for items below minimum (FR-013). Both are
recorded in `research.md` (R7, R6).

**Post-Phase-1 re-check**: the design adds one GET route, one static mount, one helper
function in `app.auth`, and template inheritance. No data-model change, no contract
change, no new dependency, no new project. All gates still PASS.

## Project Structure

### Documentation (this feature)

```text
specs/003-responsive-ui/
├── spec.md                  # input
├── plan.md                  # this file
├── research.md              # Phase 0 — 13 decisions with rationale and rejected alternatives
├── data-model.md            # Phase 1 — presentation records + UI state (no new tables)
├── quickstart.md            # Phase 1 — run and verification guide (phone widths, automated checks)
├── contracts/
│   └── pages.md             # Phase 1 — the page contract: routes, auth behaviour, markup hooks
└── checklists/
    └── requirements.md      # spec quality checklist (already passing)
```

`tasks.md` is produced by `/speckit.tasks`, not here.

### Source Code (repository root)

```text
src/app/
├── main.py                      # add StaticFiles mount + the dashboard's user/low-stock context
├── auth.py                      # extract authenticate(); add the optional-session dependency
├── ui/
│   ├── signin.py                # NEW: GET /signin (page) — posts to the existing /auth/login
│   ├── layout.py                # NEW: shared page-render helper + the Accept-negotiated auth redirect
│   ├── stock.py                 # unchanged route/context; template rewritten
│   ├── recipes.py               # unchanged route/context; template rewritten
│   ├── production.py            # unchanged route/context; template rewritten
│   ├── reports.py               # unchanged route/context; template rewritten
│   ├── templates/
│   │   ├── base.html            # NEW: header, nav, footer, stylesheet link, message region
│   │   ├── signin.html          # NEW: two fields + the refusal message
│   │   ├── dashboard.html       # extends base; backup placeholder paragraph; low-stock count
│   │   ├── stock.html           # extends base
│   │   ├── recipes.html         # extends base
│   │   ├── production.html      # extends base
│   │   └── reports.html         # extends base
│   └── static/
│       ├── app.css              # NEW: the one stylesheet (mobile-first, dark theme, breakpoints)
│       └── app.js               # NEW: form post, session-expiry retry, stock filter
└── api/                         # untouched — the JSON contract does not change

tests/
├── integration/
│   ├── test_app_shell.py        # dashboard identity + low-stock count; static asset served
│   ├── test_auth.py             # unchanged (cookie/guard rules are untouched)
│   ├── test_signin_ui.py        # NEW: sign-in page, HTML-vs-JSON auth behaviour, next handling
│   ├── test_stock_overview.py   # markup hooks stay; history open only for low-stock items
│   ├── test_recipes_ui.py       # markup hooks stay
│   ├── test_production_ui.py    # markup hooks stay
│   ├── test_reports_ui.py       # markup hooks stay
│   └── test_performance.py      # unchanged limit, must stay green
└── unit/                        # untouched — services are not touched
```

**Structure Decision**: single project, one process (the layout 001 established). The UI
layer gains `layout.py` (render + auth-redirect helper) so the four page routers share
one code path, and `signin.py` for the one new page route. Static assets live next to the
templates under `src/app/ui/static/`, mounted at `/static`, because there is no build step
and no separate frontend tree (research R4).

## Complexity Tracking

No constitution violations to justify.
