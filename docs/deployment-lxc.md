# Deploying crePOS in an unprivileged LXC on Proxmox (Podman-in-LXC)

The container shape is fixed by `002-db-backup` research R1: one uvicorn
process, one SQLite file, config from the environment. The volume layout is
fixed by `docs/backup.md`: `/data` holds `kitchen.db`, and `/backups/crepos` is
the database-backup directory — when `CREPOS_BACKUP_DIR` is set, the app writes
its verified snapshots plus `state.json` and `runs.jsonl` there (see the
`docs/backup.md` runbook); the mount is in place and owned by uid 1000.

## 1. Create the LXC

In the Proxmox GUI (or with `qm`): Debian 12/13 template, **unprivileged**,
give it the disk/CPU/RAM you want (2 GB RAM / 2 cores is plenty for one
uvicorn process).

Docker-in-LXC needs these two options on the container:

```bash
pct set <CTID> -features nesting=1
pct set <CTID> -onboot 1          # survive host reboot
```

`keyctl=1` is only needed if you want nested Docker-in-Docker; you don't.

**Storage:** place the container's disk on local storage (zvol/ext4/ZFS pool),
not NFS. The SQLite file lives on it and WAL requires real fsync semantics.

## 2. Install Podman inside the LXC

Podman is the recommended path here: no daemon to keep alive, rootless mode
works in an unprivileged LXC, and Proxmox 8+ ships native Podman GUI/REST
support. The `Dockerfile` and `docker-compose.yml` are OCI/Compose-standard,
so no file changes are needed to switch.

```bash
pct exec <CTID> -- bash -c '
  apt-get update && apt-get install -y podman podman-compose git
  systemctl enable --now podman.socket   # optional: docker CLI compatibility
'
```

Docker also works identically (`get.docker.com` script), but you don't need it.

## 3. Checkout and configure

```bash
git clone <repo> /opt/crepos
cd /opt/crepos
cp .env.example .env
# edit .env: set CREPOS_BASE_URL to the URL staff actually use and
# CREPOS_SECRET_KEY=$(openssl rand -hex 64)
mkdir -p data backups
chown -R 1000:1000 data backups   # the image runs as uid 1000
```

`CREPOS_BASE_URL` is not cosmetic: the origin guard rejects state-changing
requests whose `Origin` doesn't match it, so if you front it with a reverse
proxy at `https://kitchen.example.com`, that is what must go in the env.

Backups are optional: set `CREPOS_BACKUP_DIR` in `.env` (plus
`CREPOS_BACKUP_CADENCE` and `CREPOS_OFFSITE` as needed) to enable the
automatic verified snapshot cycle — see §6 and `docs/backup.md`.

## 4. First run: schema, admin account, optional demo data

Once the release pipeline has published an image, you can skip the local
build entirely — see `docs/homelab.md` for pull-based deploys from
`ghcr.io/donxepe/crepos`.

```bash
podman build -t crepos:local .
podman run --rm -v $PWD/data:/data --env-file .env crepos:local init --db /data/kitchen.db   # prompts for admin password
podman run --rm -v $PWD/data:/data --env-file .env crepos:local seed-demo --db /data/kitchen.db   # optional quickstart fixture
podman-compose up -d    # or: podman run -d --name crepos --env-file .env -p 8000:8000 -v $PWD/data:/data -v $PWD/backups:/backups/crepos --restart=always crepos:local
```

The entrypoint is `python -m app.cli`, so any CLI subcommand runs the same way
(`podman run --rm crepos:local serve --help`).

For a systemd-managed lifecycle instead of compose, use a quadlet unit —
podman 5 dropped `podman generate systemd`. `docs/homelab.md` §Container
lifecycle has the file that `scripts/deploy.sh` renders:

