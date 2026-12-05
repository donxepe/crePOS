# Problem Definition: Unprotected Kitchen Data with No Backup Visibility

- **Slug**: db-backup
- **Created**: 2026-11-10
- **Inputs used**: intake.md + research.md (both present; all claims grounded in them)

## Problem Statement

The entire operational and financial memory of a single dark kitchen — recipes,
price history, stock records, production entries — lives in one database file on
one disk with no recovery point that exists today: the documented backup
procedure is a plan, not an implemented or observable capability. Anyone running
the kitchen cannot know whether a good copy of that data currently exists anywhere,
and a disk fault, botched update, or silently stopped process would mean permanent,
unrecoverable loss.

## Affected Users & Stakeholders

- **Users**: business owner / daily operator — bears the re-entry cost after any
  loss and today has no way to see backup status (research: staff visibility is
  "check a log file on the LXC," and nothing is implemented yet).
- **Stakeholders**: same person as funder and decision-maker — raised this idea
  immediately upon seeing the external-only design; single-stakeholder context
  (n=1) per intake.

No other users or stakeholders are supported by intake/research; inventing more
would be speculation.

## Goals

- A consistent recovery point of the database exists at all times within the
  documented RPO targets (24 h default, 1 h option) — no human step required to
  make it exist.
- Whoever runs the kitchen can answer "when was the last good backup?" without
  server access or log hunting; a missed or failing backup becomes visible
  instead of silent.
- After any loss, operation resumes within the documented RTO (< 15 min) with a
  built-in way to confirm the restored data is internally consistent (the
  reconciliation invariant already specified for the main feature supports this).
- Backup state survives app rebuilds/upgrades without anyone remembering a
  separate host-side procedure.

## Non-Goals

- Not a general-purpose backup product: one database, one business, no multi-app
  or multi-machine management.
- No geographic disaster recovery beyond the documented single offsite copy
  target; Proxmox-level box insurance (LXC snapshots) remains exactly as the
  existing plan states — supplementary, not a substitute.
- Not a performance or scalability exercise: at documented scale the data volume
  makes backup cost trivial; speed is not the problem being solved.

## Success Metrics

- Share of days with a consistent backup within RPO on file: baseline **0**
  (nothing implemented), target **100%** in steady state.
- Restore-drill completion: baseline **0** drills ever performed, target ≥ 1
  successful drill per quarter ending operation within the < 15 min RTO.
- Time for an operator to determine last-good-backup status: baseline
  **not answerable** without server access (qualitative), target answerable from
  normal working context without server access (qualitative).
- Missed/failing backup detections found by monitoring rather than at loss time:
  baseline **0** (no detection exists), target every missed run observable before
  it matters.

## Cost of Inaction

Nothing is built and the database keeps running single-file on a single disk:
zero redundancy, so one disk fault or failed migration permanently destroys
recipes, price history, and the full financial record with no recovery path.
Every service day adds more unbacked-up data, raising the loss value over time;
operators continue coping with documented inferior alternatives (unsafe manual
copies, non-quiesced LXC snapshots, or nothing); and the business discovers the
gap only at the moment of loss — the worst possible time to learn there was no
copy. (All grounded in research "Market & Context" and "Evidence Against.")

## Open Questions

- [NEEDS CLARIFICATION: Scope boundary — minimum viable capability (scheduled
  snapshots + verification + visible status) vs. also restore operations, offsite
  destination management, and notifications?]
- [NEEDS CLARIFICATION: Primary or coexisting — does the in-platform capability
  replace the host-side procedure from `docs/backup.md` or run alongside it as a
  fallback?]
- [NEEDS CLARIFICATION: Where do backup copies live for v1 of this capability —
  local volume only, with offsite target required from day one or deferred?]
- [NEEDS CLARIFICATION: How is the fate-coupling risk (backup dies silently with
  the app process) treated — accepted tradeoff, or must missed schedules be
  detectable as part of this capability?]
- [NEEDS CLARIFICATION: Access control for backup/restore actions given the main
  feature spec's no-role-split assumption?]
