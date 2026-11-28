# Research: Dark Kitchen Management

**Feature**: `specs/001-dark-kitchen-management` | **Date**: 2026-11-10

All NEEDS CLARIFICATION items from Technical Context are resolved below. Every
decision follows the constitution's simplicity-first stance (Principle I):
boring, proven technology; no abstractions without a testability or reuse need.

## R1: Language, framework, and project shape

- **Decision**: Python 3.13.18 (pinned in `mise.toml`, venv created by mise; the
  original 3.12 choice is superseded by constitution v1.1.0 *Tooling &
  Environment (mise)* — same interpreter family, deliberate pin), FastAPI, single web application combining a JSON
  API and server-rendered pages in one process. Project type: `web-service`
  with embedded UI.
- **Server process**: `uvicorn` (pinned in `requirements.txt`). FastAPI is a library,
  not a server, and the standard library has no ASGI server, so `mise run crepos serve`
  has no dependency-free way to listen. One worker process, per `002-db-backup` R1:
  more workers multiply SQLite write contention for no gain at this scale.
- **Rationale**: One language and one test suite (Principle V — one CI gate).
  FastAPI gives typed request/response validation (Pydantic v2) which is where
  most stock/costing input errors would surface; Jinja2 templates avoid a
  second client codebase for an internal staff tool. SC-001 (one screen <10 s)
  is met trivially by server-rendered pages at this scale.
- **Alternatives considered**:
  - Node/TypeScript + React SPA: rejected — two codebases, two test suites, no
    user-facing benefit for an internal tool (Principle I).
  - Django monolith: viable but its admin/batteries-included model pulls in
    features we will not use; FastAPI keeps the surface small.
  - Ruby on Rails: rejected — Python is the environment's established language
    and eases later scripting/automation work.

## R2: Storage

- **Decision**: SQLite (single file), WAL mode, accessed via SQLAlchemy 2.x
  ORM. No other services.
- **Rationale**: Single-location business with <10 concurrent writers — SQLite
  is the simplest durable store that fits (Principle IV: six-months-from-now a
  new operator must be able to run this on one VPS with zero ops). WAL gives
  safe read/write concurrency for staff usage. One file keeps the system
  self-contained; a backup is a consistent online snapshot taken through
  SQLite's backup API (`002-db-backup`), never a raw copy of the live file.
- **Alternatives considered**: PostgreSQL — rejected; network service, backup
  tooling, and connection management are operational complexity this workload
  does not justify (no multi-server requirement in the spec).

## R3: Money and quantity representation

- **Decision**: All prices, costs, quantities, and batch sizes are integers of
  minor units — money in cents; quantities in milligrams for `kg`, millilitres
  for `L`, whole pieces for `pieces`. One full unit of measure is therefore a
  fixed divisor (`UNIT_SCALE`: kg = 1_000_000, L = 1_000, pieces = 1). Python
  `Decimal` in the service layer, integers at rest. Stated rounding policy,
  applied at every arithmetic site:
  - consumed quantities (`ProductionLine.quantity_used`, requirement
    projections) = `ceil(quantity_per_batch × plates / plates_per_batch)` in
    minor units;
  - money (`line_cost_cents`, batch cost, plate cost, waste value) =
    `round_half_up(unit_cost_cents × quantity / UNIT_SCALE)`;
  - totals sum already-rounded line values, never unrounded inputs;
  - display precision (2 dp money, 3 dp quantities) is presentation only and
    never feeds back into arithmetic.
- **Rationale**: FR-010/SC-003 demand per-plate costs that reconcile exactly
  with hand calculations; binary floats drift on division by plate counts.
  Rounding consumption *up* makes stock conservative — the deduction always
  covers the true share, so a balance can never be phantom and a batch can
  never fail at commit time over a residue nobody recorded. INV-1 stays exact
  because the movement rows store the rounded integers actually deducted.
  SC-003 is testable because the hand calculation follows the same stated rule.
- **Alternatives considered**: float64 — rejected (non-exact division, e.g.,
  10 kg ÷ 3 batches). String-decimal storage without integer backing —
  rejected (slower aggregation, same precision for no benefit).
  Round-to-nearest consumption — rejected: it can under-consume, leaving stock
  that does not exist and entries blocked by a shortfall no one recorded.

## R4: Effective-dated prices and historical costing

- **Decision**: Prices live in an append-only `ingredient_price` history
  (effective_from, unit_cost); "current price" = latest row. Stock movements
  snapshot the unit price in force at the moment of entry, so every historical
  summary recomputes from stored snapshots — never from current prices.
- **Rationale**: FR-009/FR-012 and edge case "price changes are effective-dated"
  require that earlier summaries stay stable when prices change. Snapshotting at
  entry time makes this a data-model guarantee instead of query logic, and keeps
  summary queries simple (Principle I).
- **Alternatives considered**: re-deriving historical prices from the price
  table per summary — rejected; more complex queries, easier to get subtly
  wrong across recipe versions.

## R5: Stock reconciliation invariant

- **Decision**: Each ingredient keeps a materialized balance row, updated in the
  same database transaction as its movement rows. Every stock mutation goes
  through one service path (`apply_movement`) which validates `balance + delta
  >= 0` before committing. The transaction opens with `BEGIN IMMEDIATE` and the
  engine sets a `busy_timeout` of 5 s, so a concurrent writer blocks rather
  than leaving a half-applied mutation; a busy failure rolls the whole entry
  back. A contract test recomputes balances from movement history for all
  ingredients on every integration run.
