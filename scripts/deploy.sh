#!/usr/bin/env bash
# crePOS homelab deploy: pull the latest image from GHCR, recreate the
# container, verify health, and roll back to the previous image on failure.
#
# Layout expected (created by docs/homelab.md):
#   /opt/crepos/.env        runtime config (CREPOS_BASE_URL, SECRET_KEY, ...)
#   /opt/crepos/data/       SQLite file (local block storage, never NFS)
#   /opt/crepos/backups/    the app's own snapshots, mounted at /backups/crepos
#
# Run as root (or a user with podman access). Idempotent: if the pulled
# digest equals the running image, it exits without touching anything.
set -euo pipefail

IMAGE=ghcr.io/donxepe/crepos:latest
NAME=crepos
DIR=/opt/crepos
PORT=8000

log() { echo "[deploy] $(date -u +%FT%TZ) $*"; }

[ -f "$DIR/.env" ] || { echo "missing $DIR/.env — see docs/homelab.md" >&2; exit 1; }
mkdir -p "$DIR/data" "$DIR/backups"
chown -R 1000:1000 "$DIR/data" "$DIR/backups"

log "pulling $IMAGE"
podman pull "$IMAGE"

CURRENT=$(podman images --format '{{.ID}}' ghcr.io/donxepe/crepos:latest)
RUNNING=$(podman inspect "$NAME" --format '{{.Image}}' 2>/dev/null || echo none)

if [ "$CURRENT" = "$RUNNING" ]; then
  log "already running the latest image ($CURRENT); nothing to do"
  exit 0
fi

# Keep the previous image under a stable tag so rollback is one command.
if [ -n "$RUNNING" ] && [ "$RUNNING" != none ]; then
  podman tag "$RUNNING" crepos:prev
  log "previous image tagged crepos:prev ($RUNNING)"
fi

recreate() {
  local image=$1
  podman rm -f "$NAME" 2>/dev/null || true
  podman run -d --name "$NAME" \
    --env-file "$DIR/.env" \
    -p "$PORT:$PORT" \
    -v "$DIR/data:/data" \
    -v "$DIR/backups:/backups/crepos" \
    --restart=always \
    "$image"
}

healthy() {
  for _ in $(seq 1 12); do
    if curl -fsS -o /dev/null "http://127.0.0.1:$PORT/" -w '%{http_code}' | grep -q '^2'; then
      return 0
    fi
    sleep 5
  done
  return 1
}

log "recreating $NAME from $IMAGE"
recreate "$IMAGE"
if healthy; then
  podman image prune -f >/dev/null 2>&1 || true
  log "deployed $IMAGE successfully (health check passed)"
  exit 0
fi

log "ERROR: health check failed for $IMAGE — rolling back to crepos:prev"
if podman image exists crepos:prev; then
  recreate "crepos:prev"
  if healthy; then
    log "rolled back to crepos:prev; investigate the new build before retrying"
  else
    log "FATAL: rollback also unhealthy — manual intervention required"
  fi
else
  log "FATAL: no crepos:prev tag to roll back to"
fi
exit 1
