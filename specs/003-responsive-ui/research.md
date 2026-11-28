# Phase 0 Research: Responsive Kitchen Interface

Feature: `specs/003-responsive-ui`. Each entry is Decision / Rationale / Alternatives
considered, as the plan's Technical Context feeds Phase 1. No `NEEDS CLARIFICATION`
remains in the spec; the two decisions the spec could not settle were put to the user
(R6, R7).

Evidence base: `src/app/main.py`, `src/app/auth.py`, `src/app/ui/*.py`, the five
templates under `src/app/ui/templates/`, `tests/integration/`,
`docs/user-guide.md`, `specs/001-dark-kitchen-management/contracts/http-api.md`,
`specs/002-db-backup/`.

---

## R1 — Where sign-in lives

**Decision**: a new unauthenticated page route `GET /signin` that renders two fields and
posts them as JSON to the **existing** `POST /auth/login` (`src/app/auth.py:239-252`)
using the same `fetch` pattern the stock, recipe and production forms already use. On
success the browser is redirected to the `next` path. Sign-out posts to the existing
`POST /auth/logout` (`auth.py:254-263`) and navigates to `/signin`.

**Rationale**: `/auth/login` already validates credentials, sets the `HttpOnly`
`SameSite=Lax` cookie with the 12-hour sliding window (`_set_session_cookie`,
`auth.py:135-144`), and answers every failure with one message that never says which
half was wrong (`auth.py:246-249`) — exactly what FR-001 and FR-003 require. Reusing it
means one login implementation (Principle I) and no extension of the JSON contract in
`http-api.md §Auth`. `fetch` sends `Origin` on POST, so the Origin guard
(`auth.py:156-183`) is satisfied without special-casing the sign-in route.

**Alternatives considered**:
- *Plain HTML form posting to a new `POST /signin` route.* Works without JavaScript, but
  it adds a second credential-verifying path (or an adapter plus an extracted helper),
  adds a state-changing route that the Origin guard must cover, and depends on browsers
  sending `Origin` on form submissions — which is less certain than on `fetch`. The pages
  already require JavaScript for every write, so JS-only sign-in is no new constraint.
- *A new JSON endpoint for the page login.* Rejected: duplicates `/auth/login` and
  changes the documented API contract for no user-visible gain.

## R2 — What an unauthenticated page request returns

**Decision**: content negotiation on the page routes. When `Accept` contains
`text/html`, an unauthenticated page request answers `303 See Other → /signin?next=<path>`;
otherwise it keeps the current `401` `UNAUTHORIZED` JSON envelope. Implemented once in
`src/app/ui/layout.py` as a shared dependency used by all four auth-gated page routes
(and by `/recipes/{id}`), not per route.

**Rationale**: FR-002 demands a sign-in screen for pages, while `http-api.md §Auth`
("All other endpoints require a valid session") and five existing test assertions pin the
JSON envelope: `test_stock_overview.py:91-93`, `test_recipes_ui.py:159-161`,
`test_production_ui.py:146-148`, `test_reports_ui.py:193-195`, `test_app_shell.py:153-158`.
`TestClient`/`httpx` sends no `Accept` header, so those requests keep matching today's
behaviour and stay green, while a browser navigation (which always sends
`Accept: text/html,...`) gets the page. `303` after a state-changing request is the
standard redirect-to-a-page status, and the API is unaffected: API clients that ask for
JSON or send no `Accept` still see the envelope.

**Alternatives considered**:
- *Always render the sign-in page with status 200.* Breaks five pinned assertions and the
  documented envelope behaviour, and would make programmatic calls to `/stock` receive
  HTML — a contract regression.
- *Always return the JSON envelope, tell staff to sign in elsewhere.* Fails FR-002 and is
  the current unusable-on-a-phone state.
- *Return HTML with status 401.* Keeps the status code but sends a body an API client
  cannot parse and still changes what the pinned tests assert.

## R3 — The `next` parameter must not become an open redirect

**Decision**: `/signin?next=…` accepts only an absolute same-origin path. Accepted:
starts with a single `/`, does not start with `//`, contains no scheme or host, and is not
the sign-in route itself. Anything else falls back to `/` and the sign-in page still
renders. `next` is rendered into the page as a hidden field / JS constant, URL-encoded.

**Rationale**: a redirect target taken from the query string is the classic open-redirect
vector (`?next=https://evil.example`, `?next=//evil.example`). The path-only rule keeps
FR-002 ("after signing in, the page originally requested") without ever sending a browser
off the kitchen's own origin, which is also what the Origin guard protects.

**Alternatives considered**: allow-listing the five known page paths — rejected because
`/recipes/{id}` and `/reports?from=…&to=…` are legitimate targets the list would have to
enumerate; a host-equality check — rejected because the app is single-origin by
configuration, so a path check is strictly simpler and sufficient.

## R4 — One layout instead of five documents

