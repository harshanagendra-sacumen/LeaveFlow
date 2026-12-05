# LeaveFlow Backend Design Note

## Architecture Overview

LeaveFlow is a backend-first FastAPI service backed by PostgreSQL 17 using synchronous SQLAlchemy 2.x, Psycopg 3, and Alembic. Business rules, identity resolution, workflow state transitions, and balance updates all execute on the server; the upcoming Phase 8+ frontend consumes the exported `/v1` OpenAPI contract ([openapi.json](openapi.json)).

```
HTTP Client / Swagger UI ──▶ FastAPI Routes (/v1/*, /health/*)
                                   │
                         Bearer Token Extraction
                                   │
                   Service Layer (one transaction per command)
                      ├── authenticate_actor (SHA-256 digest lookup)
                      ├── pure calendar_rules (weekends + HR holidays)
                      ├── row locks (FOR UPDATE + FOR SHARE)
                      └── repositories (SQLAlchemy 2.x + READ COMMITTED)
                                   │
                            PostgreSQL 17 (lf_api)
```

## Key Design Decisions

1. **Separated Database Roles**: Alembic migrations (`0001_core`, `0002_active_overlap`) execute under `lf_owner`. The HTTP API and `app.admin` CLI run as `lf_api`, which has `SELECT/INSERT/UPDATE/DELETE` on business tables, `SELECT` on `alembic_version`, and no DDL privileges in `public`.
2. **Opaque Digest-Only Tokens**: `app.admin issue-token` generates `secrets.token_urlsafe(32)` tokens and stores only their SHA-256 digests in `api_tokens`. Every request resolves the caller inside its transaction and rejects inactive employees (`401`).
3. **Pure Calendar Rules & Workday Snapshots**: `app/calendar_rules.py` computes inclusive working days excluding weekends and `holidays`, rejecting reversed intervals and zero-day requests (`422`). Materialized work dates are stored in `request_workdays` at submission/date-edit time so later holiday edits do not alter existing requests.
4. **Race-Safe Overlap Prevention**: `0002_active_overlap` installs `btree_gist` and `ex_leave_requests_active_dates` (`EXCLUDE USING gist (employee_id WITH =, daterange(start_date, end_date, '[]') WITH &&) WHERE (status IN ('PENDING', 'APPROVED'))`). Concurrent overlapping inserts/edits serialize in PostgreSQL; `23P01` violations are translated to `409 OVERLAPPING_LEAVE` only after rollback, and `40P01` deadlocks retry from transaction start.
5. **Atomic Decisions & Balances**: `decide_leave_request` handles `approve`, `reject`, and `cancel` (`DELETE` delegates to `cancel`) under `READ COMMITTED` by locking the request `FOR UPDATE`, locking actor and owner rows `FOR SHARE` in ascending ID order, debiting annual `balances` in ascending year order with `UPDATE ... WHERE remaining >= charge RETURNING`, and updating `status = 'PENDING'` in the same commit. Any shortfall (`INSUFFICIENT_BALANCE`) rolls back all debits together.
6. **Role-Scoped Reads**: Both list items and totals (`GET /v1/leave-requests`) and detail/balance endpoints enforce identical caller visibility (`employee`: self; `manager`: self + direct reports; `hr`: organization), returning `404` for absent or out-of-scope item reads.