```ini
# /etc/containers/systemd/crepos.container
[Container]
ContainerName=crepos
Image=ghcr.io/donxepe/crepos:latest
PublishPort=8000:8000
Volume=/opt/crepos/data:/data
Volume=/opt/crepos/backups:/backups/crepos
EnvironmentFile=/opt/crepos/.env
[Service]
Restart=always
[Install]
WantedBy=multi-user.target
```

`systemctl daemon-reload` makes `crepos.service` available; it starts at boot
because of the `[Install]` section (a generated unit cannot be `enable`d).

## 5. Reverse proxy and TLS

The app serves plain HTTP on 8000. Put Caddy or nginx in front (a second
container on the same LXC is fine) and set `CREPOS_BASE_URL` to the proxied
URL. Websockets aren't used, so no special proxy config is needed.

## 6. Backups

With `CREPOS_BACKUP_DIR` set, the app takes scheduled online snapshots of
`kitchen.db` into `/backups/crepos` — each verified (integrity check, row-count
comparison, streamed SHA-256) before it counts, kept under a 7-daily/4-weekly/
12-monthly retention, and mirrored to the one fixed `CREPOS_OFFSITE`
destination when that is configured. `docs/backup.md` is the runbook: the cycle
details, the configuration, the `backup-now` / `backup-status` / `backup-verify`
commands, and the restore procedure.

- Verify the cycle after the first start: `podman exec crepos python -m app.cli
  backup-status` (it reads only the state records beside the copies, never the
  database).
- Offsite mirroring runs `rsync` inside the app container; the shipped image
  does not carry it — install `rsync` into the image before setting
  `CREPOS_OFFSITE`, or startup refuses naming the variable. Do not install a
  separate host `rsync` timer: the app owns the mirror and a second path would
  diverge from it.
- Run one supervised restore drill from the offsite copy per quarter and record
  it in `docs/backup.md`.

Proxmox snapshots of the LXC are box-loss insurance only — they do not meet
the RPO in `docs/backup.md`.

## 7. Upgrades

With the release pipeline, upgrades are a pull of the same image the CI built:

```bash
/opt/crepos/scripts/deploy.sh    # pulls, restarts only if the image changed, rolls back on a failed health check
```

Rollback: `IMAGE=localhost/crepos:prev /opt/crepos/scripts/deploy.sh`, or
restore per `docs/backup.md` §Restore procedure. `docs/homelab.md` covers the
timer that runs this hourly.

## Troubleshooting

- **`overlayfs` / `copy-up` errors** — the LXC is missing `nesting=1`; check
  `pct config <CTID>`.
- **`Permission denied` writing `/data`** — `chown 1000:1000 data backups`.
- **403 on POSTs** — `CREPOS_BASE_URL` doesn't match the URL in the browser;
  fix the env, restart.
- **`podman pull ... unauthorized` from the deploy timer, but the same pull
  works in a shell** — the credentials live in `$XDG_RUNTIME_DIR/containers/`
  (a session tmpfs the unit never sees). Log in with
  `--authfile /opt/crepos/ghcr-auth.json`; `docs/homelab.md` §Registry
  credentials explains it.
- **A 401 on `POST /auth/login` that appears only from one host** — the app
  has a single credential path, so compare the request bodies with
  `scripts/smoke-test.sh`; nested shell quoting is the usual culprit.
- **serve refuses to start** — it names the missing variable and the fix; set
  `CREPOS_BASE_URL`, `CREPOS_SECRET_KEY` and `CREPOS_CURRENCY` (3-letter ISO
  code, required — there is no default). With `CREPOS_BACKUP_DIR` set, it must
  be an existing writable directory, `CREPOS_BACKUP_CADENCE` must be `daily` or
  `hourly`, and `CREPOS_OFFSITE` requires `rsync` on the container's PATH —
  each failure names the variable and the fix.
- **healthcheck unhealthy** — the image healthcheck and the port map both
  assume 8000; if you set a different port in `CREPOS_BASE_URL`, change the
  mapping to match.
