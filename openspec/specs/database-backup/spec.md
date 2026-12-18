# database-backup Specification

## Purpose

Automatic, verified backups of the kitchen database with one offsite mirror, visible backup state, and a built-in restore check, so the business has a recovery point without relying on a separate procedure.

## Requirements

### Requirement: Scheduled backups run without operator action
The system SHALL run a backup cycle on a persisted daily or hourly schedule without operator action. Every scheduled occurrence SHALL end as a recorded good backup, failed run, or missed run with a reason; startup SHALL record the boundaries missed while the app was down.

#### Scenario: A scheduled occurrence produces a good backup
- **WHEN** a scheduled occurrence is due and the app is running
- **THEN** a verified copy is recorded as a good backup and the next due time is advanced

#### Scenario: Downtime is recorded as missed runs
- **WHEN** the app starts after one or more schedule boundaries passed while it was down
- **THEN** each missed occurrence is recorded with reason `app-not-running` and the next due time is in the future

#### Scenario: A failed cycle does not replace the last good backup
- **WHEN** a cycle fails before producing a verified copy
- **THEN** a failed run is recorded with its reason and `last_good_backup` is unchanged, or absent if no good copy exists

### Requirement: A copy counts only after verification
The system SHALL verify every copy with an integrity check, exact row-count comparison against the source on the load-bearing tables, and a streamed hash before recording it as good. A copy that fails verification SHALL be deleted in the same cycle and SHALL NOT become the last good backup.

#### Scenario: A verified copy becomes eligible as the last good backup
- **WHEN** the snapshot passes integrity, row-count, and hash checks
- **THEN** the copy is recorded as verified and becomes the newest local copy

#### Scenario: A failed copy is removed
- **WHEN** a snapshot fails consistency or row-count verification
- **THEN** the failed copy is deleted, the run is recorded as failed with a reason, and the previous good copy remains the last good backup

### Requirement: Backups do not block kitchen writes
A backup cycle SHALL take an online snapshot while the app continues serving writes and SHALL NOT hold a write lock on the kitchen database.

#### Scenario: Snapshot while a writer is active
- **WHEN** a write transaction is open on the kitchen database while a cycle takes its snapshot
- **THEN** the snapshot completes without waiting for that transaction and normal writes are not blocked by the backup

### Requirement: Retention keeps the documented set and protects the newest good copy
The system SHALL retain the newest 7 daily, 4 weekly, and 12 monthly verified local copies, pruning only by age and count. Pruning SHALL NEVER remove the newest verified local copy or the newest verified offsite copy.

#### Scenario: Thirty verified copies prune to the retention set
- **WHEN** more verified copies exist than the retention counts allow
- **THEN** the kept local set contains the newest 7 daily, 4 weekly, and 12 monthly copies and the rest are deleted

#### Scenario: The newest good copies always survive
- **WHEN** pruning selects copies to delete
- **THEN** the newest verified local copy and the newest verified offsite copy are never selected

### Requirement: One fixed offsite destination mirrors the kept local set
The system SHALL mirror the pruned local set to one fixed configured offsite destination after local verification. Offsite status SHALL be `current`, `behind`, or `unreachable`; status SHALL distinguish local-current from fully-protected and SHALL NEVER report fully protected without a current offsite copy.

#### Scenario: Successful sync reports full protection
- **WHEN** local verification passes and the destination content matches the kept local set
- **THEN** offsite status is `current` and the order reports local current and fully protected

#### Scenario: Unreachable destination leaves local protection intact
- **WHEN** the offsite destination cannot be reached during a cycle
- **THEN** the local copy is still recorded as good, offsite status is `unreachable`, and the report shows local current with fully protected false

#### Scenario: No destination means not fully protected
- **WHEN** no offsite destination is configured
- **THEN** local backups can be current but the report never claims full protection

### Requirement: Backup records survive loss of the kitchen database
The system SHALL keep backup copies and records outside `kitchen.db`, in a schema-versioned state record and an append-only run log, so they remain readable after the kitchen data file is lost, replaced, or rebuilt. A failed write SHALL NOT truncate the existing state record.

#### Scenario: Status remains readable after the database is lost
- **WHEN** `kitchen.db` is deleted or unreadable
- **THEN** the `backup-status` command still reports the last good backup from records stored beside the copies without opening the kitchen database

#### Scenario: An interrupted state write leaves the prior record intact
- **WHEN** writing a new state record is interrupted before completion
- **THEN** the previous complete state record remains readable

### Requirement: Dashboard reports actual backup state
The dashboard SHALL show the last good backup time, next due time, any failed or missed flag with reason, and whether the local copy and offsite mirror are current. It SHALL NOT present a configured backup directory as evidence that backups are being taken, and SHALL state when no good backup exists yet.

