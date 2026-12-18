# Tasks

## 1. Truthful init

- [x] 1.1 RED: add failing tests that `crepos init` creates its account with the `manager` role (assert the stored role, not a message), that re-running `init` over an existing database changes neither role nor password, and that `seed-demo`'s account stays `clerk`; verify the new tests fail against current code.
- [x] 1.2 GREEN: pass the role explicitly through the account-creation path so `init` creates a `manager` and update its output to name the role truthfully; verify the new tests pass and the full suite is green.

## 2. Shared staff service

- [x] 2.1 RED: add failing unit tests for one shared staff service covering: listing accounts with login name, display name, and role; adding an account (refusing a duplicate login name by name); setting a role (accepting `clerk`/`manager`, refusing anything else and naming the accepted values, refusing any change that would leave zero managers); resetting a password (stored only as the PBKDF2 hash, new password authenticates, old is rejected); verify the tests fail.
- [x] 2.2 GREEN: implement the shared service module reusing the existing password helpers, with the last-manager guard as a count query inside the service; verify the unit tests pass and the full suite is green.

## 3. Shared manager refusal

- [x] 3.1 REFACTOR: lift the duplicated `manager_refusal` out of the modifiers and categories API modules into one shared home and migrate every call site in the same change (no shims, no second definition); verify behavior is unchanged — the full suite passes without edits to existing assertions.

## 4. CLI staff commands

- [x] 4.1 RED: add failing integration tests for `crepos staff list`, `add`, `set-role`, and `reset-password` against the resolved database path with no server running, including duplicate-login refusal, invalid-role refusal naming the accepted values, last-manager refusal naming the situation, and no surface output echoing a password; verify the tests fail.
- [x] 4.2 GREEN: implement the `staff` subcommand family as thin adapters over the shared service, following the `backup-*` command pattern, and update the parser's description; verify the new tests pass and the full suite is green.

## 5. Staff API

- [x] 5.1 RED: add failing contract tests for `GET /api/staff`, `POST /api/staff`, `PUT /api/staff/{id}/role`, and `PUT /api/staff/{id}/password`: manager operations succeed and reflect in recorded state; anonymous callers get the standard unauthorized envelope; clerk callers get the validation envelope naming the manager gate with no state change; an invalid role is refused naming the accepted values; the last-manager rule holds through the API; verify the tests fail.
- [x] 5.2 GREEN: implement the staff API router over the shared service with the shared `manager_refusal` for clerks, and wire it in `create_app`; verify the contract tests pass and the full suite is green.

## 6. Staff page and end-to-end flow

- [x] 6.1 RED: add failing integration tests through the UI surface: a signed-in manager's staff page lists accounts with roles; a signed-in clerk requesting the page as HTML gets the refusal page stating the manager gate with no account data rendered (non-HTML callers keep the refusal envelope); an anonymous HTML visitor is redirected to `/signin` with the page as `next`; role-change and password-reset forms post to the endpoints and the reloaded page shows the updated state; verify the tests fail.
- [x] 6.2 GREEN: implement the staff page router, templates (page and forbidden refusal), and the nav entry following the catalog's pattern, wired with the existing page-auth dependency; verify the new tests pass and the full suite is green.
- [x] 6.3 E2E: add one test exercising the whole flow from the user's vantage point — fresh `init`, sign in with the init account, manage staff through the page (add a clerk, reset its password), sign in as that clerk and confirm a manager-only transition is refused, then have the manager promote it and confirm the same transition succeeds; verify the test passes end to end.

## 7. Docs, config truth, and integration checks

- [x] 7.1 Update `docs/user-guide.md` with the staff-management section (init's manager account, `crepos staff` commands, the staff page, and the recovery path for a clerk-only kitchen) and add the changelog entry; verify both documents describe the shipped behavior and no older claim contradicts it.
- [x] 7.2 Correct the stale `openspec/config.yaml` context: the 002-db-backup design is implemented (delivered by the archived `database-backup` change) and no longer points at a live change directory; verify the context matches reality and `openspec validate staff-accounts --strict` still passes.
- [x] 7.3 Run `mise run test` and `mise run lint`; confirm both exit 0, no new runtime dependency was added, and every `staff` behavior named in the delta spec has a test at the surface its user uses; verify the commands exit 0.