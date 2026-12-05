# Concept: Backups for the Kitchen Database

- **Slug**: db-backup
- **Created**: 2026-11-10
- **Recommended option**: B — smallest in-platform backup with fixed offsite copy

## Options

### Option A — Do nothing in-app; implement the existing external runbook
- **Sketch**: Ship `docs/backup.md` exactly as written: a small host-side script on the
  Proxmox LXC that snapshots, verifies, prunes, and rsyncs copies to the second
  tailnet machine on a timer. The platform stays untouched; operators learn backup
  status by checking a one-line log if they ever think about it. Data protection
  is complete from day one; the "built into the platform" ask is not met.
- **Appetite**: small (days of scripting + cron setup, independent of app build).
- **Trade-offs**: Wins — total independence from app fate (the research's strongest
  counterargument to in-app backups is resolved by design), cheapest route to 100%
  backup coverage and restore drills. Sacrifices — goal G2 (answer "last good
  backup" without a server) and G4 (no procedure anyone has to remember separately
  from the app). The stated owner preference for an in-platform capability goes
  unaddressed, which likely means this work is requested again later.
- **Rabbit holes**: effectively none — that is part of why it is the safe answer;
  the only risk is a future visibility request reopening the decision with more
  complexity attached to a running system.

### Option B — Smallest in-platform backup (recommended)
- **Sketch**: The application itself takes care of copies: on a fixed schedule it
  snapshots, verifies each copy's consistency, keeps them locally, pushes one
  fixed offsite copy (same single tailnet target as today — the destination is
  configured once, not managed in the app), and records enough state for the
  normal dashboard to answer "last good backup" with a visible flag when a run is
  missing or failing. Restores stay a documented manual procedure using the
  reconciliation check the main feature already specifies; nothing about backups
  lives outside the platform except that one fixed offsite sync line.
- **Appetite**: small–medium (days of feature work *once the codebase exists* —
  uncertainty noted plainly: the main feature is not yet implemented, so this is
  budgeted against a follow-up feature, not a greenfield today).
- **Trade-offs**: Wins — G1 fully (consistent copies within RPO incl. offsite),
  G2 in steady state (status visible where operators already look; missed runs
  inside a live app show as flags), G3 (documented manual restore + built-in
  consistency check meet the <15 min target), G4 (no separate host procedure to
  remember). Sacrifices — fate coupling: if the process is dead or wedged, so is
  backup, with no independent watcher; accepted here on the grounds that this
  tool's users notice app downtime immediately because every service depends on
  it (recorded as an assumption to validate, not a solved problem).
- **Rabbit holes**: (1) anything beyond "one fixed offsite destination" — adding
  configurable destinations makes this a backup product (non-goal); (2) a restore
  button, which drags in destination handling and confirmation flows; (3) the
  chicken-and-egg of storing backup *status* inside the very database being
  backed up — needs a deliberately dumb workaround, or status degrades silently;
  (4) notifications beyond a visible flag.

### Option C — In-platform plus independent safety net
- **Sketch**: Everything in B, plus something outside the app process whose only
  job is to say "there is no good backup within RPO" (a small host check or an
  existing monitoring hook), and a guided restore flow that walks through the
  manual procedure with built-in verification. The silent-failure risk of B is
  retired instead of accepted.
- **Appetite**: medium (weeks) — the safety net re-introduces, in miniature, some
  of the external componentry Option A had wholesale.
- **Trade-offs**: Wins — all four goals fully including missed-schedule detection
  while the app is down; closest to a defensible production posture. Sacrifices —
  scope on an unimplemented v1: two work streams (app feature + host safety net)
  for one operator who can watch the dashboard, and it delays the core kitchen
  feature's own backup story behind a bigger build.
- **Rabbit holes**: choosing and maintaining the external watcher; drift between
  watcher expectations and app behavior on every release; temptation to general-
  ize the restore UI into a mini recovery console.

## Recommendation

**Option B.** The problem's metrics split cleanly: data-safety metrics (coverage,
restore drill) are met by A and B alike, so they don't discriminate; the
discriminating goals are G2/G4 — visibility and "no procedure to remember" —
which only an in-platform capability meets, and which is what the owner actually
asked for. B is the smallest thing that meets the full goal list: the visible
flag plus a displayed "expected next run" covers missed runs inside a live app,
and the residual risk (dead process stops backups silently) is accepted with
explicit reasoning appropriate to a single-kitchen tool whose users notice app
outages immediately — flagged as an assumption in /speckit.assess.decide and
specification rather than bought out with C's extra component now. If either
assumption fails validation, the upgrade path to C is already scoped and small.

## Out of Scope (for the recommended option)

- Restore UI / guided restore flows — documented manual procedure only
  (Option C territory).
- Independent staleness watchdog or any out-of-app monitoring component —
  accepted fate-coupling tradeoff, revisit if assumption below fails.
- Configurable or multiple backup destinations — one fixed offsite target; this
  is not a backup product (inherited non-goal).
- Push notifications — dashboard flag only.
- Role-based access for backup actions beyond the main spec's single-role model
  (open question, deferred to specification).
- Geographic DR, multi-app/multi-machine backup, performance work (inherited
  non-goals).

## Assumptions to Validate

- Operator attention substitutes for independent monitoring: app downtime is
  noticed fast enough that backup gaps caused by a dead process never age beyond
  tolerance unobserved.
- One fixed offsite target on the tailnet satisfies protection needs for v1 of
  this capability (i.e., local + one remote copy is the bar; object storage not
  required).
- Storing minimal backup status alongside (but robustly independent of) the data
  it describes is workable without corrupting either — specification must choose
  a deliberately simple mechanism.
- Scheduled in-app work at this scale needs no new infrastructure or dependency
  to be trustworthy (validates that B stays "small–medium").
- A single operator's visibility needs are fully met by a dashboard flag plus
  expected-next-run display; no push channel is wanted.
