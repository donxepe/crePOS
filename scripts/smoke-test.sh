#!/usr/bin/env bash
# End-to-end smoke test for a running crePOS instance.
#
#   CREPOS_PASSWORD=... ./scripts/smoke-test.sh http://192.168.1.112:8000
#
# Exercises the paths a browser takes: sign-in, the authenticated pages and
# `/api/backup/status` (which tolerates a `not-configured` kitchen), the
# Origin guard and one deliberate bad password. Exits non-zero on the first
# unexpected answer, so it can gate a deploy or a cron watchdog.
#
# It sends the same bytes from wherever you run it — run it from a second host
# when a login "works here but not there", because the app has exactly one
# credential path and a per-path 401 therefore means the request, not the
# server, differs. Never echo the password: build the JSON with python3.
set -euo pipefail

BASE=${1:-http://127.0.0.1:8000}
BASE=${BASE%/}
USER_NAME=${CREPOS_USER:-admin}
PW=${CREPOS_PASSWORD:?set CREPOS_PASSWORD to the admin password}
JAR=$(mktemp "${TMPDIR:-/tmp}/crepos-smoke.XXXXXX")
trap 'rm -f "$JAR"' EXIT
FAILED=0

json() {  # json <login_name> <password>, built safely
  python3 -c 'import json,sys; print(json.dumps({"login_name": sys.argv[1], "password": sys.argv[2]}))' "$1" "$2"
}

check() {  # check <label> <expected> <actual> [body]
  if [ "$2" = "$3" ]; then
    printf '  PASS  %-34s %s\n' "$1" "$3"
  else
    printf '  FAIL  %-34s expected %s, got %s\n' "$1" "$2" "$3"
    [ $# -ge 4 ] && printf '        body: %s\n' "$4"
    FAILED=1
  fi
}

code() {  # code <method> <path> [json-body] [origin]
  local method=$1 path=$2 body=${3:-} origin=${4:-$BASE}
  local args=(-s -c "$JAR" -b "$JAR" -o /tmp/crepos-smoke.body -w '%{http_code}' -X "$method"
              -H "Origin: $origin")
  [ -n "$body" ] && args+=(-H 'Content-Type: application/json' --data-binary "$body")
  curl "${args[@]}" "$BASE$path"
}

echo "crePOS smoke test against $BASE (user $USER_NAME)"

check 'GET / redirects to a page' 200 "$(curl -s -o /dev/null -L -w '%{http_code}' "$BASE/")"

LOGIN_BODY=$(json "$USER_NAME" "$PW")
check 'POST /auth/login' 200 "$(code POST /auth/login "$LOGIN_BODY")" "$(cat /tmp/crepos-smoke.body)"

for path in /stock /recipes /production /reports /auth/me; do
  check "GET $path (signed in)" 200 "$(code GET "$path")" "$(cat /tmp/crepos-smoke.body)"
done

# The backup status endpoint answers 200 for every working kitchen, and a
# kitchen with no CREPOS_BACKUP_DIR reports `not-configured` — a valid 200
# state — so a disabled backup directory still passes this check.
check 'GET /api/backup/status (signed in)' 200 "$(code GET /api/backup/status)" "$(cat /tmp/crepos-smoke.body)"

check 'wrong password refused' 401 "$(code POST /auth/login "$(json "$USER_NAME" 'definitely-not-the-password')")" "$(cat /tmp/crepos-smoke.body)"
check 'Origin guard blocks a foreign Origin' 401 \
  "$(code POST /auth/login "$LOGIN_BODY" http://example.invalid)" "$(cat /tmp/crepos-smoke.body)"

rm -f /tmp/crepos-smoke.body
if [ "$FAILED" -ne 0 ]; then
  echo "smoke test FAILED"
  exit 1
fi
echo "smoke test OK"
