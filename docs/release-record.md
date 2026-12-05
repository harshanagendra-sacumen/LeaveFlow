# LeaveFlow Release Record & Five-Minute Demo (Phase 10)

- **Date**: 2026-12-05
- **Scope**: Integrated backend + PostgreSQL 17 + React/TypeScript/Vite frontend release verification
- **Deployment Status**:
  - **Local integrated release rehearsal**: **PASSED** (same-origin `frontend/dist` + FastAPI, fresh migrated PostgreSQL 17, restart persistence, `pg_dump`/`pg_restore`, and Playwright multi-context Chrome E2E tests).
  - **Live production host / HTTPS deployment**: **PENDING** (no remote Linux VPS/managed PostgreSQL host was provisioned in this local environment; production systemd and Nginx TLS configs are ready in [leaveflow-api.service](../deploy/leaveflow-api.service), [nginx-leaveflow.conf](../deploy/nginx-leaveflow.conf), and [runbook.md](runbook.md)).

---

## 1. Release Verification Evidence

1. **Backend test suite** (`uv run pytest -v` against PostgreSQL 17 `leaveflow_test`, role `lf_api`):
   - **29 passed** across Phases 1–10 (`test_health.py`, `test_db_phase2.py`, `test_phase3_auth_hr.py`, `test_phase4_submit_edit.py`, `test_phase5_decisions.py`, `test_phase6_queries_contract.py`), including same-origin static/API precedence verification.
2. **Production frontend build** (`cd frontend && npm run build` via `tsc -b && vite build`):
   - Built `frontend/dist/index.html`, CSS, and JS assets cleanly with zero TypeScript errors.
3. **Browser end-to-end suite** (`cd frontend && npm run test:e2e`, Playwright + Google Chrome `158.0.8127.107` against freshly migrated `leaveflow_phase10_e2e` and same-origin `LEAVEFLOW_STATIC_DIR=frontend/dist` Uvicorn):
   - **1 passed (`leaveflow.spec.ts`)** using separate authenticated browser contexts (`browser.newContext()`) for HR (`Kim`), Employee (`Mira`), Unrelated Manager (`Lee`), and Direct Manager (`Sam`):
     - Verified `/health/live` (`200`), `/health/ready` (`200`, `0002_active_overlap`), `/docs` (`200`), and `/openapi.json` (`200`).
     - Verified HR (`Kim`) holiday creation (`2027-03-19`, `"Spring Founders Holiday"`) visible in Mira's workspace.
     - Verified Mira submitting `2027-01-15..2027-01-19` (`2` chargeable days, `PENDING`, `2027` annual remaining `5`), Sam approving (`APPROVED`, `2027` annual remaining `3`), and Lee seeing an empty scoped queue plus `403` on `/approve`.
     - Verified Mira submitting and cancelling a future request (`2027-04-05..2027-04-06` -> `CANCELLED`, balance unchanged at `3`), status filter visibility in Mira and HR views, session persistence across `page.reload()` via per-tab `sessionStorage`, and `sessionStorage` cleanup on `Sign out`.
4. **Local release rehearsal: restart persistence & `pg_dump`/`pg_restore`** (disposable `leaveflow_phase10_release` + `leaveflow_phase10_restore` on port `8021`):
   - Same-origin `/`, `/health/ready`, `/docs`, and `/openapi.json` returned `HTTP 200`.
   - Mira submitted `2027-01-15..2027-01-19` and Sam approved (`HTTP 200`, `APPROVED`, `remaining: 3`).
   - Stopped and restarted Uvicorn; post-restart `GET /v1/leave-requests/1` returned `HTTP 200` (`APPROVED`) and `GET /v1/employees/11/balances?year=2027` returned `HTTP 200` (`allowance: 5`, `remaining: 3`).
   - `pg_dump` -> `createdb` -> `pg_restore --exit-on-error` -> `db/grants.sql` reproduced `alembic_version = 0002_active_overlap`, `request: (1, 'APPROVED', 10)`, and `balance: (5, 3)` when queried as `lf_api`.

---

## 2. Five-Minute Demo Sequence (Fictional Data)

### Preparation (1 minute)

```bash
cd /home/harsha/Documents/LeaveFlow
set -a; . ./.env; set +a
docker compose up -d --wait db
uv run alembic upgrade head
docker compose exec -T db psql -v ON_ERROR_STOP=1 -U lf_owner -d leaveflow_dev < db/grants.sql
uv run python -m app.admin seed-demo
```

Issue tokens in a private terminal (omit tokens from logs/recordings):

```bash
uv run python -m app.admin issue-token --employee-id 11   # Mira (employee, manager=Sam 10)
uv run python -m app.admin issue-token --employee-id 10   # Sam (direct manager)
uv run python -m app.admin issue-token --employee-id 20   # Lee (unrelated manager)
uv run python -m app.admin issue-token --employee-id 30   # Kim (HR)
```

Start the production-built same-origin app (or Vite dev + Uvicorn):

```bash
cd frontend && npm run build && cd ..
LEAVEFLOW_STATIC_DIR="$PWD/frontend/dist" uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### Live Walkthrough (4 minutes)

1. **HR calendar & directory (Kim `30`)**: Sign in at `http://127.0.0.1:8000` with Kim's token, open **HR Administration**, and show `2027-01-18` (`Founders Day`) plus the seeded org (`Sam 10 -> Mira 11`, `Lee 20 -> Dev 21`, `Kim 30`). Optionally add a holiday and show it appears across roles.
2. **Employee submission & calendar rule (Mira `11`)**: In a second browser context, sign in as Mira, switch **My Yearly Leave Balances** to `2027` (`Annual Leave`: `5` allowance, `5` remaining), and submit `2027-01-15` to `2027-01-19` (`Annual Leave`). Point out that the weekend (`16–17`) and `Founders Day` (`18`) are excluded, leaving **`2` chargeable working days** (`2027-01-15`, `2027-01-19`), status **`PENDING`**, and balance still **`5`**.
3. **Unrelated manager scope (Lee `20`)**: In a third context (or incognito window), sign in as Lee and open **Team Approvals** — Mira's request is invisible (`Dev #21` scope only).
4. **Direct manager approval & atomic debit (Sam `10`)**: Sign in as Sam, open **Team Approvals**, and click **Approve** on Mira's request. Status becomes **`APPROVED`**, and Mira's `2027` Annual Leave balance immediately updates to **`3` remaining**.
5. **Employee refresh, cancellation & filters (Mira `11`)**: Switch back to Mira's context, confirm **`APPROVED`** and **`3` remaining**, submit a future request (`2027-04-05`–`2027-04-06`), click **Cancel** (`CANCELLED`, balance stays `3`), and toggle the `Status` filter (`APPROVED` vs `CANCELLED`).
6. **Health & Swagger (`/docs`, `/health/ready`)**: Open `http://127.0.0.1:8000/docs` and `/health/ready` (`{"status":"ready","alembic_version":"0002_active_overlap"}`).
