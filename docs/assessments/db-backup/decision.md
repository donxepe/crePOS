# Decision: Build In-Platform Database Backups (Option B)

- **Slug**: db-backup
- **Decided**: 2026-11-10
- **Verdict**: go
- **Artifacts reviewed**: intake.md + research.md + problem.md + concept.md (all present; decision consistent with all four)

## Scorecard

| Criterion | Rating | Justification |
|-----------|--------|---------------|
| Problem validity | strong | Entire operational/financial memory sits in one file on one disk with **zero recovery points implemented today** (baseline 0%); loss would be total and unrecoverable — problem.md, research.md "Data & Constraints" |
| Evidence strength | adequate | Repo-internal facts are high-confidence and cited (docs/backup.md, plan/research/data-model artifacts, stdlib capability); demand is n=1 but an *observed* escalation signal, not hearsay; no decision-critical claim rests on assumption — research.md overall "medium" |
| Value vs. inaction | strong | Inaction = growing total-loss exposure with every service day, and even the cheapest adequate answer (Option A) is a small build — solving clearly beats doing nothing — problem.md "Cost of Inaction" |
| Feasibility / appetite | adequate | Option B is small–medium with a credible path built from existing artifacts (external runbook design absorbed, stdlib snapshot API, INV-1 restore check); uncertainty honestly noted that the main feature is not yet implemented, so this sequences as its follow-up — concept.md Option B |
| Strategic fit | strong | Directly answers the owner's explicit ask, aligns with the constitution's self-contained-platform and maintainability stance, and adds no capability outside the single-business scope — intake.md; crePOS Constitution v1.0.0 |
| Risk posture | adequate | Major risk (fate coupling: dead app stops backups silently) is identified, reasoned for this specific single-kitchen context, and carried as a documented v1 tradeoff with a pre-scoped upgrade to Option C; status-storage chicken-and-egg and productization creep are bounded as rabbit holes — research.md "Evidence Against"; concept.md. Not `strong` because the watchdog gap is accepted, not mitigated, at v1 |

## Verdict & Rationale

**GO.** All gate requirements hold: problem validity strong, evidence strength adequate (never weak/unknown), and a shaped recommended option exists. The scorecard's two non-`strong` ratings are understood rather than gaps: evidence is bounded by the one-stakeholder context that an internal tool inherently has, and risk posture reflects a *deliberately accepted* tradeoff — fate coupling — with its failure mode (operator doesn't notice app downtime) named as an assumption to validate during specification. If that validation fails, concept.md already scopes the upgrade path to Option C as a small delta rather than a restart. No other option meets the discriminating goals (G2/G4 visibility and no-procedure-to-remember); A was rejected not on safety grounds but because it leaves the owner's actual ask unmet.

## If go — Handoff to `/speckit.specify`

- **Problem**: The kitchen's single-file database has no recovery point and no visible backup status; the operator needs backups that happen without a separate remembered procedure and whose state is answerable from normal working context.
- **Chosen approach**: Option B — the application itself schedules consistent snapshots, verifies each copy, keeps local copies plus one fixed offsite target, and surfaces "last good backup" + expected-next-run with failure flags on the normal dashboard; restore remains a documented manual procedure using the reconciliation check (INV-1) already specified for the main feature.
- **In scope**: in-app scheduling; snapshot + verification; local retention/pruning; one fixed offsite destination (not user-managed); status visibility incl. missed-run flag while the app is live; documented restore runbook.
- **Out of scope** (inherited from concept.md): guided/restore UI, independent staleness watchdog, configurable or multiple destinations, push notifications, role split beyond the main spec's single-role model, multi-app backup, geo-DR.
- **Success metrics** (baselines all zero — nothing exists yet): 100% of days with a consistent backup within RPO; ≥ 1 successful restore drill per quarter ending operation < 15 min; operator can answer last-good-backup without server access (qualitative); every missed run in a live app observable via the flag.
- **Carried-forward open questions** (resolve during specify/clarify):
  - Status-storage mechanism: keep backup state robustly independent of the database it describes — deliberately simple design required.
  - Where the offsite sync executes: in-app step vs. one fixed host-side line (concept allows either; pick in plan).
  - Default cadence for v1 of this feature: documented RPO is 24 h with a 1 h option — choose and state.
  - Access control for viewing/triggering backup status given the no-role-split assumption.
  - **Reconfirm**: fate-coupling acceptance (assumption 1). If operator-attention substitution fails, reopen Option C before implementation starts.
