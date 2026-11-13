# Idea Research: Database Backup as Platform Feature

- **Slug**: db-backup
- **Created**: 2026-11-10
- **Evidence confidence (overall)**: medium — repo-internal facts are high-confidence and cited; demand evidence is a single stakeholder's stated preference; external prior art is deliberately thin because this is an internal tool, not a product.

## Users & Demand

- The sole "user" is the business owner/operator of one dark kitchen; there is no
  third-party demand surface to measure for an internal tool. — [source:
  specs/001-dark-kitchen-management/spec.md, Assumptions ("single dark-kitchen
  location", "~10 staff accounts")] (confidence: high)
- Observed behavior, not just stated want: the owner read the standalone backup
  plan and immediately asked for the capability to move into the platform within
  the same working session — an active reaction to a concrete artifact, not a
  passive wish. n=1, but it is a repeated signal (first asked for a backup
  *plan*, then escalated to a built-in *feature*). — [source: this session's
  conversation history] (confidence: medium)
- Staff (the daily operators) currently have no visibility into backup status at
  all under the documented external-cron design; the alerting path is "check a
  log file on the LXC." — [source: docs/backup.md, "Verification"] (confidence:
  high)

## Prior Art

- **Direct internal prior art**: `docs/backup.md` (2026-11-10) is a complete
  external-ops backup design for this exact database — online `.backup`,
  retention, verification, offsite rsync, restore procedure. A platform feature
  would absorb most of that content; it should not be authored twice. — [source:
  docs/backup.md] (confidence: high)
- **Architecture precedent inside the project**: the main feature plan already
  fixes the two facts any in-app backup inherits — one process, one SQLite file
  at `/data/kitchen.db`, WAL mode. Consequence by inference from those cited
  premises: an in-process scheduler dies with the app, and every backup write is
  a second writer on the same database file (SQLite handles concurrent writers
  via locking, but backup frequency must be low to avoid write contention). —
  [source: specs/001-dark-kitchen-management/research.md R2/R5; plan.md
  Technical Context] (confidence: high for premises; inference medium-high)
- **Built-in post-restore verification already exists**: the reconciliation
  invariant INV-1 (balance == Σ movements) and its contract test give a
  platform-level restore check for free — an argument that "built into the
  platform" buys real value, not just a UI button. — [source:
  specs/001-dark-kitchen-management/data-model.md, invariants table]
  (confidence: high)
- **Capability exists in stdlib**: Python's `sqlite3` module exposes the online
  backup API (`Connection.backup`) since 3.7; no new dependency is needed for the
  core snapshot step. — [source: docs.python.org/3/library/sqlite3.html, cited
  from knowledge of stable stdlib documentation; not fetched] (confidence: high)

## Market & Context

- Alternatives the owner copes with today: (a) manual file copies — unsafe under
  WAL per the documented rule ("NEVER plain-copy while live"); (b) Proxmox LXC
  snapshots — filesystem-level, no SQLite quiesce, explicitly "not a consistent
  backup"; (c) nothing. All three are inferior to either candidate design; the
  choice is external-cron vs in-app, not build-vs-die. — [source:
  docs/backup.md, method rules + "What this plan does NOT rely on"] (confidence:
  high)
- Cost of doing nothing at all: the single-file design means zero redundancy on
  one disk; a disk fault or botched migration loses recipes, price history, and
  full financial records with no recovery path. — [source: docs/backup.md,
  "What we are protecting"; plan.md Storage] (confidence: high)
- Deployment context constrains destinations: tailnet-only exposure and one LXC
  on Proxmox; offsite options are a second tailnet machine or object storage, no
  other realistic targets. — [source: owner statements this session;
  docs/backup.md, Offsite] (confidence: high)

## Data & Constraints

- Volume makes any frequency cheap: bounded single-location scale (<200
  ingredients, <100 recipes, ~1k production entries/month) implies a tens-of-MB
  database even after years — hourly backups cost negligible storage. — [source:
  specs/001-dark-kitchen-management/research.md R8] (confidence: high)
- RPO/RTO targets already set and achievable by either design: default 24 h (1 h
  option), RTO < 15 min. — [source: docs/backup.md, Targets] (confidence: high)
- Single-writer contention constraint: backup jobs must remain infrequent
  relative to production entries; the documented cadence (hourly max) satisfies
  this at current volume. — [source: research.md R2 inference above] (confidence:
  medium-high)
- Compliance: no regulatory retention or PII constraint identified for food-cost
  data; staff accounts contain names/logins only. [ASSUMPTION — none known]
  (confidence: low-stakes, unverified)

## Evidence Against the Idea

- **Fate coupling is the strongest counterargument**: an in-app backup shares the
  app's failure domain — a crashed or stuck process silently stops backups, and a
  buggy release can break the app and its backups in one change. The existing
  plan deliberately runs backups *outside* the container for exactly this reason;
  the feature must accept this tradeoff or add an independent watchdog (which is
  extra scope). — [source: docs/backup.md, "Backups run outside the app
  container"; inference from cited single-process architecture] (confidence: high)
- **Marginal safety value over the external script may be small**: a ~30-line
  host script + cron already meets every documented RPO/RTO target today; what an
  in-app feature adds is convenience and visibility, not additional data
  protection by itself. — [source: docs/backup.md (already complete design);
  inference] (confidence: medium-high)
- **Scope pressure on a v1**: "built into the platform" can expand from
  "schedule + snapshot + verify" into destination management, restore UI,
  notifications, and role-gating — each item individually defensible, together a
  second feature area on top of an unimplemented v1 (the main feature has no code
  yet). — [source: specs/001-dark-kitchen-management/spec.md scope; repo state]
  (confidence: medium)
- **Visibility may be satisfiable cheaply**: one operator checking a one-line
  per-run log covers the real monitoring need at n=1; a status UI has limited
  additional value for a single consumer. — [ASSUMPTION from docs/backup.md
  verification design] (confidence: medium)

## Gaps & Open Questions

- [NEEDS CLARIFICATION: Scope boundary — minimum viable in-app backup (scheduler +
  snapshot + verification + status log inside the app) vs. also restore UI,
  offsite destination management, and notifications?]
- [NEEDS CLARIFICATION: Does the platform feature replace `docs/backup.md`'s
  external-cron design or coexist with it (e.g., in-app primary, host-cron
  fallback)?]
- [NEEDS CLARIFICATION: Where do backup copies live — a bind-mounted volume inside
  the container's reach, and is an offsite target required for v1 of this feature
  or deferred?]
- [NEEDS CLARIFICATION: How should fate coupling be handled — accepted tradeoff,
  or does "built into the platform" include something that detects a missed
  schedule (stale-backup alarm)?]
- [NEEDS CLARIFICATION: Access control for backup/restore actions given the main
  spec's no-role-split assumption?]

## Sources

- `docs/backup.md` (repo file, this project — external-ops backup plan, 2026-11-10)
- `specs/001-dark-kitchen-management/spec.md` (repo file — scope & assumptions)
- `specs/001-dark-kitchen-management/research.md` R2/R5/R8 (repo file — storage,
  mutation path, scale decisions)
- `specs/001-dark-kitchen-management/data-model.md` (repo file — INV-1
  reconciliation invariant)
- `specs/001-dark-kitchen-management/plan.md` (repo file — single process/file,
  WAL, deployment constraints)
- docs.python.org/3/library/sqlite3.html (host: docs.python.org; not fetched —
  cited from knowledge of stable stdlib documentation; high confidence)
- Session conversation history 2026-11-10 (owner statements on Proxmox/tailnet
  deployment and backup intent)
