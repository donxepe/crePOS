# Quickstart: Responsive Kitchen Interface

Verification guide for `specs/003-responsive-ui`. Contracts:
[`contracts/pages.md`](./contracts/pages.md); interface state:
[`data-model.md`](./data-model.md). No implementation detail belongs here — the work
sequence is `tasks.md`.

## 1. Prerequisites

```bash
mise install                      # pinned Python 3.13.18 + uv (constitution §Tooling)
mise run venv                     # create/recreate .venv
mise run install                  # pinned dependencies from requirements.txt
```

`mise.development.local.toml` (gitignored) must supply the three `serve`-required values
— `CREPOS_BASE_URL`, `CREPOS_CURRENCY`, `CREPOS_SECRET_KEY` — as documented in
`docs/user-guide.md` §1. This feature adds no configuration and no dependency.

```bash
mise run crepos init --db kitchen.db      # schema + admin account (prompts for password)
mise run crepos seed-demo                 # demo ingredients + Crêpe Classique + staff "chef"
mise run crepos serve                     # http://127.0.0.1:8000
```

Demo credentials after `seed-demo`: login name `chef`, password `kitchen-demo-password`.
The account created by `init` is `admin` with the password you entered.

## 2. Automated checks

```bash
mise run lint                                        # ruff over src and tests
mise run test                                        # the whole suite

# Targeted runs: `mise run test <args>` APPENDS to `python -m pytest -q tests`, so the
# whole suite still runs. Narrow the path instead, through the mise-activated venv:
mise exec -- python -m pytest -q tests/integration/test_signin_ui.py -x          # new behaviour, red first
mise exec -- python -m pytest -q tests/integration/test_stock_overview.py \
  tests/integration/test_recipes_ui.py tests/integration/test_production_ui.py \
  tests/integration/test_reports_ui.py
mise exec -- python -m pytest -q tests/integration/test_performance.py           # 500 ms p95 still holds
```

Expected:

- `test_signin_ui.py` — `GET /signin` returns `200` with two fields; `GET /stock` with
  `Accept: text/html` and no session returns `303` with `Location` pointing at
  `/signin?next=/stock`; the same request without an HTML `Accept` returns the `401`
  `UNAUTHORIZED` envelope; `?next=https://evil.example` and `?next=//evil.example` redirect
  to `/` instead of following the value.
- The four existing UI files pass **unchanged**: their markup hooks, form actions, field
  names and figure comparisons against the JSON API are the no-regression proof (FR-022,
  SC-010).
- `test_auth.py` passes unchanged — the cookie attributes, the origin guard and the
  one-message login refusal are untouched.
- `test_performance.py` — `GET /stock` p95 under 500 ms across 10 staff sessions.

## 3. End-to-end flow on a phone (the integration pass, Principle III)

Open the served app in a browser tab at a **360 px** viewport (devtools device emulation,
a narrow window, or a real phone on the kitchen network) and walk this sequence. Each step
maps to a success criterion.

| # | Action | Expected | SC |
|---|---|---|---|
| 1 | Open `http://127.0.0.1:8000/stock` signed out | the sign-in page appears, not a JSON error | SC-003 |
| 2 | Sign in as `chef` | landed on `/stock`, name shown in the header, under 10 s | SC-002 |
| 3 | Read the list | every item's name, quantity + unit, minimum and Low/Enough state visible; no horizontal scrolling; no horizontal scrollbar anywhere on the page | SC-001 |
| 4 | Type part of one ingredient's name | only that item's panel remains; the "N item(s) on file, M item(s) below minimum" line still counts everything | FR-010 |
| 5 | Open its receipt form, enter `10.000` and `0.60`, submit | the keypad is numeric; the reloaded page shows the new stored balance and the new history row with price, `Chef`, and a timestamp; under 30 s total | SC-004 |
| 6 | Open `/production`, pick Crêpe Classique, enter `30` plates | the deduction quantities are listed before submitting; under 20 s | SC-005 |
| 7 | Submit | the balances drop by exactly the quantities shown in step 6, and those quantities appear in `/stock` history | SC-005 |
| 8 | Enter a plate count the shelf cannot cover | the refusal lists every short ingredient with required and available quantities, fully readable at 360 px, and says nothing was deducted | SC-009 |
| 9 | Open `/reports` | every dish row's selling price, cost per batch, cost per plate and margin readable without sideways scrolling or truncation; a negative margin reads with its minus sign | SC-001, FR-019 |
| 10 | Open `/recipes/{id}`, add a line, save | a new version number with recomputed cost and margin; the earlier version still listed | FR-017 |
| 11 | Sign out from the header | returned to the sign-in page; `/stock` sends you back there again | SC-003 |

Repeat steps 1-5 and 9 at **768 px** and **1280 px** with the device theme switched to
dark: same figures, no sideways scrolling, text and labels legible against their
background (SC-007), controls at least 44 px in the tap dimension (SC-006).

Session-expiry check (FR-004): start a receipt entry, delete the `crepos_session` cookie in
devtools, submit — the page must say the session expired rather than lose the entry, send
you to `/signin?next=/stock`, and after signing in show the quantity and unit cost you had
typed still in the form.

In-flight check (FR-024): with devtools network throttling, submit a receipt and, before
the answer arrives, confirm the submit control is disabled and the message region says the
entry is being recorded; trigger a refusal (a waste below zero) and confirm the control is
usable again with the quantity and reason still typed.

Landing-page check (FR-020, R7): signed in, `/` shows the four destinations, the signed-in
name, the currency, the count of items below minimum linking to `/stock`, and the backup
section as a single paragraph stating backups are not configured yet — no empty divs.

## 4. What must not change

Re-run the reconciliation the user guide describes, before and after the rewrite: each
balance equals its movement history sum, each dish's cost per plate matches a hand
calculation from the listed prices, and the 30-day period summary figures match
`GET /api/summaries/period`. Same values, identical strings (SC-010).

## 5. Documentation and changelog (Principle V)

- `docs/user-guide.md` §2 must stop saying "There is **no login form on any page**" and the
  pages table must gain `/signin`; the curl login stays documented as the API path.
- The unauthenticated-page sentence ("returns the JSON envelope … rather than HTML") gains
  the browser case: an HTML request is redirected to the sign-in page.
- `docs/changelog.md` gains an entry describing the layout, the sign-in page, the
  low-stock-only open history, and the backup placeholder.

## 6. Teardown

Nothing to undo: no schema, dependency or configuration change. `git checkout` of the
previous commit returns the old pages.
