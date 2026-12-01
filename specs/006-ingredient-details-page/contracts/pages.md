# Phase 1 Contract: Ingredient Details Page (additive)

Feature branch: `006-ingredient-details-page` | Spec: [spec.md](./spec.md)

This is an **additive entry** to the page contract held at
[`specs/003-responsive-ui/contracts/pages.md`](../../003-responsive-ui/contracts/pages.md).
At implementation time these sections are merged into that file (clean-cutover
principle: the live contract is updated in the same change as the code). The JSON
API contract is **not modified**: no new endpoints; `PATCH /api/ingredients/{id}`
keeps its documented payload and refusal behavior.

## 1. Route entry (appended to §1 Page routes)

| Route | Session required | Anonymous request | Response |
|---|---|---|---|
| `GET /ingredients/{ingredient_id}` | yes | as above, `next=/ingredients/{ingredient_id}`; unknown id → shared unknown-item page (`Accept` includes `text/html`) or `404` `NOT_FOUND` envelope (other Accepts) | ingredient details page |

Query string: `?before=<positive integer movement id>` — a cursor naming the last
movement already shown; the page renders strictly older movements. Absent ⇒ newest
page. A malformed value (non-numeric, ≤ 0) degrades to the newest page rather than
erroring: rendered links only ever contain valid ids, and a consult-only ledger must
never dead-end on a hand-typed URL. The API endpoint's strict `VALIDATION_ERROR`
response is untouched (different surface).

## 2. Page contract for `GET /ingredients/{id}`

| Item | Contract |
|---|---|
| Shell | exactly the shared shell (003 pages.md §2): viewport meta, one stylesheet `/static/app.css`, one deferred `/static/app.js`, marked nav, one `<h1>` (the ingredient name), page title `Ingredient — crePOS`, message region `role="status"` |
| Balance line | name + current stored balance as `get_ingredient_row` formats it (same string `/stock` prints for the row) — no computed figure appears on this page (FR-003/SC-002) |
| Ledger rows | each movement exactly as `movement_row` renders it today: type, signed quantity with sign cue, who entered it, when (local time), cost or price-unknown marker, source ref; newest first, 50 per page (`DETAILS_PAGE_SIZE = 50`) |
| Older affordance | single link **`Load older movements`** → `/ingredients/{id}?before=<id of last rendered row>` iff the probe fetch returned a further row; it disappears at the terminus — checked per fetch, never from a stored count (FR-002) |
| Empty ledger | `p.empty` naming the first action: record a movement for this ingredient in the shared card on `/stock`, with a link there (shared empty-state convention, FR-002) |
| Display form | one always-visible `<form class="display" action="/api/ingredients/{id}" data-method="PATCH" data-kind="display">`: select `name="display_unit"` whose options are the applicable sub-units of the ingredient's registered unit (same option set and order as the relocated `/stock` markup), selected option = stored `display_unit` (registered unit when unset), submit, and `.display-status[role="status"]` |
| Writes | no page-only write route (INV-1): the form is the only writer on this page and posts to the existing endpoint with body `{"display_unit": <str>}`; on refusal the status line carries the endpoint's message and the select keeps its previous value after reload |

### Markup hooks (appended to §4)

| Page | Hook | Meaning |
|---|---|---|
| ingredient details | `article.item[data-ingredient-id]` wrapper; ledger rows with the **same classes as `/stock`'s movement `<li>`s** so SC-003 parity is styleable and testable without duplication | shared row semantics |
| ingredient details | `.load-older` link (the only pagination control); its `href` is the cursor URL above | paging affordance |
| ingredient details | `form.display[data-method="PATCH"][data-kind="display"]`, `select[name=display_unit]`, `.display-status` — the hooks previously pinned on `/stock` rows, now their single home (FR-004) | relocated display unit |

## 3. Diff to the stock page (`/stock`) — exactly two changes (FR-006)

| Change | Contract |
|---|---|
| Removed per row | `<button class="display-toggle">` and the hidden `<div class="display-forms">` block, with their `form.display` content; no display unit can be set from `/stock` anymore (sole home: the details page) |
| Added per row | exactly one link to `/ingredients/{id}`: the row head name becomes `<a href="/ingredients/{{ id }}">{{ name }}</a>`, all other row markup unchanged (`article.item[data-ingredient-id]`, `.balance`, the R6 `details[summary]` history panel with its below-minimum `open` behavior, totals, and the existing raw-ledger `p.older` link — untouched) |

`app.js`: the now-dead `.display-toggle` disclosure wiring is deleted in the same
change (Principle I); the generic form POST/status handlers that already drive
`form.display` are reused unchanged, so no JS is required for the relocation to
work. `app.css`: toggle-only rules removed; ledger-row and display-form styles
carry over as-is since hooks are unchanged or relocated whole.

## 4. Unknown-item page (`ingredient_unknown.html`)

| Item | Contract |
|---|---|
| Shell/nav | identical shell (003 §2), same navigation, title states the id is unknown |
| Body | states that ingredient `{id}` is not known; links back to `/stock` |
| Status | `404` for HTML requests on an unknown id (parity with `GET /recipes/{id}`); other Accepts get the standard envelope |

## 5. Acceptance cross-walk (spec FR/SC → contract line)

- FR-001 name + balance + ledger: §2 balance line & ledger rows.
- FR-002 paging + vanish + empty state: §2 older affordance & empty ledger; §1 `before` rule.
- FR-003 no computed figures: §2 balance line ("no computed figure").
- FR-004 relocation, sole home, same field name, refusal unchanged: §2 display form; §3 removed row.
- FR-006 exactly two `/stock` changes, raw link preserved: §3 both rows.
- FR-007 unknown page, shared shell: §4; non-HTML 404 in §1/§4.
- SC-002 `/stock` height ≤ baseline: §3 (form block removed per row) — measured per quickstart.md.
- FR-010 performance gate: inherited via the existing suite + a burst test for this route (quickstart.md).
