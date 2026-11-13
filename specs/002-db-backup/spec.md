# Feature Specification: In-Platform Database Backups

**Feature Branch**: `002-db-backup`

**Created**: 2026-11-10

**Status**: Draft

**Input**: `/speckit.specify` invoked with no text as the GO handoff directed;
feature description taken from the assessment record
`.specify/assessments/db-backup/decision.md` (verdict: go, option B), grounded
in `intake.md`, `research.md`, `problem.md`, and `concept.md` in the same
directory. Original owner ask: "database backing up should be built into the
platform".

## Clarifications

### Session 2026-11-10

- Q: For v1, do you accept that backups stop whenever the application itself is
  down, with no independent watcher noticing the gap? (reconfirmation of
  decision.md assumption 1) → **A: Yes.** Fate coupling is accepted for v1 and
  Option B stays the chosen design. The acceptance carries a formal
  re-evaluation trigger: if a production missed/failed run is first discovered
  through the dashboard flag rather than by the operator noticing app downtime,
  the independent-watchdog option (`concept.md` Option C) MUST be reopened.
  Naming note: the answer label used here was this clarification's third choice,
  not `concept.md` Option C, which was **not** selected.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Backups Happen Without Anyone Running Them (Priority: P1)

Backups stop being a procedure and become a fact: on a fixed schedule the
kitchen data is copied, every copy is checked for internal consistency before it
counts, copies are kept locally with one fixed offsite destination, and outdated
copies are retired automatically. Nobody schedules or executes anything.

**Why this priority**: This is the entire protection value — goals G1 (a
recovery point within RPO at all times) and G4 (no procedure to remember).
Without it the other stories have nothing to display or restore.

**Independent Test**: Let the system run through two full backup cycles with no
operator action; verify a consistent copy exists for each cycle, each is marked
verified, local and offsite copies both exist, and older copies were retired per
the retention rule without ever removing the newest good one.

**Acceptance Scenarios**:

1. **Given** a configured schedule, **When** a scheduled occurrence arrives with
   nothing else to do, **Then** a copy of all kitchen data is created, checked
   for internal consistency, and recorded as a good backup at its completion
   time — no operator action at any point.
2. **Given** a copy that fails its consistency check, **When** the cycle ends,
   **Then** it is never presented or counted as a good backup, the miss is
   recorded with a reason, and the next occurrence runs normally.
3. **Given** an offsite destination that cannot be reached during a run,
   **When** the operator checks status afterward, **Then** the local copy still
   counts as good for that cycle, but the system clearly shows the offsite copy
   is behind rather than current.

---

### User Story 2 - Any Operator Can See Backup State (Priority: P2)

The normal dashboard answers "when was the last good backup?" and shows when the
next one is due, with a visible flag whenever a scheduled run failed or was
missed and a known reason where there is one. No server access, no log hunting.

**Why this priority**: Goal G2 — the research found operators currently have
zero visibility; this turns silent failure into visible state. It also depends
only on Story 1's recorded outcomes, so it layers cleanly.

**Independent Test**: Force one failed backup cycle and one skipped cycle (e.g.,
service interruption); return to normal service and verify the dashboard shows
the last good time, both problem cycles flagged with reasons, and a healthy
state after recovery — all from the ordinary dashboard screen.

**Acceptance Scenarios**:

1. **Given** normal operation, **When** any logged-in operator opens the usual
   dashboard, **Then** they see the last good backup time and the expected next
   run without leaving that screen or using a server.
2. **Given** a failed or missed cycle, **When** the system is running again and
   an operator views the dashboard, **Then** the gap is flagged as distinct from
   healthy, with the reason where one is known, until a good backup occurs.

---

### User Story 3 - Restore Proves Itself (Priority: P3)

After any loss, a documented procedure brings the latest good backup back into
service — starting from the offsite copy if local storage was affected — and a
built-in consistency check confirms the restored data is internally sound before
normal operation resumes.

**Why this priority**: Goals G3 and the RTO metric; a backup that cannot be
restored with confidence does not meet the problem's bar. It ranks P3 only
because it consumes Stories 1–2 as prerequisites, not because its value is lower.

**Independent Test**: Perform a restore drill from the offsite copy on a scratch
setup: stop service, restore, run the built-in consistency check, resume —
total time under 15 minutes and the check passing.

**Acceptance Scenarios**:

1. **Given** a current offsite copy, **When** an operator follows the documented
   restore procedure after a loss of the live data, **Then** operation resumes
   from the restored backup in under 15 minutes with the consistency check
   passing before service is declared back.
2. **Given** a restored copy whose consistency check fails, **When** the check
   reports mismatch, **Then** the procedure directs the operator to the
   previous good backup rather than proceeding with corrupt data.

---

### Edge Cases

- Service interruption: while the application is down, scheduled copies cannot
  run (accepted tradeoff, reconfirmed 2026-11-10 per Clarifications). On
  recovery, the next cycle runs promptly and the gap period is visible as a
  missed-run flag; no copy is silently skipped from history. Re-evaluation
  trigger: if any production missed/failed run is first discovered through this
  flag rather than the operator noticing app downtime, the option-C decision
  (independent staleness watchdog) MUST be reopened before further such
  incidents are allowed to repeat.
