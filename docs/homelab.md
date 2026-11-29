# Homelab deployment (LAN testing)

## How the pipeline works

- Every merge to `main` runs `.github/workflows/release.yml`, which builds the
  image and pushes it to **`ghcr.io/donxepe/crepos`** tagged `:latest` and
  `:latest` and `:<commit-sha>`. No secrets to configure — `GITHUB_TOKEN`
  has write access to the package.
- Your homelab machine pulls and recreates via `scripts/deploy.sh`, on a timer
  or on demand. Nothing on the lab needs the source repo.
- First-time package visibility: GHCR packages start **private**. Either make
  it public, or grant your lab user access (GHCR → package settings), or keep
  it private and log in with a GitHub PAT that has `read:packages`.

## LAN access

The app serves plain HTTP on `8000`; for LAN testing that is fine — skip TLS
until it leaves the lab.

- Set `CREPOS_BASE_URL` to the address you actually type in the browser, e.g.
  `http://192.168.1.50:8000`. The origin guard rejects state-changing requests
  whose `Origin` doesn't match, so `localhost` here will break the UI when
  accessed by IP.
- The container binds `0.0.0.0` (Dockerfile CMD), so no extra config is needed
  to make it reachable from your LAN.
- Keep `/opt/crepos/data` on local block storage — never NFS (SQLite WAL).

## Manual deploy

```bash
/opt/crepos/scripts/deploy.sh        # pull latest, recreate, verify, auto-rollback
```

## Automated deploy (timer)

```ini
# /etc/systemd/system/crepos-deploy.service
[Unit]
Description=Pull and redeploy crePOS from GHCR
[Service]
Type=oneshot
ExecStart=/opt/crepos/scripts/deploy.sh

# /etc/systemd/system/crepos-deploy.timer
[Unit]
Description=Hourly crePOS deploy check
[Timer]
OnBootSec=5min
OnUnitActiveSec=1h
RandomSleep=15m
[Install]
WantedBy=timers.target
```

```bash
systemctl enable --now crepos-deploy.timer
```

The script is a no-op when the digest hasn't changed, so a timer is cheap.
If you prefer webhook-triggered deploys, point a runner or a small webhook
listener at the same script.

## Rollback

```bash
podman rm -f crepos
podman run -d --name crepos --env-file /opt/crepos/.env -p 8000:8000 \
  -v /opt/crepos/data:/data -v /opt/crepos/backups:/backups/crepos \
  --restart=always crepos:prev
```

Or pin an exact SHA: `podman pull ghcr.io/donxepe/crepos:<sha>`.

## First-time setup

Use `docs/homelab-agent-prompt.md` to drive your homelab agent, or do it by
hand: create `/opt/crepos/{data,backups}`, write `.env` from
`.env.example`, `podman login ghcr.io`, run `scripts/deploy.sh`, then
initialize the database as in `docs/deployment-lxc.md` §4.
