# Idea Intake: Database Backup as Platform Feature

- **Slug**: db-backup
- **Created**: 2026-11-10
- **Source**: pasted text (via `/speckit.assess.intake` invocation)
- **Type**: new-capability

## Idea (as captured)

> "dataabes backing up should be built into the platform slug=db-backup"

(Original wording preserved; "dataabes" read as "database".)

## Restated

The database backup capability for the crePOS kitchen application should be
implemented as a feature of the platform itself, rather than remaining an
external operational procedure.

## Origin & Context

- **Raised by**: repository owner (session user), 2026-11-10
- **Trigger**: Same-day discussion produced a standalone backup plan for the
  SQLite database (`docs/backup.md`, currently an external ops runbook: host
  cron + `sqlite3 .backup` + offsite rsync). The decision recorded here moves
  that capability into the platform.

## First-Glance Unknowns

- [NEEDS CLARIFICATION: What "built into the platform" covers — scheduling and
  execution of backups inside the app, an in-app interface to trigger/inspect
  backup status, restore operations, or all of these?]
- [NEEDS CLARIFICATION: Where backup copies are stored — local disk only, offsite
  target (e.g., tailnet rsync per docs/backup.md), or configurable destinations?]
- [NEEDS CLARIFICATION: How this relates to the existing `docs/backup.md` plan —
  does the platform feature adopt it as its specification, replace it, or both
  coexist (platform-managed backups + documented manual fallback)?]
- [NEEDS CLARIFICATION: Who may trigger or view backups given v1 has no role
  split in the main feature spec?]
