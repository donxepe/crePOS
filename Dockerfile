# syntax=docker/dockerfile:1
# crePOS container image — deployment shape fixed by 002-db-backup research R1:
# one uvicorn process, one SQLite file (WAL), config entirely from the
# environment. Built for Docker/Podman inside an unprivileged LXC on Proxmox
# (docs/deployment-lxc.md).

FROM python:3.13.18-slim

# Exact patch pin matches mise.toml [tools] python = "3.13.18".
ENV PYTHONPATH=/app/src \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Install ONLY from the pinned requirements.txt (constitution §Tooling &
# Environment). --no-deps keeps the resolver from drifting off the pins.
COPY requirements.txt .
RUN pip install --no-deps -r requirements.txt

COPY src src

# Unprivileged runtime user; bind-mounted volumes must be owned by this uid
# (1000) — see docs/deployment-lxc.md.
RUN useradd --create-home --shell /bin/bash crepos \
    && chown -R crepos:crepos /app
USER crepos

EXPOSE 8000

# ENTRYPOINT is the CLI; CMD defaults to `serve`. `serve` refuses to start
# without CREPOS_BASE_URL / CREPOS_SECRET_KEY and names the fix; --host
# 0.0.0.0 overrides the bind host so the container is reachable outside the
# LXC. Admin commands run as e.g. `docker compose run --rm crepos init`.
ENTRYPOINT ["python", "-m", "app.cli"]
CMD ["serve", "--host", "0.0.0.0"]

# `/` redirects to the sign-in page when logged out; urllib follows the
# redirect and fails only if the app is down or erroring.
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/')"]
