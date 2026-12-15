# Design

## Context

See proposal.md — Why. The state that shapes the approach:

- **The page has no layer of its own below the templates.** Every UI router hands
  its template the row dicts the API returns — `services/stock.py::list_stock` and
  `global_movements` (`src/app/ui/stock.py:102-116`),
  `services/summaries.py::stock_valuation` (`src/app/main.py:312-322`), and the
  order, sale and production rows from their services — so the page and the API
  cannot print different figures (FR-012, SC-003). Any reformatting done inside a
  service would change the JSON envelope at the same time.
- **The API's time format is frozen.** `specs/001-dark-kitchen-management/contracts/http-api.md`
  fixes "Times are ISO-8601 with offset"; `app/times.py::format_timestamp` is the
  one renderer behind it, called by every service row builder, and
  `tests/contract/test_conformance.py` pins the shape with `TIMESTAMP_RE`.
- **Two shapes reach a template for the same instant.** Timestamp columns are
  `DateTime` with `default=utc_now` (`src/app/models/movement.py:90`,
  `src/app/models/sale.py:80`) and SQLite has no `timestamptz`, so a re-read row is
  naive UTC while an object still live in the session can be aware — `utc_now`
  returns `datetime.now(UTC)`.
- **The frozen page contract already asked for half of this.**
  `specs/003-responsive-ui/contracts/pages.md` requires "one `<h1>` per page, no
  skipped level", so the stock page's h1 → h3 was a contract violation rather than
  a new rule; it names `time.movement-time` as a hook but says nothing about that
  element's text or a `datetime` attribute, and its ingredient-details row still
  describes the instant as "when (local time)". Governance forbids revising
  `specs/001-*` … `specs/008-*`, so the render language must be stated in the
  living spec instead.
- **The repo has no JavaScript test harness.** `app.js` behaviour is verified by
  screenshot; the captures are working-tree evidence under `tmp/`, not committed
  artifacts.
- **`impeccable detect` reads raw template files.** Jinja `{# … #}` comments never
  render, which is why the baseline scan over-counted em-dashes on stock,
  ingredient, catalog and categories.

## Goals / Non-Goals

**Goals:**

- One place owns the render language, so the next feature or the deferred identity
  pass reads `src/app/ui/display.py` and the `ui-display-language` capability
  instead of re-deriving it or silently regressing it.
- The API, the stored enums, the form payload keys and the frozen contracts are
  untouched: the render edge is the only layer that changes.
- Every staff screen degrades instead of failing — no JavaScript still prints a
  truthful zone-named line, and neither an unknown enum nor an unparseable instant
  takes a page down.
- The dashboard states a configuration that exists, decided once at startup.
- RED-first coverage at the HTTP boundary where the words are actually read
  (constitution Principle II), and the user-visible effects in `docs/changelog.md`
  (Principle V, Definition of Done).

**Non-Goals:**

- No i18n or locale framework. One language, like the one currency: the copy is
  English prose in the templates, and the enums are four module-level dicts.
- No revision of the frozen Spec Kit contracts, and no change to the JSON API, the
  stored values or the form payload keys.
- No server-side reader-zone rendering: the server does not know the reader's zone,
  and the no-JS page must keep a zone it can name.
- No JavaScript test harness for this change; the hydration scenario is verified by
  screenshot (tasks.md 2.4).
- The backup *cycle* itself stays `002-db-backup`'s delivery. This change states
  the configuration; running scheduled snapshots is not mine to claim.
- The rest of the `(s)` pluralization family (`stock.html:52`, `production.html:160`,
  `ticket.html:30`, …). Task 1.3 named the dashboard valuation line only; the
  remainder is a separate finding, not a silent omission.

## Decisions

### D1 — The display language lives at the render edge, as Jinja filters

Formatting happens in the templates, through filters, never in a service or a
route. The routers deliberately share their row builders with the API so the page
and the endpoint cannot disagree (Context, first bullet); a service that returned
"05:21 UTC" instead of the stored ISO string would change `contracts/http-api.md`'s
envelope and break `tests/contract/test_conformance.py` on every endpoint at once.

Alternatives considered and rejected:

- **Format inside the services** — one-line change, breaks the frozen API contract
  and every contract test that reads a timestamp.
- **A per-route presentation serializer** — the same six conversions rewritten in
  nine routers, nine chances to drift; this is the re-derivation the proposal is
  trying to prevent.
- **Client-side formatting only** — the no-JS page would keep printing microseconds
  and `PRODUCTION_USAGE`, which is the exact failure the spec's first scenario
  exists to prevent.

### D2 — One module of pure functions, registered once on the one Jinja env

