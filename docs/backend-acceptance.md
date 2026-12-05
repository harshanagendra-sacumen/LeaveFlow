# LeaveFlow Backend Acceptance Record (Phase 7)

- **Date**: 2026-12-05
- **Status**: **BACKEND READY** (pending Harsha's explicit Phase 7 approval before Phase 8 frontend work)
- **Runtime**: Python `3.12.3`, `uv 0.13.13`, FastAPI `0.165.1`, Pydantic `2.14.4`, SQLAlchemy `2.1.10`, Psycopg `3.3.9`, Alembic `1.20.1`, PostgreSQL `17.12`
- **Revision / Tree Status**: Repository has no `.git` history yet; code/config/docs tree SHA-256 fingerprint (prior to writing this report): `2b200cc6112292ee938b13b6859506fd9857c245421f0c0512ac5068251246f1`.

---

## 1. Acceptance Checklist Evidence

| Check | Evidence & Verified Result |
|---|---|
| **Panel 1 • Overlap** | `tests/test_db_phase2.py::test_partial_exclusion_constraint_inclusive_and_terminal_release`, `tests/test_phase4_submit_edit.py::test_submit_mira_example_validation_overlaps_and_insufficient_balance`, `tests/test_phase4_submit_edit.py::test_concurrent_overlapping_inserts_via_separate_connections` — conflicting active interval returns `409 OVERLAPPING_LEAVE`; two simultaneous inserts on separate PostgreSQL connections yield `[201, 409]`; `REJECTED`/`CANCELLED` release dates. |
| **Panel 2 • Insufficient balance** | `tests/test_phase4_submit_edit.py::test_submit_mira_example_validation_overlaps_and_insufficient_balance` — 6 working days against 5 remaining fails with `409 INSUFFICIENT_BALANCE`; no pending row or debit created. |
| **Panel 3 • Wrong approver** | `tests/test_phase5_decisions.py::test_authorization_approval_debit_and_terminal_transitions` — employee (Mira), unrelated manager (Lee), and HR (Kim) all receive `403 FORBIDDEN`; request remains `PENDING`. |
| **Panel 4 • Simultaneous approval** | `tests/test_phase5_decisions.py::test_two_independent_http_clients_race_to_approve_same_request` — two independent `httpx` clients hitting live Uvicorn yield `[200, 409]`, one `APPROVED` row, and `3` remaining days. |
| **Panel 5 • Calendar** | `tests/test_phase4_submit_edit.py::test_pure_calendar_rules_and_timezone_boundaries` & live HTTP smoke flow — `2027-01-15..2027-01-19` with `2027-01-18` holiday yields `[2027-01-15, 2027-01-19]` (`2` chargeable days). |
| **Panel 6 • Clean start** | Clean-checkout verification in temporary directory (`uv sync --locked` + `uv run pytest -v`) against freshly recreated `db-test` (`PostgreSQL 17.12`): **`28 passed`** (`> 15`); `/docs` (`200`) and `/openapi.json` (`200`) load cleanly. |
| **Remaining core** | Employee/leave-type/holiday/request CRUD, terminal state `409` guards, `APP_TIMEZONE` edit/cancel cutoffs, `DELETE` cancellation reuse, scoped pagination & totals, competing balance debits, and cross-year debit rollback all pass in `tests/test_phase3_auth_hr.py`, `tests/test_phase4_submit_edit.py`, `tests/test_phase5_decisions.py`, and `tests/test_phase6_queries_contract.py`. |
| **PostgreSQL readiness** | Fresh `db-test` recreation, `0001_core` -> `0002_active_overlap` upgrade & downgrade/upgrade rehearsal, `alembic check` (`No new upgrade operations detected`), restricted `lf_api` role (`CREATE TABLE` denied), and `pg_dump` / `pg_restore` into `leaveflow_phase7_restore` verified. |
| **Client handoff** | Two-user HTTP flow on `leaveflow_phase7_verify` (`lf_api`), process restart persistence check (`APPROVED`, `remaining: 3`), and live `/openapi.json` equality against [openapi.json](openapi.json) (`15` paths) verified. |
| **Reproducibility** | [README.md](../README.md), [.env.example](../.env.example), [api-contract.md](api-contract.md), [design.md](design.md), [runbook.md](runbook.md), [leaveflow-api.service](../deploy/leaveflow-api.service), and [claude-code.md](claude-code.md) are present. |

---

## 2. Exact Verification Commands & Actual Results (Secrets Redacted)

1. **Fresh PostgreSQL 17 test container + Alembic migrations + runtime grants**:
   ```bash
   docker compose --profile test rm -sf db-test
   docker compose --profile test up -d --wait db-test
   MIGRATION_DATABASE_URL="$TEST_MIGRATION_DATABASE_URL" uv run alembic upgrade head
   docker compose exec -T db-test psql -v ON_ERROR_STOP=1 -U lf_owner -d leaveflow_test < db/grants.sql
   MIGRATION_DATABASE_URL="$TEST_MIGRATION_DATABASE_URL" uv run alembic current
   ```
   - Result: `0002_active_overlap (head)`, `GRANT` x3.

2. **Clean-checkout locked install & full `pytest` suite**:
   ```bash
   # Executed inside a temporary clean copy excluding .venv, .env, caches
   uv sync --locked
   uv run pytest -v
   ```
   - Result: **`28 passed, 2 warnings in 5.71s`** (`conftest.py` explicitly selects `TEST_DATABASE_URL` / `TEST_MIGRATION_DATABASE_URL`).

3. **Live API two-user HTTP flow, OpenAPI parity & restart persistence** (disposable DB `leaveflow_phase7_verify`, port `8017`, `lf_api` role):
   - `GET /docs` → `HTTP 200`
   - `GET /openapi.json` vs `docs/openapi.json` → `OpenAPI parity OK, paths: 15`
   - Mira (`11`) `POST /v1/leave-requests` (`2027-01-15..2027-01-19`) → `REQ_ID=1`
   - Sam (`10`) `POST /v1/leave-requests/1/approve` → `HTTP 200`, `status: "APPROVED"`, `acted_by: 10`, `chargeable_days: 2`
   - Restarted Uvicorn (`kill` + fresh `uvicorn app.main:app` process):
     - `GET /v1/leave-requests/1` → `HTTP 200`, `status: "APPROVED"`
     - `GET /v1/employees/11/balances?year=2027` → `HTTP 200`, `annual`: `allowance: 5`, `remaining: 3`

4. **Backup & restore rehearsal (`pg_dump` / `pg_restore` into `leaveflow_phase7_restore`)**:
   ```bash
   docker compose exec -T db-test pg_dump -U lf_owner -d leaveflow_phase7_verify -Fc > "$DUMP_FILE"
   docker compose exec -T db-test createdb -U lf_owner leaveflow_phase7_restore
   docker compose exec -T db-test pg_restore --exit-on-error -U lf_owner -d leaveflow_phase7_restore < "$DUMP_FILE"
   docker compose exec -T db-test psql -v ON_ERROR_STOP=1 -U lf_owner -d leaveflow_phase7_restore < db/grants.sql
   ```
   - Verified in restored DB:
     - `alembic_version`: `0002_active_overlap`
     - Constraint present: `ex_leave_requests_active_dates`
     - Queried via `lf_api`: `request: (1, 'APPROVED', 10)`, `balance: (5, 3)`

---

## 3. Unverified / Local-Only Items

- **Remote host / systemd execution**: `deploy/leaveflow-api.service` and `docs/runbook.md` are prepared for a Linux systemd host, but were not installed into `/etc/systemd/system` on a remote production host in this local workspace.
- **Git commit history**: `git init` has not yet been run in `/home/harsha/Documents/LeaveFlow`; tree verification used a SHA-256 manifest instead of a Git commit SHA.
- **Claude Code CLI**: No `claude` CLI runs occurred in Phases 1–7, so `docs/claude-code.md` contains no synthetic entries.