- **Rationale**: FR-005/SC-002 require exact reconciliation. A single mutation
  path is the smallest design that makes "stock can never go negative" and
  "history sums to balance" structural guarantees (Principle I: complexity must
  be justified — this one prevents financial-grade data corruption).
  `BEGIN IMMEDIATE` makes WAL's concurrent-writer locking deterministic for the
  one path that writes balances; everything else in the process is read-only.
- **Alternatives considered**: computing balances by summing movements on read
  — rejected; O(history) per page load as history grows, and it invites callers
  to bypass the update path.

## R6: Recipe versioning

- **Decision**: A recipe is an immutable stack of versions. Saving a change
  inserts a new version row (lines + plates-per-batch + selling price) and
  repoints `recipe.current_version`. Production entries store the referenced
  version id, never the live recipe. Old versions are never updated or
  deleted.
- **Rationale**: FR-007/edge case "recipe versioning" demand that past
  production keeps reporting its original quantities and cost. Append-only
  versions make this a referential fact (Principle IV: clean cutover, no
  compatibility paths).
- **Alternatives considered**: in-place edit plus separate audit table —
  rejected; two sources of truth for the same data, exactly what FR-007 forbids.

## R7: Authentication and user accounts

- **Decision**: Session-based login with a server-set cookie (`HttpOnly`,
  `SameSite=Lax`, `Secure` behind TLS) and per-staff accounts created by an
  admin seed command; every stock/production write records its user id.
  Passwords hash with stdlib `hashlib.pbkdf2_hmac` (random per-user salt); no
  hashing dependency is added, per the constitution's dependency rule.
  State-changing requests MUST carry an `Origin` matching the configured base
  URL — a mismatch is rejected `UNAUTHORIZED`, the cheap CSRF guard for cookie
  auth. Sessions expire after 12 h of inactivity. No role hierarchy in v1 (spec
  assumption), but all writes are attributed.
- **Rationale**: Spec assumes "any staff member can perform all operations" —
  the minimal compliant design is authentication plus attribution. Session
  auth is the reasonable default per spec guidance and adds no external IdP
  dependency (self-contained assumption). pbkdf2 in the standard library is
  adequate at this scale, so the dependency list stays at R1's four packages.
- **Alternatives considered**: API keys per staff member — rejected; unusable
  for a browser-based daily tool. Role split — deferred, explicitly out of scope.

## R8: Performance and scale targets

- **Decision**: Target 10 concurrent staff sessions on one machine; any page or
  endpoint < 500 ms at that load; dataset bounded by single-location volumes
  (<200 ingredients, <100 recipes, ~1k production entries/month).
- **Rationale**: SC-001's 10-second ceiling is generous for local reads; the
  real constraint is keeping summaries (FR-012) fast over a year of history,
  which at this volume is trivial with indexed SQLite queries. No caching layer
  needed (Principle I: YAGNI).
- **Alternatives considered**: any external cache/queue — rejected as dead weight
  at this scale.

## R9: Test and lint tooling (dev-only dependencies)

- **Decision**: `pytest` for the unit / integration / contract suites, `httpx`
  as the HTTP client behind the FastAPI test client, `ruff` as the lint gate.
  All three are dev-only and pinned with exact `==` versions in
  `requirements.txt` (T002).
- **Rationale**: pytest is the runner the CI gate invokes (Principle V). FastAPI's
  `TestClient` is built on httpx, so integration tests drive the real ASGI
  request/response path against a throwaway SQLite file — no mock transport,
  which is what makes Principle III's "meaningful integration coverage" real
  rather than a call-shape assertion. ruff is one fast, zero-config binary that
  `mise run lint` (`ruff check src tests`) can gate a PR on.
- **Alternatives considered**: `unittest` — rejected, no fixture/parametrize
  ergonomics for the per-story red→green pairs required by Principle II;
  `requests` — rejected, httpx already ships with the FastAPI test client, two
  HTTP clients would be redundant; `mypy` / `black` — rejected for v1, ruff's
  checks satisfy the lint gate without a second tooling dependency (adding them
  later is a separate, justified change per the dependency rule).

## R10: CI latency measurement (recorded relaxation, constitution Development Workflow)

- **Decision**: the latency guard (`tests/integration/test_performance.py`) asserts
  the **median** request latency under 500 ms at 10 concurrent staff sessions, not
  the aggregate p95 that plan.md's Performance Goals pin. p95 and the slowest sample
  are still reported in every failure message.
- **Justification**: GitHub Actions' shared 2-core runners stall individual SQLite
  WAL commit fsyncs for 1–5 s regardless of load (observed across four runs: median
  32–44 ms, slowest 1.4–4.7 s, ~10 requests past 2 s). Aggregate p95 there measures
  runner disk noise, not the kitchen server, so a deterministic p95 assertion is
  impossible on this infrastructure — constitution Principle III requires
  deterministic, isolated tests. The median is the robust regression guard: a
  genuinely slow endpoint raises it, infrastructure stalls do not. The goal itself
  ("< 500 ms at 10 staff sessions") is unchanged and holds on real kitchen hardware;
  only the CI measurement method deviates. Bursts also model realistic arrivals
  (staggered starts, paced requests) instead of a synchronized stampede on SQLite's
  single write lock.
- **Alternatives considered**: a p95 assertion with retries (non-deterministic,
  rejected); a self-hosted runner (ops burden for a one-machine kitchen); relaxing
  the limit itself (weakens the goal, rejected).

## Unresolved items

None. Every Technical Context field in plan.md has a concrete value; R1–R10
cover all of them.
