# crePOS Constitution

## Core Principles

### I. Code Quality: Clarity and Simplicity
Code is read far more often than it is written; clarity wins ties. Every change
MUST favor boring, proven designs over cleverness, and complexity beyond what
the problem requires MUST be justified in the spec or PR review (YAGNI applies).
No dead code: any symbol, config flag, or alias a change makes obsolete MUST be
deleted in the same change — no shims or deprecated re-exports. Errors MUST be
handled explicitly at module boundaries; silently swallowing or masking failures
is forbidden.

### II. Test-First (NON-NEGOTIABLE)
TDD is mandatory for new behavior: a failing test MUST exist before its
implementation lands, and the red → green → refactor cycle is enforced. Tests
MUST assert externally observable behavior (inputs/outputs/state), not
implementation details such as call order or private state, so refactors can
proceed without rewriting tests. Every bug fix MUST include a regression test
that fails against the pre-fix code; if no existing test covers the path, one is
added in the same change.

### III. Meaningful Integration Coverage
Unit tests alone do not prove boundary behavior. Integration tests are required
for: new library or service contracts, any contract/schema change, inter-
component communication, and shared data formats. At least one end-to-end flow
MUST be exercised per feature before merge. All tests MUST be deterministic and
isolated: no ordering dependencies, no real external network by default (use
local test doubles or fixtures), and every test MUST be safe to run in the full
suite.

An end-to-end exercise MUST run through the surface its user would use: every
step of the flow MUST be performable from that surface, or the change MUST
explicitly flag the steps that have no path through it. A test setup that
creates its prerequisites over a path the surface lacks (an API no screen
exposes) proves the surface works only given its data, not that the user can
reach that data, and does not satisfy this principle.

### IV. Maintainability: Built for Six Months From Now
Each module MUST have a single clear purpose and be independently testable;
organizational-only abstractions (layers that exist only to partition code) are
forbidden. Public API changes MUST migrate every call site in the same change
(clean cutover) and update documentation alongside the code — no partial
rollouts or lingering compatibility paths. Refactors MUST not change behavior:
the existing suite passes unchanged on a refactor-only change, and behavior
changes SHOULD be kept in separate changes from pure refactors.

### V. Quality Gates
Nothing merges with failing tests, lint failures, or unreviewed constitution
violations — CI gates are mandatory for every merge. Every PR review MUST check
the diff against this constitution explicitly; a violation MUST block merge
unless the spec documents a justified exception that has been approved. A change
is done only when its behavior is implemented, tested per Principles II–III, and
its user-visible effects are reflected in docs/changelog (Definition of Done).

## Quality Standards

- Public symbols MUST be named descriptively; established naming conventions MUST
  be applied consistently across the codebase — a convention exists the moment it
  is used twice.
- Startup-time configuration or environment errors MUST fail fast with an action-
  able message (what failed, where, how to fix), not surface later at request time.
- Adding a new dependency requires documented justification in review (why an
  existing dependency or standard library does not suffice) and pinned versioning.
- Logging for user-facing failures MUST include enough context (request/operation
  identifier, failing input class) to diagnose without local reproduction.

### Tooling & Environment (mise)

- The Python version MUST be pinned in `mise.toml`; ad-hoc system Python, pyenv, and
  asdf are not permitted for this project. Rationale: one pinned interpreter makes
  "works on my machine" failures and CI drift detectable.
- The virtual environment MUST be created and activated through mise (e.g.
  `mise run venv`, or `uv venv` invoked via a mise task) and live at the repo root as
  `.venv`. Creating it by hand with `python -m venv` is forbidden.
- CI and local development MUST use the same mise-pinned Python and the same venv
  path; any divergence is a defect and MUST be fixed rather than documented.
- A deviation from mise MUST be justified in writing in the governing spec before
  implementation starts, per the relaxation rule in Development Workflow & Review.

## Development Workflow & Review

- All changes land through pull requests with a spec or task reference; direct
  pushes to the main branch are not permitted.
- Every PR requires at least one human review plus passing CI (tests + lint).
  Reviewers MUST verify constitution compliance as an explicit checklist item,
  not an afterthought.
- Specs and plans MUST state which principles they exercise or relax; a relaxed
  principle needs written justification in the spec before implementation starts.
- A proposal's premise that a capability is "already specified and implemented"
  MUST be verified from the user's vantage point, not the API's: behavior that
  exists only through a path the user's surface cannot reach is not implemented
  for the user, and the change MUST own growing that path or explicitly scope
  it out as a flagged gap.
- User-visible changes require documentation updates and a changelog entry in the
  same change.

### Visual and Presentational Changes

A change that alters only the visual treatment of behavior the system already
has — hover and focus states, elevation, spacing, color tints, a chip or badge
wrapper around content a requirement already names — is a presentational chore.
It lands as a change declaring `skip_specs: true` in its `.openspec.yaml`: no
spec delta, because no observable behavior changes. The governing test is
whether the change alters what the system *does* (an API envelope, a stored
value, a form payload key, a state transition, a printed figure) or only how it
*looks* while doing the same thing.

A change that establishes a visual convention future work must preserve or
extend — a heat-coding system that becomes a behavioral contract, a brand mark
that becomes load-bearing, a layout that becomes an accessibility requirement —
is a durable visual convention. It modifies `ui-display-language`, or
introduces a new visual capability, via a delta spec; a chore that incidentally
touches such a convention MUST note the boundary in its design.md so the
promotion is not lost.

A presentational chore MUST NOT invent a requirement to satisfy validation, and
a durable convention MUST NOT be downgraded to a chore to avoid a delta.

## Governance

This constitution supersedes all other development practices, defaults, and
ad-hoc conventions in specs, plans, and task lists. Conflicts are resolved in
favor of this document.

**Amendment procedure**: amendments modify this file only; they record a
semantic version bump — MAJOR for principle removal or backward-incompatible
redefinition, MINOR for new principles/sections or materially expanded guidance,
PATCH for clarifications and wording fixes — plus the amended date below and a
Sync Impact Report noting what changed.

**Compliance review**: spec, plan, and task generation MUST reference this
constitution; PRs are reviewed against it per Principle V. Complexity that
deviates from a principle MUST carry explicit justification in the governing
spec.

**Version**: 1.3.0 | **Ratified**: 2026-11-10 | **Last Amended**: 2026-12-17

## Sync Impact Report — 1.3.0 (2026-12-17)

- Added "Visual and Presentational Changes" subsection under Development
  Workflow & Review: classifies a presentational chore (`skip_specs: true`)
  versus a durable visual convention (delta spec), with the does-vs-looks test.
- Version bump 1.2.0 → 1.3.0 (MINOR: new guidance section). No principle
  removed or redefined; no backward-incompatible change.
- Precedent: `openspec/changes/ui-display-polish` — the order-intake lifecycle
  chip folded into a `skip_specs` chore because it wrapped an already-spec'd
  status word without changing `ui-display-language` requirement 2; promoting
  the heat-coding to a requirement would need a delta spec.
