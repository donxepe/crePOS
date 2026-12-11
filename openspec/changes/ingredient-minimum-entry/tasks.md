# Tasks

## 1. Minimum form on the ingredient details page

- [x] 1.1 RED: add tests to `tests/integration/test_ingredient_details_ui.py`
  mirroring the display-form tests — the details page carries a minimum form
  with a fixed action on `PATCH /api/ingredients/{id}`, `data-method="PATCH"`
  and its own `data-kind` (the session-expiry refill key; the page's price and
  display forms must stay distinguishable), carrying only
  `input[name=min_stock_quantity]` (`required`, pre-filled with the stored
  minimum as printed by the row, static unit label from the registered unit of
  measure) and its status line (spec R2); saving through the endpoint changes
  the minimum everywhere it prints and writes no movement; a refused minimum
  shows the endpoint's message and changes nothing (spec R1). Verify: the
  tests FAIL against the current page (RED, constitution Principle II).
- [x] 1.2 GREEN: implement the form following the display-form pattern —
  fixed action, the shared submit core (`scalarPayload` sends only
  `min_stock_quantity`), the field pre-filled server-side from
  `row.min_stock_quantity` (no client fill); styling mirrors the price form
  (`form.minimum` + `.minimum-status` error/ok selectors in `app.css`,
  replacing nothing yet — the card's selectors go in group 2). Verify: group
  1.1's tests pass (GREEN); the existing PATCH API tests still pass; the two
  PATCH forms on the page never collide (each sends only its own keys).

## 2. The card leaves /stock

- [x] 2.1 RED: update `tests/integration/test_stock_overview.py` — replace
  `test_one_minimum_card_edits_only_the_minimum` (and the now-unused
  `EDIT_CARD_RE`/`EDIT_OPTION_RE` helpers) with a test that the overview
  carries no minimum-edit control — no `edit-picker` form, no
  `data-kind="edit"` form, no "Save minimum" button — while the Minimum
  column, badges and low-first ordering stay (already pinned by the
  balance-table tests) (spec R3); drop the minimum-card block from
  `test_the_filter_controls_and_both_entry_cards_are_unchanged` (the movement
  card and the filters stay pinned); update the file-header paragraph that
  still describes per-item `form.edit` minima. Verify: the new/updated tests
  FAIL against the current page (the card still exists).
- [x] 2.2 GREEN: remove the card from `stock.html` (form, its comment and the
  header's hook list); delete the `edit-picker` sync block, the
  "Choose an ingredient first" guard branch and the picker mentions in the
  header docs from `app.js`; delete the `edit-picker`/`edit-status` selectors
  from `app.css`; update the `ui/stock.py` docstring. Verify: group 2.1's
  tests pass (GREEN); `rg 'edit-picker|edit-status|data-min|data-kind="edit"'`
  finds nothing in `src/` (constitution Principle I: no dead code); the three
  API-level minimum tests (badge, no-movement, refusal) still pass.

## 3. Documentation

- [x] 3.1 Rewrite `docs/user-guide.md`'s "Edit the minimum" section (it
  currently describes the pre-card per-row toggle): the minimum is recorded
  from the ingredient's page — pre-filled with the stored minimum in the
  registered unit, in force immediately, the badge and below-minimum count
  follow on the next read; `/stock` keeps the read-only column, badge and
  ordering; the API PATCH remains for scripts. Update the pages table: the
  `/stock` row drops "set-a-minimum"; the `/ingredients/{id}` row lists the
  page's forms, including the price form it never mentioned. Verify: the guide
  describes the delivered behavior.
- [x] 3.2 Add the `docs/changelog.md` entry for the change (the minimum is
  recorded from the ingredient's page; the card leaves `/stock` —
  constitution Principle V, user-visible). Verify: the changelog describes the
  delivered behavior.

## 4. End-to-end through the surface (constitution Principle III)

- [x] 4.1 Exercise the flow through the page surfaces: from `/stock`, open an
  ingredient's page through the row's name link; record a new minimum from the
  form; back on `/stock`, the badge and the below-minimum count follow the new
  minimum; a refused (negative) minimum shows the endpoint's refusal and
  changes nothing. Verify: observable end-to-end through the page surfaces,
  not only the API — including in a real browser at 360 px.

## Workflow follow-up

- Archive the change after the project's review requirements are satisfied (PR
  review, constitution Principle V).
- Verify the archived result.