# Proposal

## Why

A fresh `crepos init` creates its only account with the model's default `CLERK`
role while printing "admin account" — and there is no supported path anywhere
(CLI, API, or UI) to manage staff roles or passwords. The manager-only
transitions the shipped specs gate on role (cancelling an order at or after
`fired`, comping — order-lifecycle) are therefore unreachable by the one account
a real install has, which per the constitution's user-vantage rule means the
capability is not implemented for the user. The 1.3 migration backfilled
*pre-change* accounts to manager; every kitchen initialized since has been
locked out of its own manager gates.

## What Changes

- `crepos init` creates its account with the `manager` role, and its output
  tells the truth about it; the account-creation path no longer depends on the
  column default.
- A new `crepos staff` CLI family manages accounts host-side: `list`, `add`,
  `set-role`, `reset-password` — the same attribution-safe rules `init`
  follows (never reset an existing account's password by re-running another
  command).
- A new manager-only staff page in the UI (nav entry, list of accounts, change
  role, reset password) backed by manager-only API endpoints; clerk sessions
  are refused by the endpoints and redirected/refused by the page.
- Recovery story for kitchens whose only account is a clerk: `crepos staff
  set-role` from the host, documented as the way in (the UI page is
  manager-only, so a clerk cannot self-promote through it).
- Documentation: `docs/user-guide.md` staff-management section, changelog
  entry, and a correction to the stale `openspec/config.yaml` context that
  still calls the 002-db-backup design "not implemented".

Out of scope (flagged, deliberate): self-service password change for a
signed-in user (a manager reset covers loss; a user who still knows the
password has no need), account deletion/deactivation (every write is attributed
to a `login_name`, so accounts must outlive their holder), and any change to
what the manager gates themselves do.

## Capabilities

### New Capabilities
- `staff-accounts`: the staff account lifecycle a kitchen can actually operate
  — the first manager account at init, role and password management through
  the CLI and the manager-only UI surface, and the honest state of who can do
  what.

### Modified Capabilities
- (none — order-lifecycle's manager-gate requirements already state the
  behavior; this change grows the path that makes the gate reachable, it does
  not alter the gate.)

## Impact

- `src/app/cli.py`: `init` role fix; new `staff` subcommands; parser help.
- `src/app/ui/`: new staff page + template + nav entry; page-auth wiring in
  `create_app`.
- `src/app/api/`: new staff router (manager-only reads and mutations) with the
  standard error envelope and Origin guard coverage.
- `src/app/models/user.py`: no schema change (role column exists); helpers for
  role validation and password reset reuse the existing PBKDF2 helpers.
- Tests: unit (CLI, role validation), contract (staff API), integration
  (manager-gate end-to-end through the UI surface — a manager reached this way
  can cancel/comp, a clerk cannot).
- Docs: `docs/user-guide.md`, `docs/changelog.md`, `openspec/config.yaml`.
- No new runtime dependency; no migration.