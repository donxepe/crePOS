#!/usr/bin/env bash
# crePOS homelab deploy: pull the latest image from GHCR and restart the
# quadlet-managed container, but only when the image actually changed.
#
# Layout expected (created by docs/homelab.md):
#   /opt/crepos/.env            runtime config (CREPOS_BASE_URL, SECRET_KEY, ...)
#   /opt/crepos/data/           SQLite file (local block storage, never NFS)
#   /opt/crepos/backups/        the app's own snapshots, mounted at /backups/crepos
#   /opt/crepos/ghcr-auth.json  persistent registry credentials (mode 600)
#
# The container is owned by systemd through a quadlet unit
# (/etc/containers/systemd/crepos.container -> crepos.service). This script
# renders that unit, so the image reference the unit runs lives here. A deploy
# must never spawn conmon inside the oneshot deploy unit: the container would
# land in that unit's cgroup and systemd kills it once the script exits.
#
# Run as root (or a user with podman access). Idempotent: if the pulled digest
# equals the running image's digest, it exits without touching anything.
set -euo pipefail

IMAGE=${IMAGE:-ghcr.io/donxepe/crepos:latest}
NAME=crepos
DIR=/opt/crepos
PORT=8000
UNIT=crepos.service
UNIT_FILE=/etc/containers/systemd/crepos.container
PREV_TAG=localhost/crepos:prev
# `podman login` normally writes $XDG_RUNTIME_DIR/containers/auth.json, which
# is an ephemeral tmpfs the systemd unit does not get (no session, empty
# environment) — pulling then falls back to anonymous and GHCR answers 401.
# Point every pull at a persistent copy instead: `podman login --authfile
# "$AUTHFILE" ghcr.io` or `install -m 600 <existing auth.json> "$AUTHFILE"`.
AUTHFILE=${AUTHFILE:-$DIR/ghcr-auth.json}

log() { echo "[deploy] $(date -u +%FT%TZ) $*"; }
die() { echo "[deploy] ERROR: $*" >&2; exit 1; }

[ -f "$DIR/.env" ] || die "missing $DIR/.env — see docs/homelab.md"
mkdir -p "$DIR/data" "$DIR/backups"
chown -R 1000:1000 "$DIR/data" "$DIR/backups"

PULL_AUTH=()
if [ -f "$AUTHFILE" ]; then
  PULL_AUTH=(--authfile "$AUTHFILE")
else
  log "WARNING: $AUTHFILE not found — pulling anonymously (a private package will 401)"
fi

# Full 64-hex image ID, or nothing when the reference does not resolve.
# Do NOT use `podman images --format '{{.ID}}'` here: it prints the 12-char
# short ID, once per tag, while `.Image` below is the full ID — comparing the
# two never matches and every run would redeploy.
image_id_of() { podman image inspect --format '{{.Id}}' "$1" 2>/dev/null || true; }

render_unit() {  # $1 = image reference the unit must run
  cat > "$UNIT_FILE" <<EOF
# crePOS container, owned by systemd via quadlet (podman 5).
# Written by /opt/crepos/scripts/deploy.sh — edit the script and re-run it
# rather than editing this file, or the next deploy overwrites your change.
[Unit]
Description=crePOS (containerised POS)
Documentation=file:/opt/crepos/README.md
Wants=network-online.target
After=network-online.target

[Container]
ContainerName=$NAME
Image=$1
PublishPort=$PORT:$PORT
Volume=$DIR/data:/data
Volume=$DIR/backups:/backups/crepos
EnvironmentFile=$DIR/.env
HealthInterval=30s
HealthRetries=3

[Service]
Restart=always
TimeoutStartSec=180

[Install]
WantedBy=multi-user.target
EOF
  chmod 644 "$UNIT_FILE"
  systemctl daemon-reload
}

healthy() {
  for _ in $(seq 1 12); do
    # -L: `/` answers 303 to the sign-in page when logged out; without it the
    # status is 3xx and a healthy app would look dead.
    if curl -fsSL -o /dev/null "http://127.0.0.1:$PORT/" -w '%{http_code}' | grep -q '^2'; then
      return 0
    fi
    sleep 2
  done
  return 1
}

case "$IMAGE" in
  localhost/*|*/crepos:prev)
    log "$IMAGE is a local image reference; skipping the pull"
    ;;
  *)
    log "pulling $IMAGE"
    podman pull "${PULL_AUTH[@]}" "$IMAGE" >/dev/null
    ;;
esac
WANT_ID=$(image_id_of "$IMAGE")
[ -n "$WANT_ID" ] || die "cannot read the image ID of $IMAGE after pulling it"

# An imperative `podman run` container (pre-quadlet installs) keeps the name
# and makes the unit fail to start. Trust the systemd label, not `is-active`:
# the unit is briefly `activating` during a restart and the container is very
# much alive then.
if podman container exists "$NAME"; then
  OWNER=$(podman inspect "$NAME" --format '{{index .Config.Labels "PODMAN_SYSTEMD_UNIT"}}' 2>/dev/null || true)
  if [ "$OWNER" != "$UNIT" ]; then
    log "removing an unmanaged container named $NAME (the quadlet unit owns it now)"
    podman rm -f "$NAME" >/dev/null
  fi
fi

RUNNING_ID=$(podman inspect "$NAME" --format '{{.Image}}' 2>/dev/null || true)

if [ "$WANT_ID" = "$RUNNING_ID" ] && grep -qx "Image=$IMAGE" "$UNIT_FILE" 2>/dev/null; then
  log "already running $IMAGE ($WANT_ID); nothing to do"
  exit 0
fi

# Keep the previous image under a stable tag so rollback is one command.
if [ -n "$RUNNING_ID" ]; then
  podman tag "$RUNNING_ID" "$PREV_TAG" 2>/dev/null || true
  log "previous image tagged $PREV_TAG ($RUNNING_ID)"
fi

render_unit "$IMAGE"
log "restarting $UNIT on $IMAGE"
# Blocking on purpose: the quadlet unit is Type=notify, so this returns once
# the container is up — a --no-block restart would let the health check hit
# the container that is still shutting down and report a false success.
systemctl restart "$UNIT" >/dev/null 2>&1 || true
if healthy; then
  podman image prune -f >/dev/null 2>&1 || true
  log "deployed $IMAGE successfully (health check passed)"
  exit 0
fi

log "ERROR: health check failed for $IMAGE — rolling back to $PREV_TAG"
if podman image exists "$PREV_TAG"; then
  render_unit "$PREV_TAG"
  systemctl restart "$UNIT" >/dev/null 2>&1 || true
  if healthy; then
    log "rolled back to $PREV_TAG; investigate the new build before retrying"
  else
    log "FATAL: rollback also unhealthy — manual intervention required"
  fi
else
  log "FATAL: no $PREV_TAG tag to roll back to"
fi
exit 1
