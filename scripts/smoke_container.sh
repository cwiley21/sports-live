#!/usr/bin/env bash
# Local container smoke test on a throwaway Postgres 17. Never touches the live DB.
set -u
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")/.."

SUF="$$"
NET="nfl-smoke-net-$SUF"
PG="nfl-smoke-pg-$SUF"
API="nfl-smoke-api-$SUF"
IMG="nfl-live-api:smoke"
ORIGIN="https://smoke.example.invalid"
FAILS=0

cleanup() {
  docker rm -f "$API" "$PG" >/dev/null 2>&1
  docker network rm "$NET" >/dev/null 2>&1
}
trap cleanup EXIT

pass() { echo "PASS: $1"; }
fail() { echo "FAIL: $1"; FAILS=$((FAILS+1)); }
check() { # name, command...
  local name="$1"; shift
  if "$@"; then pass "$name"; else fail "$name"; finish; fi
}
finish() {
  if [ "$FAILS" -ne 0 ]; then
    echo "SMOKE TEST FAILED ($FAILS)"; docker logs --tail 40 "$API" 2>&1 | tail -40
    exit 1
  fi
}

PY=".venv/Scripts/python.exe"
[ -x "$PY" ] || PY="python3"
PGPASS=$($PY -c "import secrets; print(secrets.token_hex(12))")
JWT=$($PY -c "import secrets; print(secrets.token_urlsafe(48))")
SCHEME="postgresql"
DBURL="${SCHEME}://smoke:${PGPASS}@${PG}:5432/smoke"

docker build -q -t "$IMG" . >/dev/null || { echo "FAIL: build"; exit 1; }
pass "image build"

docker network create "$NET" >/dev/null || exit 1
docker run -d --name "$PG" --network "$NET" -e POSTGRES_USER=smoke -e POSTGRES_PASSWORD="$PGPASS" \
  -e POSTGRES_DB=smoke postgres:17 >/dev/null || exit 1
for i in $(seq 1 60); do
  docker exec "$PG" pg_isready -U smoke -d smoke >/dev/null 2>&1 && break
  sleep 1
done
sleep 2

export DATABASE_URL="$DBURL"
docker run --rm --network "$NET" -e DATABASE_URL --entrypoint alembic "$IMG" upgrade head >/dev/null 2>&1
CUR=$(docker run --rm --network "$NET" -e DATABASE_URL --entrypoint alembic "$IMG" current 2>&1)
check "alembic at head" bash -c "echo '$CUR' | grep -q '(head)'"

docker run -d --name "$API" --network "$NET" -p 127.0.0.1:18080:8080 \
  -e DATABASE_URL -e ENVIRONMENT=production -e PORT=8080 -e JWT_SECRET_KEY="$JWT" \
  -e FRONTEND_URL="$ORIGIN" -e CORS_ORIGINS="[\"$ORIGIN\"]" \
  -e NFLVERSE_ENABLED=false -e SPORTRADAR_ENABLED=false -e NBA_STATS_ENABLED=false \
  "$IMG" >/dev/null || exit 1

BODY=""
for i in $(seq 1 60); do
  BODY=$(curl -s -m 3 -w '\n%{http_code}' http://127.0.0.1:18080/health 2>/dev/null) && \
    [ "$(echo "$BODY" | tail -1)" = "200" ] && break
  sleep 1
done
check "health 200 production" bash -c "echo '$BODY' | tail -1 | grep -q 200 && echo '$BODY' | grep -q '\"environment\":\"production\"'"

HDR=$(curl -s -m 5 -D - -o /dev/null -H "Origin: $ORIGIN" http://127.0.0.1:18080/auth/providers | tr -d '\r')
check "CORS header" bash -c "echo '$HDR' | grep -iq '^access-control-allow-origin: $ORIGIN\$'"

CODE=$(curl -s -m 5 -o /dev/null -w '%{http_code}' http://127.0.0.1:18080/my-predictions)
check "my-predictions 401" test "$CODE" = "401"

check "writable exports" docker exec "$API" sh -c "touch /app/exports/.w && rm /app/exports/.w"

docker run --rm --network "$NET" -e DATABASE_URL -e SPORTRADAR_ENABLED=false --entrypoint sh "$IMG" \
  -c 'exec python -m src.admin --db-url "$DATABASE_URL" purge-sportradar --yes' >/dev/null 2>&1
PURGE_RC=$?
check "purge-sportradar rehearsal exit 0" test "$PURGE_RC" -eq 0

START=$(date +%s)
docker stop -t 30 "$API" >/dev/null
ELAPSED=$(( $(date +%s) - START ))
check "stop under 20s (${ELAPSED}s)" test "$ELAPSED" -lt 20
check "clean shutdown log" bash -c "docker logs '$API' 2>&1 | grep -q 'Application shutdown complete'"

finish
echo "SMOKE TEST PASSED"
