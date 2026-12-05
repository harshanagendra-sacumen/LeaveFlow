# LeaveFlow

LeaveFlow is a full-stack leave management system built with **Python 3.12**, **FastAPI**, **Pydantic v2**, **SQLAlchemy 2.x**, **Psycopg 3**, **Alembic**, **PostgreSQL 17**, and a **React + TypeScript + Vite** frontend.

All leave rules, reporting-line authorization, working-day calculations, overlap exclusion constraints, and atomic balance debits run inside PostgreSQL-backed transactions in the backend.

---

## 1. Prerequisites

Ensure the following tools are installed:

- **Python 3.12** (`python3.12 --version`)
- **uv** (`uv --version`)
- **Docker & Docker Compose** (`docker compose version`)
- **Node.js 22** & **npm** (`node -v`, pinned in `frontend/.nvmrc`) — required only for the frontend and Playwright E2E tests; backend setup and `pytest` stay independent of Node.
- **Google Chrome** (`/usr/bin/google-chrome`) — used by the Playwright E2E runner.

---

## 2. Clean-Checkout Environment Setup

From the repository root (`/home/harsha/Documents/LeaveFlow`):

1. Install and verify the locked Python dependencies:

   ```bash
   uv sync --locked
   ```

2. Create `.env` from the fictional local configuration template and export its variables in your shell:

   ```bash
   test -f .env || cp .env.example .env
   set -a
   . ./.env
   set +a
   ```

   > **Tip**: In any new terminal, either run `set -a; . ./.env; set +a` once, or pass `--env-file .env` to `uv run` commands (for example `uv run --env-file .env uvicorn ...`).

   `.env.example` defines:
   - `DATABASE_URL` / `MIGRATION_DATABASE_URL`: development database (`leaveflow_dev` on `127.0.0.1:55432`) using restricted `lf_api` vs schema owner `lf_owner`.
   - `TEST_DATABASE_URL` / `TEST_MIGRATION_DATABASE_URL`: isolated test database (`leaveflow_test` on `127.0.0.1:55433`).
   - `APP_TIMEZONE`: organization IANA timezone for edit/cancellation cutoffs (default `Asia/Kolkata`).

---

## 3. Start PostgreSQL 17, Migrate, Grant, and Seed

1. Start the PostgreSQL 17 containers (include `--profile test` if you will run tests):

   ```bash
   docker compose --profile test up -d --wait db db-test
   ```

2. Apply Alembic schema revisions (`0001_core` and `0002_active_overlap`) as `lf_owner` and apply runtime DML grants for `lf_api`:

   ```bash
   # Development database
   uv run alembic upgrade head
   docker compose exec -T db psql -v ON_ERROR_STOP=1 -U lf_owner -d leaveflow_dev < db/grants.sql

   # Isolated test database
   MIGRATION_DATABASE_URL="$TEST_MIGRATION_DATABASE_URL" uv run alembic upgrade head
   docker compose exec -T db-test psql -v ON_ERROR_STOP=1 -U lf_owner -d leaveflow_test < db/grants.sql
   ```

3. Seed the fictional demo data into `leaveflow_dev` (safe and idempotent to re-run):

   ```bash
   uv run python -m app.admin seed-demo
   ```

   Seeded demo records:
   - **Sam** (`id=10`, `manager`) → manages **Mira** (`id=11`, `employee`, `5` annual days in `2027`)
   - **Lee** (`id=20`, `manager`) → manages **Dev** (`id=21`, `employee`)
   - **Kim** (`id=30`, `hr`)
   - Leave types: `annual`, `sick`, `casual` (`yearly_allowance=5`)
   - Holiday: `2027-01-18` (`Founders Day`)

---

## 4. Run the Application Locally (Development Mode)

### Terminal 1 — Start the FastAPI Backend (`http://127.0.0.1:8000`)

```bash
uv run --env-file .env uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Verify health and interactive API docs:

```bash
curl -fsS http://127.0.0.1:8000/health/live
curl -fsS http://127.0.0.1:8000/health/ready
```

- Swagger UI: `http://127.0.0.1:8000/docs`
- OpenAPI JSON: `http://127.0.0.1:8000/openapi.json`

### Terminal 2 — Start the React/Vite Frontend (`http://127.0.0.1:5173`)

```bash
cd frontend
npm ci
npm run dev
```

Vite serves the UI at **`http://127.0.0.1:5173`** and proxies `/v1` and `/health` requests to `http://127.0.0.1:8000`.

### Terminal 3 — Issue Demo Bearer Tokens

Generate an opaque bearer token for any active employee (only the SHA-256 digest is stored in `api_tokens`):

```bash
uv run --env-file .env python -m app.admin issue-token --employee-id 11  # Mira (Employee)
uv run --env-file .env python -m app.admin issue-token --employee-id 10  # Sam (Mira's Direct Manager)
uv run --env-file .env python -m app.admin issue-token --employee-id 20  # Lee (Dev's Direct Manager)
uv run --env-file .env python -m app.admin issue-token --employee-id 30  # Kim (HR)
```

