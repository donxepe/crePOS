# Tasks

## 1. Visual polish (CSS) — complete

- [x] 1.1 Add button and ghost-button hover/active states, input hover and
  focus rings via `color-mix`, a `--card-shadow` token (light/dark) applied to
  card surfaces, a constrained columnar sign-in form, generous header spacing,
  and nav-link hover in `src/app/ui/static/app.css`. Verify: the rendered
  `/signin` page at 1440×900 and 390×844 shows the polish (`.impeccable/shots/`).

## 2. Order-intake lifecycle chip — complete

- [x] 2.1 Wrap the order status in a heat-coded chip
  (`<span class="chip chip-{{ order.status }}">`) in
  `src/app/ui/templates/order_intake.html`, the word still riding with the hue.
  Verify: the template renders the chip and the integration tests pin it.
- [x] 2.2 Update `tests/integration/test_order_intake_ui.py` and
  `tests/integration/test_shared_catalog_e2e.py` for the chip. Verify: the
  full suite passes (1003 tests) and `ruff check src tests` is clean.

## 3. Governance record — outstanding

- [x] 3.1 Add the changelog entry both surfaces owe
  (`docs/changelog.md`, constitution Definition of Done): one entry naming the
  visual polish and the order-intake lifecycle chip. Verify: the entry reads as
  a user-visible change and names both.
- [x] 3.2 Re-run the full suite and `ruff check src tests` after the changelog
  entry. Verify: green (no code changed since 2.2, so this confirms the
  tree is still clean).

## Workflow follow-up

- Archive the change after the project's review requirements are satisfied
  (`openspec archive ui-display-polish`).
- Follow-up (separate, user-chosen): amend the constitution/config with a
  governance rule defining when a durable visual convention becomes a
  `ui-display-language` requirement versus a presentational chore
  (`skip_specs`).