`src/app/ui/display.py` holds six filters — `human_time`, `iso_time`,
`channel_label`, `status_label`, `movement_label`, `payment_label` — over four
private label maps, registered in `create_app` at `src/app/main.py:259-264` on
`app.state.templates.env`. They are pure: no session, no database, no I/O, so
`tests/unit/test_ui_display.py` exercises them without a fixture.

Filters rather than globals because `{{ move.type | movement_label }}` reads as a
transformation at the call site and composes with the rest of the pipeline; globals
would invite `movement_label(move.type)` and break the template's existing style.
A per-template `{% import %}` was rejected: nine templates re-importing one module
is nine places to forget. Keeping the maps private (`_CHANNEL_LABELS` …) means a
call site cannot bypass the readable fallback by reaching for a dict.

### D3 — Never raise on input the helpers do not recognise

`_parsed` (`display.py:49`) returns `None` for anything it cannot parse and both
time helpers return the value **unchanged**; `_label` (`display.py:95`) falls back
to `str(value).replace("_", " ").capitalize()`. The spec asks for exactly this
twice — "the page prints it unchanged and the page does not fail", "a page SHALL
NOT fail over a label" — because a ledger's stored names outlive a page's map.

Alternatives considered and rejected:

- **Raise and let the error handler render a 500** — one enum value nobody mapped
  would take down the whole stock page, including the balances the cook needs.
- **Render an empty string** — the cook loses the instant or the kind entirely,
  which is worse than an unmapped word.
- **Fall back to `str(value)`** — prints `some_state`, the machine form the
  requirement forbids, and hides the gap instead of making it readable.

### D4 — A naive value is UTC; an aware value is converted; the text names the zone

Both time helpers land on `astimezone(UTC)` before formatting
(`display.py:74-76`, `display.py:90-91`), because the storage convention gives two
shapes for one instant (Context). The human form drops microseconds and the offset
suffix for `%Y-%m-%d %H:%M UTC`: the page is read by a cook, not by a parser, and
minute precision is what the spec asks for.

Printing the server's local zone was rejected: the kitchen host's zone is not the
reader's, and an unnamed or host-named zone makes the ledger ambiguous across a
DST change. Naming UTC costs a cook nothing and stays true everywhere.

### D5 — The machine instant travels in `datetime=` with an explicit offset

`iso_time` attaches `+00:00` to a naive value rather than emitting it bare
(`display.py:79-92`). This is the load-bearing detail: a browser parses an
offset-less ISO string as *local* wall time, so a bare `2026-12-12T05:21:12` would
print the stored UTC digits under the reader's own zone label — the right digits,
the wrong instant, and no error anywhere.

`app.js::localTimes()` (`src/app/ui/static/app.js:1062-1078`) then upgrades each
`time[datetime]` through `Intl.DateTimeFormat` at the same minute precision,
skipping anything `new Date()` cannot parse. The server text stays the no-JS truth;
the script only changes what the eyes get. Rendering the reader's zone server-side
was rejected — the server does not know it — and so was generating timestamps in
the script, which would leave the no-JS page with nothing.

`ticket.html:26` moved from `<p class="ticket-time">` to
`<time class="ticket-time" datetime>` to join the pattern; `app.css:1014` selects
`.ticket-time` by class, so the element change is style-neutral.

### D6 — Machine hooks keep the stored names; only the words change

`data-type="{{ move.type }}"`, `<input type="radio" name="payment_method"
value="{{ method }}">` and `data-to-status` all stay raw, because `app.js` selects
on them and the settlement stores what the form posts. The kitchen word is the
label's *text* and nothing else. Every enum test asserts both halves in the same
test — the printed word beside the stored `data-type`, the visible word beside the
radio's `value` — so a future change cannot quietly map the hook too.

Mapping the value attributes as well was rejected: it would break the script's
selectors and change the request payload, which the proposal rules out.

### D7 — Backup truth comes from startup config, validated once

`AppConfig.backup_dir: Path | None` (`src/app/main.py:111`) reads
`CREPOS_BACKUP_DIR`, validated in `load_config` by `_backup_dir`
(`src/app/main.py:135-150`): the path must exist and be writable, or startup
aborts naming the variable and the fix. The `/` route passes
`backup_configured = config.backup_dir is not None` (`src/app/main.py:321`) and
`dashboard.html:70-74` renders one paragraph from it.

The variable name and the validation rule are the ones
`specs/002-db-backup/quickstart.md` already names, so this change wires the
configuration that feature's runbook describes without delivering the cycle.

Alternatives considered and rejected:

- **Stat the directory per request** — a filesystem call on every dashboard load,
  and a directory created mid-session would flip the copy between two renders.
- **Probe for existing snapshot files** — the section states the *configuration*;
  whether a cycle has run yet is `002-db-backup`'s state to report.
