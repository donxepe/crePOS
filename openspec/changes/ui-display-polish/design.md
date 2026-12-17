# Design

## Context

See proposal.md — Why. The staff screens already carry a coherent visual
world (crêpe caramel brand, lifecycle chip heat language, 44 px tap bar,
`prefers-reduced-motion` gating). This change adds presentational polish and
folds in an uncommitted lifecycle chip; neither touches behavior, API, stored
values, or payload keys. The constraint that shapes the approach is the
constitution's Definition of Done: a user-visible change needs a changelog
entry and a spec/task reference — which is exactly what this change
retroactively supplies.

## Goals / Non-Goals

**Goals:**

- Give the visual polish and the lifecycle chip a change reference, a
  changelog entry, and a task trail so they satisfy the constitution.
- Record why no spec delta is warranted, so the boundary is explicit rather
  than implicit.

**Non-Goals:**

- No behavior, API, schema, or payload change.
- No new capability or requirement — the heat-coding boundary is deferred to
  the follow-up governance rule (constitution amendment), not resolved here.
- No visual redesign: the incumbent world is preserved, not replaced.

## Decisions

- **`skip_specs: true` over a delta spec.** The chip wraps a status that
  already prints as a kitchen word (`ui-display-language` requirement 2); the
  machine hook `chip-{{ status }}` carries the stored name, satisfying that
  requirement without changing it. The CSS polish alters no observable
  behavior. Inventing a requirement to satisfy validation would violate the
  proposal instruction ("Do not invent a requirement just to satisfy
  validation"), so the change opts out of specs.
  - *Alternative considered:* modify `ui-display-language` with a delta
    adding a heat-coding requirement. Rejected for this chore because the
    heat-coding is presentational, not a behavior the living spec owns yet;
    promoting it is the follow-up governance rule's job.
- **Fold the chip into this change rather than a separate one.** The chip and
  the polish are the same family (presentational staff-screen work) and both
  were left ungoverned; one chore change closes both gaps with one changelog
  entry.
  - *Alternative considered:* a separate change for the chip. Rejected — it
    would split one presentational family across two PRs for no governance
    gain.
- **`color-mix` for hover/focus tints.** Derived tints (`color-mix(in srgb,
  var(--button-bg) 85%, black)`, focus ring at 25% opacity) keep the palette
  in one place instead of hard-coding extra hex values, so light/dark stay in
  sync from the existing tokens.

## Risks / Trade-offs

- **The heat-coding has no spec owner yet.** → The follow-up governance rule
  (constitution amendment) defines when a durable visual convention becomes a
  `ui-display-language` requirement; until then the chip is governed as
  presentational work under this chore.
- **`skip_specs` could mask a real behavior change.** → Mitigated by the
  proposal's explicit statement that no envelope, stored value, or payload key
  changes, and by the existing integration tests (updated in the working
  tree) pinning the chip's presence.
- **Retroactive formalization.** → The tasks describe steps already taken;
  the changelog entry is the durable record. No code is re-implemented here.

## Migration Plan

No deployment or rollback concern: the changes are CSS and template markup
already in the working tree, verified by the full suite (1003 tests) and
`ruff check src tests` (clean). Rollback is `git checkout` of the affected
files.