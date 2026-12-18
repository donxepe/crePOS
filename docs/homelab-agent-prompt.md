# Homelab agent prompt

Copy everything below the line into your homelab agent.

---

You are setting up the deployment of **crePOS**, a single-process FastAPI
kitchen-management app, on this homelab machine. The app is published as a
container image; you never need the source repository.

## Facts

- Image: `ghcr.io/donxepe/crepos:latest` (also tagged by commit SHA). The
  package may be **private** — if `podman pull` returns 401/403, you need
  `podman login ghcr.io` with a GitHub PAT that has `read:packages` scope, or
  the owner must make the package public / grant access. Ask me for the token
  if needed; store it only in podman's auth file, never in a script or repo.
- The image is OCI-standard; use **podman** (no docker daemon required).
- Runtime config is environment-only:
  - `CREPOS_DB=/data/kitchen.db`
  - `CREPOS_BASE_URL` — must be the exact URL staff type in the browser
    (e.g. `http://<this-machine-ip>:8000`); the app rejects state-changing
    requests whose Origin doesn't match it
  - `CREPOS_SECRET_KEY` — generate with `openssl rand -hex 64`, keep it secret
  - `CREPOS_CURRENCY` — 3-letter ISO code (required; ask me which)
- The container runs as uid 1000; bind mounts must be owned by uid 1000.
- `/data` holds a SQLite file in WAL mode: keep it on **local block storage**,
  never NFS. `/backups/crepos` is the database-backup directory: when
  `CREPOS_BACKUP_DIR` is set in `.env`, the app writes verified automatic
  snapshots there plus `state.json`/`runs.jsonl`; see `docs/backup.md`
  (restore runbook).
- The image's entrypoint is `python -m app.cli`; the default command is
  `serve --host 0.0.0.0` on port 8000. The CLI also ships `backup-now`,
  `backup-status` and `backup-verify <file>` for the backup operator path.

## Tasks, in order

1. Create the layout: `/opt/crepos/data` and `/opt/crepos/backups`, owned by
   uid 1000.
2. Write `/opt/crepos/.env` with the four variables above (ask me for the
   currency and confirm the LAN address before writing). Backups are optional:
   ask whether to enable them — `CREPOS_BACKUP_DIR=/backups/crepos` plus
   `CREPOS_BACKUP_CADENCE` (`daily` default, or `hourly`). Do not set
   `CREPOS_OFFSITE` without asking me first: it needs `rsync` inside the
   image, which the shipped image does not carry.
3. Authenticate to GHCR if the package is private, then `podman pull
   ghcr.io/donxepe/crepos:latest`.
4. Fetch the deploy script: `git clone https://github.com/donxepe/crePOS /tmp/crepos-src`
   (or download `scripts/deploy.sh` directly) and copy it to
   `/opt/crepos/scripts/deploy.sh`; make it executable.
5. Initialize the database **before** starting the server:
   `podman run --rm -v /opt/crepos/data:/data --env-file /opt/crepos/.env ghcr.io/donxepe/crepos:latest init --db /data/kitchen.db`
   — it prompts for an admin password; ask me for one. Optionally run
   `seed-demo --db /data/kitchen.db` first if I want demo data.
6. Run `/opt/crepos/scripts/deploy.sh`. It pulls, recreates the container
   (`--restart=always`, ports 8000, mounts data and backups), health-checks
   `http://127.0.0.1:8000/`, and auto-rolls back to `crepos:prev` on failure.
7. Install the deploy timer: systemd unit `crepos-deploy.service` (oneshot,
   `ExecStart=/opt/crepos/scripts/deploy.sh`) and timer `crepos-deploy.timer`
   (hourly, `RandomSleep=15m`), enabled. The script is a no-op when the image
   digest hasn't changed.
8. Verify from **another device on the LAN** (not just localhost): the sign-in
   page loads, and logging in with the admin account works. If POSTs return
   403, `CREPOS_BASE_URL` doesn't match the URL being used — fix it and
   restart the container.

## Constraints

- Do not commit or print `CREPOS_SECRET_KEY` anywhere.
- Do not place `/opt/crepos/data` on network storage.
- If the deploy script reports a rollback, stop and report the failure — do
   not retry blindly.
- Report back: container status, health state, the LAN URL, the timer status,
  and — when backups are enabled — the output of
  `podman exec crepos python -m app.cli backup-status`, when finished.