**Decision**: `base.html` (Jinja `{% extends %}`) owns `<head>`, the viewport meta, the
stylesheet link, the header/nav with the current page marked, and the message region; each
page template supplies its own content blocks. One stylesheet,
`src/app/ui/static/app.css`, mounted with Starlette's `StaticFiles` at `/static`
(already vendored by FastAPI — no new dependency). One shared script
`src/app/ui/static/app.js` replaces the three duplicated inline `<script>` blocks.

**Rationale**: today each template inlines its own near-identical `<style>` block
(`stock.html:7-37`, `recipes.html:7`, `production.html:7`, `reports.html:7`) and
`dashboard.html` has none, so four copies of every rule drift apart and one change cannot
be applied consistently — the direct cause of the inconsistency the feature names. A
cached stylesheet is one file on a slow kitchen connection instead of ~6 KB per page view.
Template inheritance is the boring, proven mechanism (Principle I).

**Alternatives considered**:
- *Keep CSS inline per template, in one shared block via `{% include %}`.* No mount and no
  cache, and re-sends the stylesheet on every page view; keeps the "which file owns this
  rule?" ambiguity.
- *A CSS framework or a JS frontend.* Rejected on the dependency rule and on Principle I:
  the app has no build step and none is needed for five server-rendered pages.
- *Separate mobile templates.* Rejected by FR-023 (one presentation, no phone-only page).

## R5 — Responsive tables without changing markup

**Decision**: keep the table markup exactly as it is — same `class` and `data-*` hooks the
tests assert (`tr.stock-row`, `td.quantity/minimum/status`, `tr.dish-row`,
`tr.balance-row`, `tr.run-line`, `tr.production-row`, `tr.waste-row`,
`tr.stock-value-row`, `article.item`, `article.run`, `li.movement`, `div.figure`) — and
restyle it at a breakpoint: below ~700 px each `<tr>` becomes a stacked block whose cells
carry their column label through `td::before` content driven by a `data-label` attribute.

**Rationale**: the column labels are already the `<th>` text, so the stacked view needs no
new DOM and no duplicated text; every existing HTML-shape assertion keeps passing, which
is the strongest available no-regression signal (SC-010, Principle IV). `data-label` is
presentation metadata, not behaviour, and tests never assert on it.

**Alternatives considered**:
- *Swap tables for definition lists or cards in the template at render time.* Would fork the
  markup contract the five UI test files parse and double the template logic for no gain.
- *Horizontal scroll inside a wrapper.* Fails FR-007 (no horizontal scrolling to read a
  figure) even though it is the common shortcut.
- *Hide low-priority columns below the breakpoint.* Fails FR-018 ("every column readable").

## R6 — Default state of each ingredient's history (user decision)

**Decision**: `<details open>` for ingredients below their minimum, `<details>` collapsed
otherwise — replacing today's unconditional `open` (`stock.html:118`).

**Rationale**: an always-open history puts 20 movement rows between two entry forms, so on
a phone a cook scrolls through history to reach the next item's receipt form; FR-010 caps
the list at 26 movements and FR-009 requires one item's balance to be readable at a
glance. Opening only the short items keeps the information a cook actually acts on
visible. The movement `<li>` rows stay in the DOM, so
`test_stock_overview.py:223-253` (every stored movement printed with exact quantity, type,
user, time) still passes — collapsed is a visibility state, not absent markup.

**Alternatives considered**: collapsed everywhere (loses the always-visible desktop history
the user guide describes); always open (the current phone problem); a server-side query
parameter per item (new state for a presentation choice).

## R7 — The dashboard's backup section (user decision)

**Decision**: keep `<section id="backup-status">` and replace the four empty divs with one
server-rendered paragraph stating that backups are not configured yet — no script, no
empty nodes.

**Rationale**: nothing fills those divs today. `src/app/api/backup.py` is a six-line
docstring promising `GET /api/backup/status`, `GET /api/backup/runs`,
`PUT /api/backup/config`; every module in `src/app/backup/` is a 7–8 line docstring stub;
the router is not mounted in `main.py:205-214`; `docs/user-guide.md:73` already documents
the section as a placeholder. Rendering a paragraph that says so is honest and satisfies
FR-020's "as it is today" without keeping dead markup (Principle I). The `id` stays so
feature 002's own UI task can replace the paragraph with real state.

