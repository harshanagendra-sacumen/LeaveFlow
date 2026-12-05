#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
FRONTEND_DIR="$ROOT_DIR/frontend"
export PATH="$HOME/.local/bin:$PATH"

set -a
. "$ROOT_DIR/.env"
set +a

E2E_DB="leaveflow_phase10_e2e"
E2E_OWNER_URL="postgresql+psycopg://lf_owner:${PG_OWNER_PASSWORD}@127.0.0.1:55433/${E2E_DB}"
E2E_APP_URL="postgresql+psycopg://lf_api:${PG_APP_PASSWORD}@127.0.0.1:55433/${E2E_DB}"
E2E_PORT="${E2E_PORT:-8020}"

cleanup() {
  if [[ -n "${SERVER_PID:-}" ]]; then
    kill "$SERVER_PID" 2>/dev/null || true
    wait "$SERVER_PID" 2>/dev/null || true
  fi
  (
    cd "$ROOT_DIR"
    docker compose exec -T db-test psql -U lf_owner -d leaveflow_test -c "DROP DATABASE IF EXISTS ${E2E_DB};" >/dev/null 2>&1 || true
  )
}
trap cleanup EXIT

cd "$ROOT_DIR"
docker compose --profile test up -d --wait db-test
docker compose exec -T db-test psql -v ON_ERROR_STOP=1 -U lf_owner -d leaveflow_test -c "DROP DATABASE IF EXISTS ${E2E_DB};"
docker compose exec -T db-test createdb -U lf_owner "${E2E_DB}"
docker compose exec -T db-test psql -v ON_ERROR_STOP=1 -U lf_owner -d "${E2E_DB}" -c "REVOKE CREATE ON SCHEMA public FROM PUBLIC; GRANT USAGE ON SCHEMA public TO lf_api; GRANT CONNECT ON DATABASE ${E2E_DB} TO lf_api;"

MIGRATION_DATABASE_URL="$E2E_OWNER_URL" uv run alembic upgrade head
docker compose exec -T db-test psql -v ON_ERROR_STOP=1 -U lf_owner -d "${E2E_DB}" < db/grants.sql

DATABASE_URL="$E2E_APP_URL" uv run python -m app.admin seed-demo
export E2E_MIRA_TOKEN
export E2E_SAM_TOKEN
export E2E_LEE_TOKEN
export E2E_KIM_TOKEN
E2E_MIRA_TOKEN=$(DATABASE_URL="$E2E_APP_URL" uv run python -m app.admin issue-token --employee-id 11)
E2E_SAM_TOKEN=$(DATABASE_URL="$E2E_APP_URL" uv run python -m app.admin issue-token --employee-id 10)
E2E_LEE_TOKEN=$(DATABASE_URL="$E2E_APP_URL" uv run python -m app.admin issue-token --employee-id 20)
E2E_KIM_TOKEN=$(DATABASE_URL="$E2E_APP_URL" uv run python -m app.admin issue-token --employee-id 30)

cd "$FRONTEND_DIR"
npm run build

cd "$ROOT_DIR"
LEAVEFLOW_STATIC_DIR="$FRONTEND_DIR/dist" DATABASE_URL="$E2E_APP_URL" \
  LEAVEFLOW_AGENT_PROVIDER="scripted" \
  LEAVEFLOW_AGENT_REQUIRE_CONFIRMATION="true" \
  uv run uvicorn app.main:app --host 127.0.0.1 --port "$E2E_PORT" >/tmp/leaveflow_e2e.log 2>&1 &
SERVER_PID=$!

for _ in $(seq 1 40); do
  if curl -fsS "http://127.0.0.1:${E2E_PORT}/health/ready" >/dev/null 2>&1; then
    break
  fi
  sleep 0.2
done

cd "$FRONTEND_DIR"
export E2E_BASE_URL="http://127.0.0.1:${E2E_PORT}"
npx playwright test --reporter=list
