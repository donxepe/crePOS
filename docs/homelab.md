# Homelab deployment (LAN testing)

## How the pipeline works

- Every merge to `main` runs `.github/workflows/release.yml`, which builds the
  image and pushes it to **`ghcr.io/donxepe/crepos`** tagged `:latest` and
  `:latest` and `:<commit-sha>`. No secrets to configure — `GITHUB_TOKEN`
  has write access to the package.
- Your homelab machine pulls and restarts the container via
  `scripts/deploy.sh`, on a timer or on demand. Nothing on the lab needs the
  source repo, and the script only touches the container when the image ID
  actually changed.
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

## Container lifecycle: a quadlet unit

The container is owned by systemd, not by the deploy script. `deploy.sh`
renders `/etc/containers/systemd/crepos.container`, and the quadlet generator
turns it into `crepos.service` (podman 5; `enable` is implied by the unit's
`[Install]` section, so do not `systemctl enable` a generated unit).

```ini
# /etc/containers/systemd/crepos.container — rendered by deploy.sh
[Unit]
Description=crePOS (containerised POS)
Wants=network-online.target
After=network-online.target

[Container]
ContainerName=crepos
Image=ghcr.io/donxepe/crepos:latest
PublishPort=8000:8000
Volume=/opt/crepos/data:/data
Volume=/opt/crepos/backups:/backups/crepos
EnvironmentFile=/opt/crepos/.env
HealthInterval=30s
HealthRetries=3

[Service]
Restart=always
TimeoutStartSec=180

[Install]
WantedBy=multi-user.target
```

Why not `podman run` from the deploy script? Because a `Type=oneshot` service
puts every process it spawns in its own cgroup: the container's `conmon`
lands there, and once the script exits systemd SIGKILLs the container it just
deployed. The unit above starts at boot and restarts on crash, and
`systemctl restart crepos.service` is the only way anything restarts it.

```bash
systemctl status crepos.service      # is it up, and since when
journalctl -u crepos.service -f      # app log
podman logs crepos                   # same log, podman's view
```

## Manual deploy

```bash
/opt/crepos/scripts/deploy.sh        # pull latest, restart if changed, verify, auto-rollback
```

`IMAGE=localhost/crepos:dev ./deploy.sh` pins a locally built image instead of
the GHCR tag; the pull is skipped for `localhost/*` references.

## Automated deploy (timer)

```ini
# /etc/systemd/system/crepos-deploy.service
[Unit]
Description=crePOS deploy (pull latest image, restart the quadlet unit, health-check, rollback on failure)
After=network-online.target
Wants=network-online.target
[Service]
Type=oneshot
ExecStart=/opt/crepos/scripts/deploy.sh
TimeoutStartSec=600

# /etc/systemd/system/crepos-deploy.timer
[Unit]
Description=Hourly crePOS deploy check
[Timer]
OnCalendar=hourly
RandomSleep=15m
Persistent=true
[Install]
WantedBy=timers.target
```

```bash
systemctl enable --now crepos-deploy.timer
```

The script is a strict no-op when the image ID hasn't changed (≈1 s: one
pull, one comparison), so an hourly timer is cheap. If you prefer
webhook-triggered deploys, point a runner or a small webhook listener at the
same script.

### Registry credentials must outlive a login session

`podman login ghcr.io` writes to `$XDG_RUNTIME_DIR/containers/auth.json`
(`/run/user/0/...`), which is a tmpfs that only exists while a session does.
A systemd unit gets no session and an empty environment, so podman looks in
`/run/containers/0/auth.json`, finds nothing, pulls anonymously, and GHCR
answers `unauthorized` — the deploy fails even though `podman pull` works in
your shell. Keep a persistent copy and always pass it:

```bash
podman login --authfile /opt/crepos/ghcr-auth.json ghcr.io   # or: install -m 600 <existing auth.json> /opt/crepos/ghcr-auth.json
```

`deploy.sh` uses `--authfile "${AUTHFILE:-/opt/crepos/ghcr-auth.json}"` and
warns instead of dying when it is missing (public packages still work).

## Rollback

`deploy.sh` tags the image it replaces as `localhost/crepos:prev` and rolls
back to it automatically when the new build fails its health check. To go back
by hand:

```bash
IMAGE=localhost/crepos:prev /opt/crepos/scripts/deploy.sh   # restart on the previous image
```

Or pin an exact SHA: `IMAGE=ghcr.io/donxepe/crepos:<sha> /opt/crepos/scripts/deploy.sh`.

## First-time setup

Use `docs/homelab-agent-prompt.md` to drive your homelab agent, or do it by
hand: create `/opt/crepos/{data,backups}`, write `.env` from `.env.example`,
`podman login --authfile /opt/crepos/ghcr-auth.json ghcr.io`, run
`scripts/deploy.sh` (it renders the quadlet unit and starts it), then
initialize the database as in `docs/deployment-lxc.md` §4. The database
initializer rewrites the file, so restart the unit afterwards
(`systemctl restart crepos.service`) before relying on the app.

## Troubleshooting

Run `scripts/smoke-test.sh` first — it exercises sign-in, the authenticated
pages, a wrong password and the Origin guard, and it prints the status of each:

```bash
CREPOS_PASSWORD=... ./scripts/smoke-test.sh http://192.168.1.112:8000
```

**A login works from one host and 401s from another.** The app has exactly one
credential path (`authenticate()` in `src/app/auth.py`): a 401 is the same
message for "no such account" and "wrong password", and the response body is
identical whichever port or forward the request came through. A split between
two source paths therefore means the *request* differs — almost always the
password mangled by nested shell quoting (`ssh ... "pct exec 112 -- curl
-d '{\"password\":\"...\"}'"`), not the server. Compare the bodies with the
smoke test rather than curl one-liners, and check `podman logs crepos` for the
status of each attempt.

