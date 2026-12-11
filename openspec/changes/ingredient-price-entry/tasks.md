# Tasks

## 1. Current price on the ingredient details page

- [x] 1.1 RED: add tests to `tests/integration/test_ingredient_details_ui.py` — the
  details page shows the price in force per registered unit of measure for an
  ingredient that has one, and states "no price recorded" for an ingredient that
  has none (spec R2). Verify: the tests FAIL against the current page (RED,
  constitution Principle II).
- [x] 1.2 GREEN: the details route carries the current price in its context
  (`services/costing.py::price_at` + `format_cents`; no price row → the stated
  "no price recorded"), and `ingredient.html` prints it read-only. Verify: group
  1.1's tests pass (GREEN); the shared `ingredient_row`/API shape is unchanged
  (existing ingredient contract tests still pass).

## 2. Price form on the ingredient details page

- [x] 2.1 RED: add tests — the details page carries a price form with a fixed
  action on `POST /api/ingredients/{id}/prices` carrying only
  `input[name=unit_cost]` (required) and its status line, posting through the
  existing endpoint (INV-1: no page-only write route); a recorded price becomes
  the price in force and shows as the current price; a refused price shows the
  endpoint's message and appends no row (spec R1). Verify: the tests FAIL
  (RED).
- [x] 2.2 GREEN: implement the form following the display-form pattern (fixed
  action, the shared submit core, the form-card styling); the price stays
  effective immediately — no `effective_from` control on the page (backdating
  and scheduling remain API-only). Verify: group 2.1's tests pass (GREEN); the
  existing price API tests still pass.
- [x] 2.3 Update `docs/user-guide.md`'s Prices paragraph: a price is recorded
  from the ingredient's page, effective immediately; the API path remains for
  backdated or scheduled prices. Verify: the guide describes the delivered
  behavior.

## 3. Dashboard unpriced guidance

- [x] 3.1 RED: update `tests/integration/test_app_shell.py` — the unpriced note
  no longer sends managers to a price form that does not exist on `/stock`; it
  says prices are recorded on the ingredient's page and links to a surface that
  reaches those pages (spec R3). Verify: the test FAILS against the current
  wording.
- [x] 3.2 GREEN: reword `dashboard.html`'s unpriced note and its link
  accordingly; the unpriced count itself is unchanged. Verify: group 3.1's test
  passes (GREEN).
- [x] 3.3 Add the `docs/changelog.md` entry for the change (price surface on the
  details page, current-price line, truthful unpriced guidance — constitution
  Principle V, user-visible). Verify: the changelog describes the delivered
  behavior.

## 4. End-to-end through the surface (constitution Principle III)

- [x] 4.1 Exercise the flow through the details page: an ingredient with no price
  recorded says so on its page; record a price from that page; the page shows it
  as the current price; the dashboard's unpriced count drops. Verify: observable
  end-to-end through the page surfaces, not only the API.

## Workflow follow-up

- Archive the change after the project's review requirements are satisfied (PR
  review, constitution Principle V).
- Verify the archived result.