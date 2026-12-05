# CLAUDE.md

Follow `AGENTS.md`. Work only on the explicitly requested phase, and report exact commands and actual test results.

## Stack

- **Backend & DB**: Python 3.12 (`uv`), FastAPI, Pydantic v2, Uvicorn, PostgreSQL 17, SQLAlchemy 2.x, Psycopg 3, and Alembic (`0001_core`, `0002_active_overlap`).
- **Frontend**: Node 22 (`frontend/.nvmrc`), React 19, TypeScript, and Vite 6 (proxying `/v1` and `/health` to `127.0.0.1:8000`).
- **Testing**: `pytest` + `httpx` (backend/PostgreSQL concurrency) and Playwright + Google Chrome (`frontend/e2e/`).
- **AI-agent status**: No AI-agent or OpenRouter features are implemented yet; OpenRouter/agent integration is planned work only.

## Commands

Run from **repository root** (copy `.env.example` to `.env` for `DATABASE_URL`, `MIGRATION_DATABASE_URL`, `TEST_DATABASE_URL`, `TEST_MIGRATION_DATABASE_URL`, `PG_OWNER_PASSWORD`, `PG_APP_PASSWORD`, `APP_TIMEZONE` and export it):

- Install deps: `uv sync --locked`
- Start PostgreSQL: `docker compose --profile test up -d --wait db db-test`
- Migrate & grant (dev): `uv run alembic upgrade head && docker compose exec -T db psql -v ON_ERROR_STOP=1 -U lf_owner -d leaveflow_dev < db/grants.sql`
- Migrate & grant (test): `MIGRATION_DATABASE_URL="$TEST_MIGRATION_DATABASE_URL" uv run alembic upgrade head && docker compose exec -T db-test psql -v ON_ERROR_STOP=1 -U lf_owner -d leaveflow_test < db/grants.sql`
- Seed / issue token: `uv run python -m app.admin seed-demo` and `uv run python -m app.admin issue-token --employee-id <id>`
- Run API & tests: `uv run uvicorn app.main:app --host 127.0.0.1 --port 8000` and `uv run pytest -v`

Run from **`frontend/`**:

- Install, dev & build: `npm ci`, `npm run dev`, `npm run build`
- E2E tests: `npm run test:e2e`

## Rules

- For core app work, follow `docs/LeaveFlow-Antigravity-Playbook.md`; Phases 1–7 are backend-only.
- For AI-agent work, follow `docs/LeaveFlow-Agent-Technical-Specification.md` when present (separate seven-phase sequence).
- Complete, test, and verify the requested phase, then stop for Harsha's explicit approval before starting the next phase.
- Reuse existing LeaveFlow `/v1` APIs and enforce authentication, roles, and reporting authority on the server.
- Use fictional test data and the isolated test database (`db-test`). Keep credentials, private `.env` files, tokens, private keys, and database dumps out of Git.

## Definition of Done

- Requested deliverables work and relevant checks (`pytest`, `npm run build`, `npm run test:e2e` as scoped) pass after the final edit.
- Report changed files, exact commands, actual results, and any blocked or unverified checks.
- Submit the phase for review and wait for Harsha's explicit approval.


For AI-agent development, follow `docs/LeaveFlow-Agent-Technical-Specification.md`.