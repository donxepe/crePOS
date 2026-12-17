# Proposal

## Why

The staff screens shipped a coherent visual world — the crêpe caramel brand,
the lifecycle chip heat language, the 44 px tap bar — but two things were
left ungoverned. A visual polish pass (button hover/active states, card
elevation, input focus rings, sign-in form rhythm, header spacing, nav
hover) landed directly in `app.css` with no change reference, no changelog
entry, and no spec/task trail — a constitution gap (Principle V: user-visible
changes need a changelog entry and a spec/task reference). Separately, the
order-intake screen gained a lifecycle heat-coded chip whose presentation was
never pinned by any spec. Both are presentational: neither alters a behavior,
an API envelope, a stored value, or a form payload key.

## What Changes

- Formalize the visual polish as a chore change: button/ghost hover and active
  states, a `--card-shadow` token with light/dark values applied to card
  surfaces, input hover and focus rings via `color-mix`, a constrained
  columnar sign-in form, generous header spacing, and nav-link hover.
- Fold in the order-intake lifecycle chip: the order status renders inside a
  heat-coded `<span class="chip chip-{{ status }}">` (cool while waiting, warm
  while the kitchen is on it, green when done, grey once handed off, red when
  cancelled), the word still riding with the hue per FR-019's non-colour rule.
- Add the changelog entry both surfaces owe (constitution Definition of Done).
- No spec-level behavior changes: the lifecycle state machine, the API
  envelopes, stored values, form payload keys, and the frozen contracts are
  untouched. The chip is a presentational wrapper around a status that already
  renders as a kitchen word (`ui-display-language` requirement 2 is
  satisfied, not modified). Hence `skip_specs: true`.

## Capabilities

### New Capabilities

- None. This is a presentational chore; no durable behavior is introduced.

### Modified Capabilities

- None. `ui-display-language` already owns the render-side language of staff
  screens and its requirements are satisfied as-is: the chip wraps a status
  that prints as a kitchen word, and the machine hook (`chip-{{ status }}`)
  carries the stored name. No requirement text changes. A future change that
  promotes the heat-coding to a durable requirement should modify
  `ui-display-language` via a delta — that boundary is what the follow-up
  governance rule (constitution amendment) will define.

## Impact

- `src/app/ui/static/app.css` — the polish and chip styling (already in the
  working tree).
- `src/app/ui/templates/order_intake.html` — the lifecycle chip markup
  (already in the working tree).
- `tests/integration/test_order_intake_ui.py`,
  `tests/integration/test_shared_catalog_e2e.py` — assertions updated for the
  chip (already in the working tree).
- `docs/changelog.md` — the changelog entry this change owes.
- No API, dependency, or schema impact.