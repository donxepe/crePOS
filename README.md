# crePOS

Production point-of-sale and kitchen-management system for a real dark-kitchen
business. One Python process, one SQLite file, running daily on a homelab
server — built spec-first and test-first, with CI gating every merge.

[![CI](https://github.com/donxepe/crePOS/actions/workflows/ci.yml/badge.svg)](https://github.com/donxepe/crePOS/actions/workflows/ci.yml)

**Status.** Personal project, in daily use by the author's own business. Not
looking for contributors or external users — the documentation here exists so a
reviewer can see how it is built and why it looks the way it does.

## Why this repo exists

Remote orders — "sin cebolla, extra queso, change fries for salad" — do not fit
a till that only records terminal sales. crePOS exists to hold them faithfully:
an order arrives on WhatsApp or Uber Eats, is transcribed once, moves through
an explicit lifecycle, carries real modifiers with price deltas and ingredient
consumption, and settles into a sale that keeps stock and sales reports exact.

Every decision is written down before the code. Each feature ships as a spec
(proposal → design → delta specs → tasks), and a
[constitution](docs/constitution.md) sets the non-negotiables: test-first,
meaningful integration coverage, clean cutovers, CI on every merge.

## What it does

- **Orders** — intake by channel (`whatsapp` / `uber_eats` / `counter`), a
  lifecycle of `received → accepted → fired → ready → handed off → paid →
  closed`, plus explicit cancel and comp transitions carrying a reason, an
  actor, and a role gate. Open orders persist server-side: they survive a page
  reload and a session expiry, so the clerk can step away mid-order.
- **Modifiers** — first-class groups and options attached to recipe versions as
  immutable snapshots; per-line price deltas snapshotted at intake;
  ingredient-consuming modifiers deduct stock through linked production runs.
- **Stock & recipes** — ingredient stock with a movement log, nested recipes,
  immutable recipe versions, exact costing down to the cent.
- **Production** — prep runs deduct ingredients (including the extras a modifier
  adds) and print kitchen tickets that carry each line's selections.
- **Sales & reports** — settlement writes the sale with the channel's payment
  method; settled-sale records, summaries, and cost reports.
- **Operations** — session auth with roles, a responsive UI sized for kitchen
  tablets, scheduled verified database backups with retention, an optional
  offsite mirror, status API/CLI, and a restore check (`docs/backup.md`), and a
  smoke test that probes a live deployment.

## How it is built

- **Spec-driven.** Shipped features are frozen as numbered specs under
  `specs/`; newer work moves through OpenSpec changes under `openspec/` —
  proposal, design, delta specs, and a task list, each task landed on its own.
- **Test-first, enforced.** Red → green → refactor is a constitution
  requirement, not a habit: behavior lands behind a failing test first, and
  every bug fix carries a regression test. 500+ tests across unit, integration,
  and contract suites — and the test code outweighs the application code.
- **CI gates every merge.** GitHub Actions runs the exact pinned toolchain on
  every pull request and on every post-merge push to `main`: Test + Lint, no
  exceptions.
- **Reproducible by construction.** Python pinned to the patch, every dependency
  pinned exactly, and `mise.lock` makes local and CI installs identical — a
  diverged runner is a defect, not a configuration difference.
- **Clean cutovers.** A replacement deletes the old path in the same change —
  no shims, no deprecated re-exports, no partial rollouts.
- **Agent-executed, human-gated.** Implementation tasks are executed by AI
  coding agents — one task per fresh session under a driver script — and land
  only after their tests and lint pass; a human reviews every pull request
  before merge. The spec → task → verified-commit loop is the project's actual
  workflow, visible in the commit history.

## Architecture

```mermaid
flowchart LR
    B[Kitchen tablet / browser] --> F[FastAPI process]
    F --> J[Jinja2 server-rendered UI]
    F --> A[JSON API]
    F --> S[Services: orders, stock, production, settlement]
    S --> M[SQLAlchemy models]
    M --> D[(SQLite, WAL)]
```

Design choices worth knowing:

- **One process, no separate frontend.** The staff UI is server-rendered Jinja
  templates plus a thin JavaScript layer; there is no second client codebase to
  keep in sync.
- **One SQLite file (WAL).** The whole business fits in one database, and the
  file must live on real block storage — never NFS — because WAL needs real
  fsync semantics. When `CREPOS_BACKUP_DIR` is configured, the app takes
  scheduled online snapshots of it — each verified by integrity check,
  row-count comparison, and streamed SHA-256 before it counts — keeps
  7 daily + 4 weekly + 12 monthly copies, and can mirror them to one fixed
  offsite destination; `docs/backup.md` is the restore runbook.
- **The numbers never move after the fact.** Money is integer cents, prices
  snapshot at write time, recipe versions are immutable, and stock is deducted
  only through production.
- **Additive, idempotent schema migrations** applied in code — no migration
  tooling to operate.
- **Refuses to run half-configured.** The app will not start without its base
  URL, currency, and session-signing key, and it rejects state-changing requests
  from the wrong Origin.

## Tech stack

| | |
|---|---|
| Language / runtime | Python 3.13, patch-pinned via [mise](https://mise.jdx.dev) |
| Web | FastAPI + uvicorn; Jinja2 templates; vanilla JavaScript |
| Data | SQLAlchemy 2 ORM over SQLite (WAL); integer cents |
| Tests | pytest — unit, integration, contract |
| Lint | ruff |
| Packaging & deploy | Dockerfile → GHCR image; Podman + systemd quadlet on a homelab LXC |
| CI | GitHub Actions on the mise-pinned toolchain; Test + Lint on PR and `main` |

## Deployment

Runs as a Podman container managed by systemd (quadlet) inside a Linux container
on a homelab server. Images publish to GHCR; `scripts/deploy.sh` restarts the
container only when the pulled digest actually changed. The whole path — LXC
setup, the quadlet unit, the smoke test — is written up in
[docs/deployment-lxc.md](docs/deployment-lxc.md) and
[docs/homelab.md](docs/homelab.md).

## Run it locally

```bash
mise install                         # pinned Python + task runner
mise run venv && mise run install
# per-environment config (gitignored): CREPOS_BASE_URL, CREPOS_CURRENCY,
# CREPOS_SECRET_KEY — the user guide shows the file layout
mise run crepos init --db kitchen.db    # schema + admin account
mise run crepos seed-demo              # demo ingredients + a crêpe recipe
mise run crepos serve                  # http://127.0.0.1:8000
mise run test && mise run lint         # the suite + ruff
```

The [user guide](docs/user-guide.md) walks every screen with real output
captured from a live server.

## Repo map

| Path | What is in it |
|---|---|
| `src/app/` | the application — `api/` endpoints, `models/`, `services/`, `ui/` (templates + static), `backup/`, auth, CLI |
| `tests/` | `unit/`, `integration/`, `contract/` |
| `specs/` | frozen Spec Kit history of the shipped features |
| `openspec/` | the active spec-driven workflow: proposal → design → specs → tasks |
| `docs/` | [user guide](docs/user-guide.md), [changelog](docs/changelog.md), [constitution](docs/constitution.md), homelab & deployment, backup runbook |
| `scripts/` | deployment and smoke test |

## About

Personal project by [@donxepe](https://github.com/donxepe), built for a real
business and maintained by its author. Reviewers: start with the
[constitution](docs/constitution.md), then any change under `openspec/changes/`
— proposal, design, and task list — and the tests that pin it.
