# Proposal

## Why

The theme-critique fix pass (findings F1–F5) shipped a render-side display
language — kitchen-word enums, minute-precision zone-named timestamps,
`<time datetime>` machine hooks, browser-side local-time hydration — but that
behavior is pinned only by tests: the living spec never owned page rendering,
and the frozen Spec Kit history (`specs/003-*`, `specs/007-*`) describes the
old renders and may never be revised. The next feature, or the deferred
identity pass, would re-derive the language or silently regress it. The
remaining P2 copy items (a heading skip on stock, a placeholder that
contradicts the shipped backup feature, `item(s)` pluralization, em-dash-dense
intros) are the same family: staff-screen copy and structure.

## What Changes

- Introduce the `ui-display-language` capability: staff screens render stored
  timestamps and enums in kitchen language while keeping machine hooks and API
  formats raw, and server-computed figures stay verbatim.
- Complete the staff-screen copy family: fix the stock page heading skip;
  replace the dashboard backup-status placeholder with the shipped backup
  feature's true state; fix the "item(s)" pluralization; trim rendered
  em-dash density in the intro copy of recipes, production, stock and
  ingredient pages.
- No breaking changes: JSON API envelopes, stored values, form payload keys and
  the frozen contracts are untouched. The F1–F5 work already shipped is the
  implementation of the new requirements; this change formalizes it and
  finishes the copy family.

## Capabilities

### New Capabilities

- `ui-display-language`: the render-side language of staff screens — how
  stored times and enums reach a cook's eyes, which machine hooks stay raw,
  and the boundary that keeps figures verbatim.

### Modified Capabilities

- None. No living requirement changes: the API-level behavior pinned by
  `order-lifecycle`, `order-modifiers`, `dish-categories`,
  `ingredient-minimum` and `ingredient-prices` is untouched.