- Corrupt or failed copy: never becomes "the last good backup"; prior and later
  good copies remain usable; failure reasons are retained for review.
- Offsite lag: local protection may be current while offsite is behind (or vice
  versa); status distinguishes the two, and a later successful sync clears the
  lag without losing local history.
- Retention safety: pruning of old copies can never delete the most recent good
  backup or the latest offsite copy.
- Growth over years: at documented business scale (hundreds of ingredients,
  thousands of monthly entries), each scheduled cycle completes comfortably
  within its time slot with headroom to spare.
- History integrity: backup records survive application updates and rebuilds;
  losing the kitchen data file itself must not make backup history unreadable.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The system MUST create a complete, internally consistent copy of
  all kitchen data on a fixed schedule with no operator action; every scheduled
  occurrence MUST end as either a recorded good backup or a recorded
  failed/missed run with a reason.
- **FR-002**: Every copy MUST pass an internal consistency check before being
  treated or displayed as a good backup; unchecked copies are never counted.
- **FR-003**: The system MUST keep local copies according to the documented
  retention rule AND maintain one fixed offsite **destination** holding a mirror
  of the pruned local set — so the previous good backup is recoverable offsite;
  pruning MUST never remove the most recent good backup or the newest offsite
  copy.
- **FR-004**: The normal dashboard MUST show, without any server access: last
  good backup time, expected next run, and a distinct flag with known reason
  when a scheduled run failed or was missed.
- **FR-005**: Dashboard state MUST distinguish "local copy current" from
  "fully protected (local + offsite current)" whenever the offsite copy is
  behind, unreachable, or stale.
- **FR-006**: A documented restore procedure MUST exist that returns the latest
  good backup to service — from the offsite copy when local storage is affected
  — including a consistency check that must pass before operation resumes; the
  drill MUST complete within 15 minutes at documented scale.
- **FR-007**: Backup records and copies MUST remain intact and readable across
  application updates, rebuilds, and loss of the live data file itself.
- **FR-008**: The backup cadence MUST be chosen once at setup from the two
  documented options (daily or hourly) and applied thereafter automatically;
  changing it is a deliberate operator action, not an automatic one.

### Key Entities *(include if feature involves data)*

- **Backup Copy**: one consistent snapshot of all kitchen data at a moment in
  time; attributes include creation time, location (local or offsite), passed
  consistency check result, and enough identity to restore from it.
- **Scheduled Run**: one occurrence of the backup schedule; attributes include
  planned time, outcome (good / failed / missed), reason when not good, and a
  link to the Backup Copy it produced (absent for missed runs).
- **Offsite Sync State**: how current the offsite copy is relative to the newest
  local copy — current, behind, or unreachable; drives FR-005's dashboard
  distinction.
- **Backup Configuration**: setup-time choices: cadence (daily/hourly), the one
  fixed offsite destination, and retention rule; changes are deliberate operator
  actions.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In steady state, 100% of days contain at least one verified good
  backup within the configured RPO, with local protection current every day and
  offsite current on all but documented lag cases (baseline: 0 — nothing exists).
- **SC-002**: At least one successful restore drill per quarter completes from
  the offsite copy in under 15 minutes with the consistency check passing
  (baseline: 0 drills ever performed).
- **SC-003**: Any operator answers "when was the last good backup?" from the
  ordinary dashboard screen in under 30 seconds, with no server access or manual
  steps (baseline: not answerable without server access — qualitative).
- **SC-004**: Every failed or missed run while the system is live is visible as
  a flagged state within one day of its occurrence, before the next business
  decision that depends on backup freshness (baseline: no detection exists).

## Assumptions

- Accepted fate coupling (decision assumption 1, reconfirmed 2026-11-10 — see
  Clarifications): if the application itself is down, backups stop with it;
  operator attention to app downtime substitutes for an independent watcher at
  v1, under the formal re-evaluation trigger defined in Edge Cases ("Service
  interruption").
- One fixed offsite destination on the tailnet satisfies v1 protection; object
  storage or additional destinations are not required (decision assumption 2).
  That destination mirrors the pruned local set, so the previous good backup is
  reachable offsite (user story 3's fallback).
- Backup state is kept **outside** the kitchen data file, so records and copies
  stay readable when that file is lost (FR-007). The mechanism is deliberately
  simple — a state record beside the copies, described in `docs/backup.md` — and
  adds no component outside the platform beyond the one offsite sync step
  (decision assumption 3, resolved).
- Retention for v1: 7 daily + 4 weekly + 12 monthly local copies. Pruning is by
  age/count, never by size, and never removes the newest good local copy or the
  newest offsite copy (FR-003).
- Default cadence for v1: **daily (24 h)**, with hourly available at setup per
  FR-008; the documented RPO default from the assessment applies.
- All logged-in staff can view backup state; v1 has no manual "run backup now"
  action and no role split beyond the main feature spec's single-role model —
  restore is performed by an operator following the documented procedure.
- This feature backs up exactly one thing: the kitchen database created by the
  `001-dark-kitchen-management` feature. Nothing else is in scope.
