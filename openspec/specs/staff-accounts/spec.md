# staff-accounts Specification

## Purpose

Staff accounts a kitchen can actually operate: the first account at init is a
manager, roles and passwords are manageable through the CLI and a
manager-only page, and no supported path can leave the kitchen without a
manager.

## Requirements

### Requirement: Init produces an operable manager account
`crepos init` SHALL create its account with the `manager` role and SHALL
report the role truthfully in its output. Re-running `init` over an existing
database SHALL NOT change any existing account's role or password.

#### Scenario: A fresh install's account passes the manager gates
- **WHEN** a kitchen is initialized and signs in with the init account
- **THEN** the account holds the `manager` role and the manager-only
  transitions the order-lifecycle spec gates are permitted for it

#### Scenario: Re-running init leaves the account alone
- **WHEN** `crepos init` runs against a database that already has its account
- **THEN** the existing account's role and password are unchanged, and the
  output says so

### Requirement: Every account holds exactly one valid role
A staff account SHALL hold one role, `clerk` or `manager`. Any attempt to set
a role outside those two values SHALL be refused, naming the accepted values,
and SHALL leave the stored role unchanged.

#### Scenario: A valid role change takes effect
- **WHEN** a manager sets an account's role to `clerk` or `manager`
- **THEN** the stored role changes and the account's permissions match the new
  role immediately

#### Scenario: An invalid role is refused
- **WHEN** any surface is asked to set a role outside `clerk` and `manager`
- **THEN** the request is refused naming the accepted values and the stored
  role is unchanged

### Requirement: Staff accounts are manageable from the host without the server
The CLI SHALL provide `staff` operations to list accounts, add an account, set
an account's role, and reset an account's password, against the resolved
database path with no running server. Adding an account SHALL require a login
name, display name, password, and role; a duplicate login name SHALL be
refused. A reset password SHALL work at sign-in immediately and the old
password SHALL be rejected.

#### Scenario: Listing shows who can do what
- **WHEN** an operator runs `crepos staff list`
- **THEN** every account is shown with its login name, display name, and role

#### Scenario: A new account can sign in at once
- **WHEN** an operator adds an account and signs in as it
- **THEN** the account authenticates with the chosen password and its
  permissions match its role

#### Scenario: A duplicate login name is refused
- **WHEN** an operator adds an account whose login name already exists
- **THEN** the add is refused naming the existing account and nothing is
  created

#### Scenario: A reset password replaces the old one
- **WHEN** an operator resets an account's password and the account signs in
- **THEN** the new password is accepted and the old password is rejected

### Requirement: No supported path leaves the kitchen without a manager
A role change that would leave the kitchen with no `manager` account SHALL be
refused on every surface, naming the situation. Adding a new account with the
`manager` role SHALL remain available, so a kitchen that arrives with zero
managers (initialized before this capability existed) can recover.

#### Scenario: The last manager cannot demote itself
- **WHEN** the only manager account is asked to change its own role to `clerk`
- **THEN** the change is refused on both the CLI and the UI, naming that the
  kitchen needs a manager, and the role is unchanged

#### Scenario: A manager can create a second manager
- **WHEN** a manager adds or promotes an account while another manager exists
- **THEN** the change succeeds

#### Scenario: A pre-change clerk-only kitchen recovers
- **WHEN** a kitchen whose only account is a clerk uses `crepos staff set-role`
  (or adds a new manager account)
- **THEN** the kitchen ends up with a manager account that can reach the
  manager-only surfaces

### Requirement: A manager-only staff page exists in the UI
The UI SHALL offer signed-in managers a staff page — reachable from the nav —
that lists accounts with their roles and offers changing a role and resetting
a password. A signed-in clerk visiting the page SHALL be shown a refusal that
states the manager gate in words and links back, not the staff data; an
anonymous visitor SHALL be redirected to sign-in as on every auth-gated page.

#### Scenario: A manager sees and uses the staff page
- **WHEN** a signed-in manager opens the staff page
- **THEN** it lists the accounts and, after a role change or password reset,
  shows the updated state

#### Scenario: A clerk is refused in words
- **WHEN** a signed-in clerk requests the staff page as a browser
- **THEN** it receives the refusal page naming the manager gate, with no
  account data rendered

#### Scenario: An anonymous visitor is sent to sign-in
- **WHEN** an unauthenticated request asks for the staff page as HTML
- **THEN** it is redirected to `/signin` with the page as `next`, as on the
  other auth-gated pages

### Requirement: Staff endpoints are authenticated and manager-gated
The system SHALL expose staff list, role-change, and password-reset operations
to signed-in managers only. Anonymous callers SHALL be refused with the
standard unauthorized envelope; clerk callers SHALL be refused with the
validation envelope naming the manager gate, the same refusal the catalog and
categories surfaces use. Role changes through the API SHALL honor the
last-manager rule.

#### Scenario: A manager manages staff through the API
- **WHEN** a signed-in manager lists accounts, changes a role, or resets a
  password
- **THEN** the operation succeeds and the recorded state reflects it

#### Scenario: Anonymous reads are refused
- **WHEN** an unauthenticated caller requests the staff list
- **THEN** the request is refused with the standard unauthorized envelope

#### Scenario: Clerks are refused naming the manager gate
- **WHEN** a signed-in clerk calls any staff mutation
- **THEN** the request is refused with the validation envelope naming the
  manager gate, and no state changes

#### Scenario: The API honors the last-manager rule
- **WHEN** a manager API role change would leave no manager account
- **THEN** it is refused naming the situation, as on the CLI and UI

### Requirement: Passwords exist only as salted hashes
A password set through any surface SHALL be stored only as the project's
PBKDF2 hash, never in plaintext, and SHALL NOT be echoed in CLI output, API
responses, or page content.

#### Scenario: A reset password is never shown back
- **WHEN** a password is set or reset through the CLI, the API, or the UI
- **THEN** no surface prints or returns the plaintext password, and the
  stored value is a hash