**Alternatives considered**: delete the section entirely (cleanest, but drops a spec
requirement the user chose to keep); implement the `state.json` codec and dashboard render
here (pulls feature 002's scope into 003 — rejected).

## R8 — Surviving a session expiry in the middle of an entry

**Decision**: when a page form's `fetch` receives `401`, the shared script stores the
pending payload in `sessionStorage` keyed by the page path, shows "Your session expired —
sign in again", and links to `/signin?next=<path>`. On the next load of that page the
stored payload refills the matching form and the stored note is cleared; submitting again
sends the same values.

**Rationale**: FR-004 requires the typed values to survive a re-login. The cookie expires
after 12 hours of inactivity (`SESSION_TTL`, `auth.py:55`) and `current_user` re-issues it
on every success (`auth.py:222`), so expiry mid-entry is realistic at the start of a
shift. `sessionStorage` is per-tab and per-origin, is dropped when the tab closes, and
holds nothing sensitive beyond the quantity a cook was about to record anyway.

**Alternatives considered**: server-side pending-entry storage (new state, new failure
modes, nothing to reconcile); re-typing (explicitly refused by FR-004); keeping the form
open across a redirect (impossible — a full page load discards the DOM).

## R9 — No new dependency

**Decision**: `StaticFiles` from Starlette (vendored by `fastapi==0.163.2`) serves
`src/app/ui/static/`. No CSS framework, no bundler, no JS library, no browser-automation
test dependency.

**Rationale**: the constitution requires a written justification for any new dependency
and the pinned list (`requirements.txt:14-25`) covers everything needed. Responsive layout
is CSS; the three behaviours (post, retry, filter) are a few dozen lines of DOM code;
layout verification is done in a real browser tab by hand (R12), which needs no new
library.

**Alternatives considered**: `htmx` or a small JS framework (a dependency for markup
swapping CSS already does); Playwright for responsive assertions (a heavy dev dependency,
and its assertions would be screenshots nobody reads in CI).

## R10 — Light and dark themes and non-colour cues

**Decision**: `color-scheme: light dark` plus a `prefers-color-scheme: dark` palette in
`app.css`; all colours as custom properties so both themes come from one set of values.
Non-colour cues stay load-bearing: `Low stock` / `Enough` badge text, the `is-low` row
class, and the literal minus sign on a negative margin (`-0.20 EUR`, asserted by
`test_reports_ui.py:216-230`).

**Rationale**: FR-019 and SC-007 require legibility in a sunny kitchen and a dim one, and
require state to survive colour-blindness and dark mode. The text labels already exist;
the rewrite only has to keep contrast ≥ 4.5:1 in both palettes and must not replace a text
cue with a colour. The negative-margin assertion compares the cell's text, so no extra
label may be appended inside that cell.

**Alternatives considered**: a user-operated theme toggle (new preference to store for a
device that already reports one); colour-only badges (fails FR-019).

## R11 — Finding an ingredient on a long stock list

**Decision**: a client-side filter input on the stock page that hides non-matching item
panels and rows by toggling the `hidden` attribute, and a link from the dashboard's
low-stock count to `/stock?low=…`-style filtering only through the existing
`low_stock=all` view the page already renders (rows are sorted low-first server-side,
`stock.py:153`). The counts line "N item(s) on file, M item(s) below minimum" stays
computed server-side from all rows and is never recomputed by the filter.

**Rationale**: FR-010 requires ≤ 2 actions to an item's forms and SC-004 a receipt in
under 30 seconds with 20 items on file. Filtering in the browser needs no endpoint change,
and leaving the server-computed totals untouched keeps `test_stock_overview.py:135-151`
("1 item(s) below minimum", then "0 item(s) below minimum") true while a filter is applied.

**Alternatives considered**: server-side search query parameter (new API surface for a
list of at most a few hundred rows); paginating the list (a second round trip per item on
a slow connection).

## R12 — How the feature is verified

**Decision**: two layers. (a) `pytest` assertions on rendered HTML at the HTTP boundary —
the sign-in page's shape, the `Accept`-negotiated `303` and its `next` validation, the
low-stock-only open history, the dashboard's identity and low-stock count, `/static/app.css`
served — plus the existing five UI files and `test_performance.py` unchanged as the
regression net. (b) a manual browser pass at 360, 768 and 1280 px in light and dark themes,
recording the observations that SC-001/SC-006/SC-007 name (no horizontal scrolling, control
sizes, contrast).

**Rationale**: Principle II requires assertions on externally observable behaviour; CSS
layout cannot be meaningfully asserted from an HTML string, so the measurable part of
FR-007/FR-008 is checked in a real browser — the same way `docs/changelog.md` records the
T051 pages being opened in a browser before being documented. No dependency is added for
it (R9).

**Alternatives considered**: asserting on CSS text in tests (source-text assertions, which
Principle II forbids); headless browser automation (a dependency whose screenshots nobody
reviews in CI).

## R13 — Touch targets and keypad behaviour

**Decision**: `app.css` sets a minimum 44 px height on inputs, selects and buttons and
gives them ≥ 44 px tap areas with adequate spacing; quantity, price and plate fields keep
`type="text" inputmode="decimal"` (already present in the templates) and plate counts keep
`type="number" min="1"`; `:focus-visible` outlines at least 2 px.

**Rationale**: FR-008 is measurable at phone width, and a cook with wet or gloved hands
needs spacing, not density. `inputmode="decimal"` is what brings up the numeric keypad on
Android and iOS while keeping free-form validation on the server, which is why the
templates already use it instead of `type="number"` for decimal quantities.

**Alternatives considered**: 40 px targets (below the stated acceptance measure);
`type="number"` for quantities (rejects the exact decimal strings the ledger stores and
suppresses the decimal separator on some Android keypads).
