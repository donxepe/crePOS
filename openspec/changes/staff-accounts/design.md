# Design

## Context

See proposal.md — Why. Current state that shapes the approach:

- `User.role` exists (`clerk`/`manager`, stored as the enum member name per the
  1.3 migration); no schema change is needed anywhere in this change.
- The session token carries only `user_id`; `current_user` reloads the `User`
  row on every request, so a role change takes effect on the very next request
  with no token invalidation.
- Manager gating already has a house pattern: the catalog/categories surfaces
  refuse non-managers with a `VALIDATION_ERROR` naming the manager gate
  (`manager_refusal` — currently defined separately in `api/modifiers.py` and
  `api/categories.py`), and their pages render a `*_forbidden.html` page to
  signed-in clerks while non-HTML callers keep the endpoint's refusal.
- UI forms post straight to API endpoints (`action="/api/..."`, `data-method`);
  `app.js` supplies the Origin header and reloads on success. No new front-end
  machinery is needed for the staff page.
- `crepos init` never resets an existing account's password; the same
  inviolability applies to roles (re-running init changes nothing).

## Goals / Non-Goals

**Goals:** one shared implementation of staff mutation rules (add, set-role,
reset-password, last-manager guard) exercised identically by the CLI and the
HTTP surface; the manager-only page following the catalog pattern; a manager
gate that a fresh install can actually reach.

**Non-Goals:** no session/token changes, no account deletion, no self-service
password change (flagged out of scope in the proposal), no change to what the
manager gates themselves do, no new dependency.

## Decisions

1. **One shared staff service, two surfaces.** Role validation, duplicate-login
   refusal, password hashing (reusing `hash_password`), and the last-manager
   guard live in a single module (e.g. `app/services/staff.py`); the CLI
   subcommands and the API router are thin adapters over it. Rationale: the
   spec demands the same behavior "on every surface," and the backup change
   already proved the alternative (a second implementation path) drifts.
   Alternative considered: CLI-first with the UI reimplementing — rejected, it
   guarantees divergence.

2. **Last-manager guard inside the shared service.** `set-role` refuses any
   change whose result would leave zero `manager` accounts, naming the
   situation; `add` with role `manager` is never blocked, so a kitchen that
   arrives with zero managers (pre-change init) recovers. The guard is a count
   query in the service, so CLI, API, and UI inherit it identically — no
   surface-specific rules to keep in sync.

3. **`manager_refusal` lifted to a shared home.** The staff endpoints need the
   same clerk refusal the catalog/categories use, and the spec pins that sameness.
   Rather than define a fourth copy, lift `manager_refusal` into a shared module
   and migrate the existing call sites in the same change (clean cutover,
   constitution IV — no shims). Alternative considered: import from
   `api/categories.py` — rejected, a staff router depending on the categories
   module for its auth semantics is the wrong shape.

4. **API shape follows the house convention.** `POST /api/staff` (add),
   `PUT /api/staff/{id}/role`, `PUT /api/staff/{id}/password`, `GET /api/staff`.
   Role inputs are validated against the spec's values (`clerk`, `manager`),
   never the internal enum member names; anything else is refused naming the
   accepted values. Passwords are accepted in request bodies (form posts) but
   only ever stored as the PBKDF2 hash and never echoed.

5. **CLI as `crepos staff` with sub-subcommands** (`list`, `add`, `set-role`,
   `reset-password`), argparse subparsers under one `staff` command, mirroring
   the `backup-*` command family. Passwords follow `init`'s prompt-or-flag
   pattern so they stay out of shell history; no command prints a password.
   `init` gains the manager role by passing it explicitly through the existing
   `_get_or_create_user`; `seed-demo` keeps its clerk demo account.

6. **Staff page follows the catalog page pattern exactly.** A
   `require_session`-gated route rendering `staff.html`; a signed-in clerk
   gets `staff_forbidden.html` (words + link back, role shown) for HTML
   requests and the refusal envelope otherwise; anonymous HTML visitors get the
   standard 303 → `/signin?next=…`. The nav entry follows the catalog's nav
   treatment in `base.html`. Role change and password reset are plain forms
   posting to the endpoints; `app.js` already handles Origin, double-submit,
   and clear-after-submit.

7. **Role change after a reset needs no session work.** The token carries no
   role and `current_user` reloads the row per request, so "permissions match
   the new role immediately" is already true; a password reset does not
   invalidate existing sessions (the accepted no-revocation trade-off in
   `auth.py` stands unchanged).

## Risks / Trade-offs

- [Fourth `manager_refusal` copy drifts the gate] → Decision 3 lifts it to one
  shared definition in this change; the contract tests pin the envelope.
- [Last-manager guard blocks a legitimate demotion of a two-manager kitchen] →
  the guard only fires at zero managers; promoting/adding another manager is
  always available, and the refusal message names the situation.
- [A clerk with host access can always self-promote via CLI] → accepted: the
  CLI is a host-trust surface by design (it can read the DB directly); the
  guard exists to keep the *supported* paths from recreating the lockout, not
  to defend against shell access.
- [Plaintext password leak in logs/output] → no command or response echoes a
  password; the spec's hash-only requirement is covered by a test that asserts
  the stored value is a hash and no surface output contains the plaintext.

## Migration Plan

None needed at deploy time: no schema change, no migration. Kitchens
initialized before this change keep their accounts untouched; the recovery
path (`crepos staff set-role` / `staff add`) is documented in the user guide.
Rollback is a plain revert — the role column and gates already exist.

## Open Questions

- Exact nav placement/label for the staff entry (last in the nav, "Staff") —
  settled during the UI task against the catalog's nav treatment; does not
  change specs or tasks.