---

## 5. End-to-End Walkthrough in the Browser

1. **HR calendar setup (Kim, `30`)**:
   - Open `http://127.0.0.1:5173` and sign in with Kim's token.
   - Open **Holidays** in the left sidebar → click **Add holiday** (for example `2027-03-19` `"Spring Founders Holiday"`).
   - Explore **Employees**, **Leave types**, and **All leave requests** in the HR administration section.

2. **Employee leave request (Mira, `11`)**:
   - Open a second browser tab (sessions are stored per tab in `sessionStorage`, so each tab stays signed in across refreshes without overwriting other tabs).
   - Sign in with Mira's token. In **My leave**, switch the balance year to `2027` (`5 of 5 days remaining`).
   - Click **Request leave**, choose `Annual Leave`, `2027-01-15` to `2027-01-19`, and submit.
   - LeaveFlow excludes the weekend (`16–17 Jan`) and `Founders Day` (`18 Jan`), returning **`2 working days`** (`15 Jan 2027`, `19 Jan 2027`) with status **`Pending`** and balance unchanged at `5 of 5 days remaining`.

3. **Unrelated manager isolation (Lee, `20`)**:
   - Sign in as Lee in another tab → **Team approvals** shows no requests from Mira (Lee only sees his direct report Dev).

4. **Direct manager approval (Sam, `10`)**:
   - Sign in as Sam → **Team approvals** shows Mira's `Pending` request (`15–19 Jan 2027`, `2 working days`).
   - Click **Approve** → confirm `"Approve Mira's 2 working days, 15–19 Jan 2027?"`.
   - Status moves to **`Approved`** (visible under **Decided requests**), and Mira's `2027` Annual Leave balance updates atomically to **`3 of 5 days remaining`**.

5. **Employee refresh & future cancellation (Mira, `11`)**:
   - Switch back to Mira's tab (or refresh the page) → Mira sees **`Approved`** and **`3 of 5 days remaining`**.
   - Submit another future request (for example `2027-04-05` to `2027-04-06`) and click **Cancel** to cancel it before its start date (`Cancelled`, balance stays `3`).

---

## 6. Running All Tests & Production Build

Ensure `.env` is exported (`set -a; . ./.env; set +a`) and `db-test` is running (`docker compose --profile test up -d --wait db-test`):

1. **Backend unit, PostgreSQL constraint, and concurrency suite** (`29` tests, using `TEST_DATABASE_URL` and `TEST_MIGRATION_DATABASE_URL`):

   ```bash
   uv run pytest -v
   ```

2. **Frontend TypeScript check & production build**:

   ```bash
   cd frontend
   npm run build
   ```

3. **Playwright multi-role browser E2E suite** (provisions a fresh `leaveflow_phase10_e2e` DB, runs migrations/grants/seed, builds `frontend/dist`, starts same-origin Uvicorn, and runs separate Chrome contexts across `1440px`, `768px`, and `390px` viewports):

   ```bash
   cd frontend
   npm run test:e2e
   ```

---

## 7. Running the Production Same-Origin Build Locally

Serve the built frontend at `/` and route `/v1/*`, `/docs`, `/openapi.json`, and `/health/*` to FastAPI:

```bash
cd frontend && npm run build && cd ..
LEAVEFLOW_STATIC_DIR="$PWD/frontend/dist" uv run --env-file .env uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open **`http://127.0.0.1:8000`** in your browser.

For Linux production deployment with Nginx TLS + systemd, see `deploy/nginx-leaveflow.conf`, `deploy/leaveflow-api.service`, and `docs/runbook.md`.

---

## 8. Backup & Restore Rehearsal (`leaveflow_dev`)

```bash
mkdir -p backups
docker compose exec -T db pg_dump -U lf_owner -d leaveflow_dev -Fc > backups/leaveflow-demo.dump
docker compose exec -T db createdb -U lf_owner leaveflow_restore_check
docker compose exec -T db pg_restore --exit-on-error -U lf_owner -d leaveflow_restore_check < backups/leaveflow-demo.dump
docker compose exec -T db psql -v ON_ERROR_STOP=1 -U lf_owner -d leaveflow_restore_check < db/grants.sql
docker compose exec -T db psql -U lf_owner -d leaveflow_restore_check -c 'SELECT version_num FROM alembic_version;'
```

*(Note: `backups/` is excluded from Git by `.gitignore`.)*

---

## 9. Project Documentation

- API contract & sample payloads: `docs/api-contract.md` and `docs/openapi.json`
- Architecture & PostgreSQL concurrency design note: `docs/design.md`
- One-host service, migration, TLS, backup, and rollback runbook: `docs/runbook.md`, `deploy/leaveflow-api.service`, and `deploy/nginx-leaveflow.conf`
- Backend acceptance evidence (Phase 7): `docs/backend-acceptance.md`
- Release record & five-minute demo script (Phase 10): `docs/release-record.md`
- Claude Code usage log: `docs/claude-code.md`