- **Keep hardcoding "not configured"** — the placeholder that contradicted the
  shipped feature, which is what task 1.2 removes.

Constitution Quality Standards decides the shape: a startup configuration error
fails fast with an actionable message rather than surfacing at request time.

### D8 — Pluralization is a template branch, not a dependency

`dashboard.html:49-53` picks between two fixed strings on `unpriced_count == 1`.
One language and one currency means there is nothing to generalise; a pluralization
library would be a dependency for one sentence (constitution Principle I, YAGNI),
and `{{ n }} item{{ 's' }}` is the hack being fixed. The count itself still comes
from `stock_valuation` and prints verbatim — only the agreement changes.

### D9 — The em-dash finding is pinned on rendered text, not on templates

`tests/integration/test_staff_copy_emdash.py` strips HTML comments from each
rendered page and counts against the detector's saturation (8), because the
detector scans raw files where Jinja comments inflate the count (Context, last
bullet). Pinning the raw count instead would measure prose the cook never sees and
would fail on any documentation added to a template — the false positives that
caused this finding in the first place.

### D10 — The living spec owns page rendering; the frozen history stays frozen

The render language is stated as the new `ui-display-language` capability rather
than as an edit to `specs/003-*`, which governance places off limits and which
still describes the pre-F5 renders. The frozen `pages.md` remains the machine-hook
inventory it is — `li.movement[data-type]`, `time.movement-time`, the form
`action`s — and this change adds attributes and words without removing a single
hook from it.

## Risks / Trade-offs

- [`/sales` printed the stored payment enum — `sales.html:36` rendered
  `{{ sale.payment_method }}`, and `tests/integration/test_sales_ui.py:113` pinned
  the raw form] → Short of the delta spec's "payment methods in kitchen words".
  **Closed:** the sale heading renders `payment_label` and both page assertions
  (`test_sales_ui.py`, `test_sales_flow.py`) pin the kitchen word; the API echo
  stays raw and keeps its contract coverage.
- [Four screens printed a kitchen timestamp with no `<time datetime>` hook —
  `order_intake.html:18`, `production.html:162`, `recipes.html:240`,
  `sales.html:38`] → Those lines carried no machine hook and never hydrated to the
  reader's zone, while the movement log beside them did. **Closed:** each now wraps
  as stock's movement log does, with one integration test per screen pinning the
  hook against the API's own instant.
- [`CREPOS_BACKUP_DIR` was not in `.env.example`, though `docker-compose.yml`
  mounts `/backups/crepos` and passes `.env` through] → An operator following the
  documented deploy path never learned the variable exists, and the dashboard then
  said "not configured" forever. **Closed:** `.env.example` names it with the
  quickstart's value, pinned by `test_the_env_example_names_the_backup_variable`.
- [The label maps can drift from the stored enums] → The readable fallback keeps an
  unmapped value on screen as words rather than breaking the page (D3), and the
  integration tests compare the printed word against `movement_label`/`human_time`
  applied to the API's own row, so a new enum value shows up as a readable mismatch
  rather than a crash.
- [`localTimes()` rewrites text the server already printed, so a slow script shows
  UTC first and the reader's zone after] → Accepted: the server text is truthful in
  its own zone, the swap is same-instant, and the alternative (no hydration) leaves
  the kitchen wall reading the wrong clock all day.
- [Em-dash counts stay above the detector's saturation on the raw templates] → The
  advisory measures files, not pages; the rendered-text test is the honest measure
  and the raw findings are documented false positives (`tmp/detect-2.2-*.json`).
- [The heading test pins an exact four-heading sequence] → Intentional: it is the
  only way to catch a future skip, and the sequence is the page's documented
  outline. A new section must be added to the assertion in the same change.

## Migration Plan

No data, API or deployment change — one new module, template filters, two static
assets, tests and docs.

1. Merge with the changelog entries and the RED-first tests already in the tree.
2. Operators who want automatic backups set `CREPOS_BACKUP_DIR` to an existing,
   writable directory (the compose file already mounts `/backups/crepos`). Left
   unset, the dashboard states backups are not configured and nothing else changes.
   A set-but-unusable value aborts startup with the variable named — that is the
   intended fail-fast, not a regression.
3. Verify in the browser at 360 px (constitution Principle III): the dashboard's
   backup section in both states, the stock page's heading outline, and a
   non-UTC browser zone re-printing the movement log's times.
4. Rollback is reverting the change: no stored value, payload key or endpoint
   shape moved, so the pre-change code reads the same database.

## Open Questions

None that would change the approach. Whether the remaining `(s)` pluralizations and
the identity pass belong to one follow-up change or two is a scope question for
that change, not this one.