#### Scenario: A healthy backup state is visible without server access
- **WHEN** a signed-in operator opens the dashboard after a good backup and current offsite sync
- **THEN** it shows the last good backup time, next due time, and full protection

#### Scenario: A fresh configured install does not claim backups are running
- **WHEN** a backup directory is configured but no verified copy has been recorded
- **THEN** the dashboard states that no good backup exists yet rather than claiming automatic backups are configured or healthy

#### Scenario: Failed and missed runs are visibly flagged
- **WHEN** the most recent run failed or a scheduled occurrence was missed
- **THEN** the dashboard shows a distinct flag with the recorded reason until a good backup occurs

### Requirement: Backup status API is authenticated and state-derived
The system SHALL expose signed-in status reads at `GET /api/backup/status` and `GET /api/backup/runs`; response state SHALL be derived from recorded runs and age versus cadence, never read from `kitchen.db`. Disabled backups SHALL report `not-configured`; an unreadable enabled state SHALL return HTTP 503 with state `unreadable-state`, never guessed healthy.

#### Scenario: Signed-in staff read backup status
- **WHEN** a signed-in staff member calls the status endpoint
- **THEN** it returns the last good backup, next due, cadence, state, any flag, and local-versus-offsite protection

#### Scenario: Disabled backups are reported as a state, not an error
- **WHEN** no backup directory is configured
- **THEN** the status endpoint reports `not-configured` without opening the kitchen database

#### Scenario: Anonymous reads are refused
- **WHEN** an unauthenticated caller requests backup status or runs
- **THEN** the request is refused with the standard unauthorized envelope

#### Scenario: Unreadable state is not reported as healthy
- **WHEN** the state file is missing, unreadable, or has an unknown schema version
- **THEN** the status endpoint returns HTTP 503 with state `unreadable-state`

### Requirement: Backup cadence changes are deliberate and validated
Backup cadence SHALL be chosen at setup from `daily` or `hourly` and persisted. It SHALL change only through a deliberate operator action validated against those values, and the next due time SHALL be recomputed when it changes. An invalid cadence SHALL be refused naming the accepted values.

#### Scenario: Cadence is set at setup
- **WHEN** the app starts with a configured backup directory and a valid cadence
- **THEN** the persisted schedule uses that cadence

#### Scenario: A deliberate cadence change takes effect
- **WHEN** a signed-in operator submits a valid new cadence to `PUT /api/backup/config`
- **THEN** the persisted cadence changes and the next due time is recomputed

#### Scenario: An invalid cadence is refused
- **WHEN** an operator submits a cadence outside `daily` and `hourly`
- **THEN** the change is refused, the stored cadence is unchanged, and the error names the accepted values

### Requirement: Backup configuration fails fast at startup
Startup SHALL validate backup configuration: a configured backup directory MUST exist and be writable, the cadence MUST be `daily` or `hourly`, and an offsite destination is optional. Invalid configuration SHALL stop startup with an actionable message naming the variable and the fix; an unset backup directory SHALL leave backups off.

#### Scenario: An unusable backup directory stops startup
- **WHEN** the app starts with a missing or unwritable backup directory
- **THEN** startup fails with a message naming the variable and how to fix it

#### Scenario: An unset backup directory leaves backups off
- **WHEN** the app starts without a backup directory configured
- **THEN** no scheduler runs and the dashboard truthfully reports that backups are not configured

### Requirement: Restore is verified before service resumes
The system SHALL provide a restore check that verifies the restored file's integrity, compares its row counts with the reference recorded for that backup, and confirms the stock reconciliation invariant. A failing check SHALL exit non-zero with an actionable reason and direct the operator to the previous good copy.

#### Scenario: A valid restored copy passes
- **WHEN** an operator runs the restore check against a complete, matching backup copy
- **THEN** the check passes and reports the copy ready to serve

#### Scenario: A corrupt restored copy is refused
- **WHEN** the restored copy fails integrity, row-count, or reconciliation checks
- **THEN** the check exits non-zero, states why, and directs the operator to restore the previous good copy instead

### Requirement: Operator commands use the same cycle and checks
The system SHALL expose `backup-now`, `backup-status`, and `backup-verify <file>` as operator commands. They SHALL exercise the same cycle, status record, and restore-check behavior as the scheduler and HTTP status API, not a second implementation path.

#### Scenario: A manual run records the same kind of result as a scheduled run
- **WHEN** an operator runs `backup-now`
- **THEN** the cycle writes a run record and state exactly as a scheduled occurrence does

#### Scenario: Restore verification is available from the command line
- **WHEN** an operator runs `backup-verify` against a file
- **THEN** it returns success or a non-zero exit with the same reason the restore check produces
