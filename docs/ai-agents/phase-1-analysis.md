# AI-Agent Phase 1 Analysis: LeaveFlow Backend, Auth, Contract & Gap Inventory

- **Date**: 2026-12-05
- **Phase**: AI-Agent Phase 1 — Analyze LeaveFlow (read-only analysis; application code unchanged)
- **Git Revision**: `ec4c4e3`
- **Alembic Schema Head**: `0002_active_overlap (head)`
- **Target Specification**: [LeaveFlow-Agent-Technical-Specification.md](../LeaveFlow-Agent-Technical-Specification.md)
- **Governing Rules**: [CLAUDE.md](../../CLAUDE.md), [AGENTS.md](../../AGENTS.md)

---

## 1. Current Repository & AI-Agent Implementation Baseline

- **Backend stack**: Python `3.12.3`, FastAPI, Pydantic v2, PostgreSQL `17`, SQLAlchemy `2.x`, Psycopg `3`, Alembic, `uv`, `pytest` (verified in [pyproject.toml](../../pyproject.toml) and [compose.yaml](../../compose.yaml)).
- **Frontend stack**: React/TypeScript/Vite SPA in [frontend/src/](../../frontend/src/App.tsx) communicating with `/v1/*` via [frontend/src/api/client.ts](../../frontend/src/api/client.ts), optionally served same-origin when `LEAVEFLOW_STATIC_DIR` is set ([app/main.py](../../app/main.py#L111-L147)).
- **AI-agent status**: **Not implemented yet.** There is no `app/agents/` package, no `/v1/agent/*` routes, no agent tables in [migrations/versions/](../../migrations/versions/0001_core_core_tables.py), and no OpenRouter/LLM client dependency in [pyproject.toml](../../pyproject.toml).
- **Database identity split**: Schema migrations run under `lf_owner` (`MIGRATION_DATABASE_URL` / `TEST_MIGRATION_DATABASE_URL`); all FastAPI API traffic and tests run under the restricted `lf_api` role (`DATABASE_URL` / `TEST_DATABASE_URL`) granted `SELECT, INSERT, UPDATE, DELETE` on the seven domain tables plus sequence usage and `SELECT` on `alembic_version` ([db/grants.sql](../../db/grants.sql)).

---

## 2. Authentication, Scope & Schema Inventory

### 2.1 Bearer Authentication & Role Checks ([app/auth.py](../../app/auth.py))

| Symbol | Behavior | Error on Failure |
|---|---|---|
| `get_bearer_token` | FastAPI dependency (`_bearer_scheme = HTTPBearer(auto_error=False)`); extracts non-empty `Bearer <token>` without DB access | `401 UNAUTHORIZED` (`Missing or invalid bearer authentication credential`) |
| `authenticate_actor` | Computes `hash_token(raw_token)` (`hashlib.sha256`), queries `api_tokens JOIN employees` via `get_employee_by_token_hash`, enforces `employee.active is True` | `401 INVALID_CREDENTIALS` (`Invalid or inactive authentication credential`) |
| `require_hr` | Checks `actor.role == "hr"` for HR administrative writes | `403 FORBIDDEN` (`HR role is required for this action`) |

Key security properties:
- Raw tokens are never stored in PostgreSQL; only SHA-256 digests (`api_tokens.token_hash`) are stored ([app/auth.py](../../app/auth.py#L23-L25), [app/db/models.py](../../app/db/models.py#L87-L105)).
- Deactivating an employee (`active = False`) immediately invalidates previously issued tokens at `authenticate_actor` (and `decide_leave_request` rechecks `locked_actor.active` under `FOR SHARE`).
- No cookie session, OAuth/JWT flow, refresh token, or CSRF token exists in the backend; the SPA persists the bearer token per browser tab in `window.sessionStorage` (`leaveflow.session.token`, [frontend/src/App.tsx](../../frontend/src/App.tsx#L34-L94)).

### 2.2 PostgreSQL Schema & Constraints ([app/db/models.py](../../app/db/models.py), [migrations/](../../migrations/versions/0001_core_core_tables.py))

1. `employees` (`id` identity start `1000`, `name`, unique normalized `email`, `role` `IN ('employee','manager','hr')`, self-referencing `manager_id` FK with `manager_id IS NULL OR manager_id <> id`, `active`). Note: **no `external_code` or `department` column**, and `name` is not unique.
2. `api_tokens` (`token_hash` PK, `employee_id` FK cascade, `created_at`).
3. `leave_types` (`id` identity start `1000`, unique `code`, `name`, `yearly_allowance >= 0`, `active`).
4. `holidays` (`day` date PK, `label`).
5. `leave_requests` (`id` identity, `employee_id` FK, `leave_type_id` FK, `start_date`, `end_date >= start_date`, nullable `reason`, `status IN ('PENDING','APPROVED','REJECTED','CANCELLED')`, `created_at`, `acted_by` FK, `acted_at` required on non-pending transitions; partial GiST exclusion constraint `ex_leave_requests_active_dates` preventing overlapping `[start_date, end_date]` per `employee_id` while `status IN ('PENDING', 'APPROVED')` from [0002_active_overlap](../../migrations/versions/0002_active_overlap_active_leave_overlap.py)). Note: **no `decision_reason` or `version`/`etag` column**.
6. `request_workdays` (`request_id` FK cascade, `work_date` PK composite) — materialized chargeable dates computed by `compute_workdays` (excludes Sat/Sun and `holidays`, [app/calendar_rules.py](../../app/calendar_rules.py#L31-L59)).
7. `balances` (`employee_id`, `leave_type_id`, `year` composite PK, `allowance >= 0`, `remaining BETWEEN 0 AND allowance`).

### 2.3 Live `/v1/*` & Health Endpoint Inventory ([docs/openapi.json](../openapi.json), [app/routes/](../../app/routes/me.py))

`docs/openapi.json` matches the live FastAPI `/openapi.json` schema (`27` operations across `15` paths):

| Method & Path | `operationId` | Parameters / Request Schema | Response Schema & Code | Who Can Call / Scope |
|---|---|---|---|---|
| `GET /health/live` | `health_live_health_live_get` | None | `200 LivenessResponse` | Public (no auth) |
| `GET /health/ready` | `health_ready_health_ready_get` | None | `200 ReadinessResponse` / `503` | Public (checks DB + `alembic_version`) |
| `GET /v1/me` | `read_me_v1_me_get` | Bearer auth | `200 EmployeeResponse` | Any active user (`employee`, `manager`, `hr`) |
| `GET /v1/employees` | `list_employees_endpoint_v1_employees_get` | None (no query filters/paging) | `200 list[EmployeeResponse]` | `employee`: self; `manager`: self + direct reports; `hr`: all |
| `POST /v1/employees` | `create_employee_endpoint_v1_employees_post` | `EmployeeCreateRequest` | `201 EmployeeResponse` | `hr` only (`403` others; `409 DUPLICATE_EMAIL`, `422 INVALID_MANAGER`) |
| `GET /v1/employees/{employee_id}` | `get_employee_endpoint_v1_employees__employee_id__get` | `employee_id: int` | `200 EmployeeResponse` | Self / direct report (manager) / any (HR); `404` out-of-scope |
| `PATCH /v1/employees/{employee_id}` | `update_employee_endpoint_v1_employees__employee_id__patch` | `employee_id: int`, `EmployeeUpdateRequest` | `200 EmployeeResponse` | `hr` only (`422 REPORTING_CYCLE`, `INVALID_MANAGER`, `409 DUPLICATE_EMAIL`) |
| `DELETE /v1/employees/{employee_id}` | `deactivate_employee_endpoint_v1_employees__employee_id__delete` | `employee_id: int` | `204` (empty body) | `hr` only (`active = False`) |
| `GET /v1/employees/{employee_id}/balances` | `get_employee_balances_endpoint_v1_employees__employee_id__balances_get` | `employee_id: int`, `year?: int (1970..2100)` | `200 EmployeeBalancesResponse` | Self / direct report (manager) / any (HR); `404` out-of-scope |
| `GET /v1/leave-types` | `list_leave_types_endpoint_v1_leave_types_get` | None | `200 list[LeaveTypeResponse]` | Any active user (returns active + retired types) |
| `POST /v1/leave-types` | `create_leave_type_endpoint_v1_leave_types_post` | `LeaveTypeCreateRequest` | `201 LeaveTypeResponse` | `hr` only (`409 DUPLICATE_LEAVE_TYPE`) |
| `GET /v1/leave-types/{leave_type_id}` | `get_leave_type_endpoint_v1_leave_types__leave_type_id__get` | `leave_type_id: int` | `200 LeaveTypeResponse` | Any active user (`404` if missing) |
| `PATCH /v1/leave-types/{leave_type_id}` | `update_leave_type_endpoint_v1_leave_types__leave_type_id__patch` | `leave_type_id: int`, `LeaveTypeUpdateRequest` | `200 LeaveTypeResponse` | `hr` only |
| `DELETE /v1/leave-types/{leave_type_id}` | `retire_leave_type_endpoint_v1_leave_types__leave_type_id__delete` | `leave_type_id: int` | `204` (empty body) | `hr` only (`active = False`) |
| `GET /v1/holidays` | `list_holidays_endpoint_v1_holidays_get` | None | `200 list[HolidayResponse]` | Any active user |
| `POST /v1/holidays` | `create_holiday_endpoint_v1_holidays_post` | `HolidayCreateRequest` | `201 HolidayResponse` | `hr` only (`409 DUPLICATE_HOLIDAY`) |
| `GET /v1/holidays/{day}` | `get_holiday_endpoint_v1_holidays__day__get` | `day: date` | `200 HolidayResponse` | Any active user (`404` if missing) |
| `PATCH /v1/holidays/{day}` | `update_holiday_endpoint_v1_holidays__day__patch` | `day: date`, `HolidayUpdateRequest` | `200 HolidayResponse` | `hr` only |
| `DELETE /v1/holidays/{day}` | `delete_holiday_endpoint_v1_holidays__day__delete` | `day: date` | `204` (empty body) | `hr` only |
| `GET /v1/leave-requests` | `list_leave_requests_endpoint_v1_leave_requests_get` | `status?`, `employee_id?`, `date_from?`, `date_to?`, `page=1`, `page_size=20 (1..100)` | `200 LeaveRequestListResponse` | `employee`: self; `manager`: self + direct reports; `hr`: all |
| `POST /v1/leave-requests` | `submit_leave_request_endpoint_v1_leave_requests_post` | `LeaveRequestCreateRequest` | `201 LeaveRequestResponse` | Any active user (`employee_id = actor.id`; stays `PENDING`; 0 debit) |
| `GET /v1/leave-requests/{request_id}` | `get_leave_request_endpoint_v1_leave_requests__request_id__get` | `request_id: int` | `200 LeaveRequestResponse` | Self / direct report owner (manager) / any (HR); `404` otherwise |
| `PATCH /v1/leave-requests/{request_id}` | `edit_leave_request_endpoint_v1_leave_requests__request_id__patch` | `request_id: int`, `LeaveRequestUpdateRequest` | `200 LeaveRequestResponse` | Request owner only (`403` others), `PENDING`, `today < orig_start_date` |
| `POST /v1/leave-requests/{request_id}/approve` | `approve_leave_request_endpoint_v1_leave_requests__request_id__approve_post` | `request_id: int` (no body) | `200 LeaveRequestResponse` | Current direct manager (`role in ('manager','hr')` and `owner.manager_id == actor.id`); debits balance atomically |
| `POST /v1/leave-requests/{request_id}/reject` | `reject_leave_request_endpoint_v1_leave_requests__request_id__reject_post` | `request_id: int` (no body) | `200 LeaveRequestResponse` | Current direct manager (`role in ('manager','hr')` and `owner.manager_id == actor.id`) |
| `POST /v1/leave-requests/{request_id}/cancel` | `cancel_leave_request_endpoint_v1_leave_requests__request_id__cancel_post` | `request_id: int` (no body) | `200 LeaveRequestResponse` | Request owner only (`403` others), `PENDING`, `today < start_date` |
| `DELETE /v1/leave-requests/{request_id}` | `delete_leave_request_endpoint_v1_leave_requests__request_id__delete` | `request_id: int` | `204` (empty body) | Same guarded `decide_leave_request(..., "cancel")` transaction |

---

## 3. End-to-End Trace: `"Show my leave balance"`

Trace from the signed-in employee to PostgreSQL and back:

1. **Signed-in identity resolution (`GET /v1/me`)**:
   - In the SPA, the signed-in user's opaque bearer token is stored per tab in `window.sessionStorage` under `"leaveflow.session.token"` ([frontend/src/App.tsx](../../frontend/src/App.tsx#L34-L94)). On sign-in or reload, `getMe(token)` ([frontend/src/api/client.ts](../../frontend/src/api/client.ts#L142-L147)) sends `GET /v1/me` with `Authorization: Bearer <token>`.
   - FastAPI extracts the bearer credential via `get_bearer_token` ([app/routes/me.py](../../app/routes/me.py#L18-L24), [app/auth.py](../../app/auth.py#L28-L42)), opens a transaction in `get_me` ([app/hr_service.py](../../app/hr_service.py#L101-L106)), and resolves `actor = authenticate_actor(session, raw_token)` via SHA-256 lookup (`api_tokens JOIN employees`, active check). It returns `EmployeeResponse` containing `actor.id` (e.g., `11` for Mira).
   - For the future AI agent gateway, the agent must resolve `actor` server-side from the authenticated session/bearer token and always pass `actor.id` for `own_balance` — never trusting an employee ID extracted from natural language.
2. **Client / Agent balance request (`GET /v1/employees/{employee_id}/balances`)**:
   - In `EmployeeLeaveWorkspace` ([frontend/src/features/leave/EmployeeLeaveWorkspace.tsx](../../frontend/src/features/leave/EmployeeLeaveWorkspace.tsx#L51-L99)), `loadBalances` defaults `year` to `currentLocalYear()` and calls `getEmployeeBalances(token, actor.id, targetYear, signal)` ([frontend/src/api/client.ts](../../frontend/src/api/client.ts#L189-L200)), which issues `GET /v1/employees/11/balances?year=2027` with `Authorization: Bearer <token>`.
   - If `?year` is omitted by an API/agent caller, `get_employee_balances_endpoint` ([app/routes/employees.py](../../app/routes/employees.py#L76-L91)) resolves `target_year = today_provider().year` (`current_org_date()`, `APP_TIMEZONE` defaulting to `Asia/Kolkata`).
3. **Server authorization & database query (`get_employee_yearly_balances`)**:
   - Inside `with session.begin():` on `lf_api` ([app/hr_service.py](../../app/hr_service.py#L136-L181)):
     - Authenticates `actor = authenticate_actor(session, raw_token)`.
     - Loads `target = get_employee_by_id(session, employee_id)` and checks `_is_employee_visible(actor, target)` (`target.id == actor.id` for employees; self or `target.manager_id == actor.id` for managers; any employee for HR). Missing or out-of-scope targets raise `404 EMPLOYEE_NOT_FOUND`.
     - Reads all configured categories via `list_leave_types(session)` (`SELECT ... FROM leave_types ORDER BY id ASC`, [app/repositories/requests.py](../../app/repositories/requests.py#L27-L30)).
     - Reads persisted balance buckets via `list_balances_for_employee_year(session, target.id, year)` (`SELECT ... FROM balances WHERE employee_id = :id AND year = :year ORDER BY leave_type_id ASC`, [app/repositories/balances.py](../../app/repositories/balances.py#L20-L31)).
4. **Row merging & retirement semantics**:
   - If a persisted `balances` row exists for `(employee_id, leave_type_id, year)` (created lazily on first leave submission via `ensure_balance` or seeded in `seed_demo`), the response uses `existing.allowance` and `existing.remaining` even if the leave type was later retired (`active: false`).
   - If no `balances` row exists yet and `leave_type.active` is `True`, it returns the default yearly allowance (`allowance = remaining = leave_type.yearly_allowance`).
   - If no `balances` row exists and `leave_type.active` is `False`, that retired type is omitted from `items`.
5. **Response & presentation**:
   - Returns `200 EmployeeBalancesResponse` (`{employee_id, year, items: [...]}`). `BalancesCard` renders `"{remaining} of {allowance} day(s) remaining"` ([frontend/src/features/balances/BalancesCard.tsx](../../frontend/src/features/balances/BalancesCard.tsx#L95-L98)).
   - Submitting a `PENDING` request leaves `remaining` untouched; debit occurs only atomically inside `decide_leave_request(..., "approve")` via `try_debit` ([app/leave_service.py](../../app/leave_service.py#L382-L405), [app/repositories/balances.py](../../app/repositories/balances.py#L64-L85)).

---

## 4. Per-Agent Capability & Verification Matrix

### 4.1 Employee Agent

| Spec Operation | Candidate LeaveFlow Endpoint(s) | Who Can Perform | API Support & Verification Status |
|---|---|---|---|
| `list_leave_types` | `GET /v1/leave-types` | Any active authenticated user | **Supported & verified** (`test_leave_types_and_holidays_authorized_hr_and_staff_reads`). Note: returns both `active: true` and retired `active: false` types; agent must filter to `active: true` before offering choices. |
| `own_balance` | `GET /v1/me` -> `GET /v1/employees/{self}/balances?year=` | Self (`employee`, or `manager`/`hr` acting for self) | **Supported & verified** (`test_yearly_balances_scope_and_post_approval_values`). Cross-user access returns `404` for employees. |
| `own_requests` / `own_status` | `GET /v1/leave-requests`, `GET /v1/leave-requests/{id}` | Self (`employee_id = actor.id`) | **Supported & verified** (`test_scoped_list_totals_and_detail_visibility`, `test_list_filters_date_bounds_and_stable_pagination`). Note: for managers/HR in self-service, `/v1/leave-requests` must pass `?employee_id={self}` because omitted `employee_id` includes reports/org. No native `leave_type_id` filter. |
| `propose_application` | `POST /v1/leave-requests` | Any active user (always owned by `actor.id`) | **Supported & verified** (`test_submit_mira_example_validation_overlaps_and_insufficient_balance`, `test_cross_year_balance_buckets_and_retired_leave_type`). Returns saved ID, `PENDING` status, `chargeable_days`, `work_dates`; no debit on submit. **Gap**: no quote/preview endpoint before POST. |
| `propose_edit` | `PATCH /v1/leave-requests/{id}` | Owner only, `status == "PENDING"`, `today < orig_start_date` | **Supported & verified** (`test_edit_pending_request_reason_dates_and_invalid_edit_preservation`). Supports partial fields (`leave_type_id`, `start_date`, `end_date`, `reason`); rejects explicit `null` for `leave_type_id`/`start_date`/`end_date`. **Gap**: no `ETag`/version check to prevent stale edits after concurrent manager decision beyond row lock returning `409 INVALID_STATE`. |
| `propose_cancellation` | `POST /v1/leave-requests/{id}/cancel` or `DELETE /v1/leave-requests/{id}` | Owner only, `status == "PENDING"`, `today < start_date` | **Supported & verified** (`test_reject_cancel_delete_cutoff_and_terminal_states`). `POST .../cancel` returns `200 LeaveRequestResponse`; `DELETE` returns `204` empty body (agent should prefer `POST .../cancel` for direct receipt). |
| Holidays reference | `GET /v1/holidays` | Any active user | **Supported & verified** (`test_leave_types_and_holidays_authorized_hr_and_staff_reads`). Enables agent pre-check or explanation of non-working days alongside `compute_workdays` rules. |

### 4.2 Manager Agent

| Spec Operation | Candidate LeaveFlow Endpoint(s) | Who Can Perform | API Support & Verification Status |
|---|---|---|---|
| `direct_reports` / `resolve_report` | `GET /v1/employees` | `manager` (or `hr` with direct reports; `employee` sees only self) | **Supported with filtering needed.** `GET /v1/employees` returns `[self, ...direct_reports]` (`id ASC`); agent must exclude `actor.id` and filter locally by `name`, `email`, or numeric `id`. **Gap**: no `external_code`, no `department`, no query search parameter. |
| `team_requests` / `employee_history` | `GET /v1/leave-requests`, `GET /v1/leave-requests/{id}` | `manager` (self + current direct reports); `404` otherwise | **Supported & verified** (`test_scoped_list_totals_and_detail_visibility`). **Gap**: `GET /v1/leave-requests` returns manager's own requests alongside direct reports unless filtered by direct report `employee_id`; no `leave_type_id` query parameter; no historical visibility after report transfer (scoped strictly to *current* `Employee.manager_id == actor.id`). |
| `current_team_absences` | `GET /v1/leave-requests?status=APPROVED&date_from={today}&date_to={today}` | `manager` (must filter out `employee_id == actor.id`) | **Supported with agent aggregation.** `LeaveRequestResponse.work_dates` returns saved `request_workdays` dates so the agent can distinguish "approved interval containing today" from "`today in work_dates`" across all pages (`total`, `pages`). Still **needs Phase 4 verification** across pagination and year boundaries. |
| `propose_approval` | `POST /v1/leave-requests/{id}/approve` | Current direct manager (`locked_owner.manager_id == actor.id` and `actor.role in ('manager','hr')`) | **Supported & verified** (`test_authorization_approval_debit_and_terminal_transitions`, `test_two_independent_http_clients_race_to_approve_same_request`, `test_competing_requests_for_funds_and_cross_year_rollback`). Revalidates active actor + reporting line under `FOR SHARE`, debits atomically, returns `403` if reassigned/unauthorized, `409` on concurrent/stale approval or insufficient balance. |
| `propose_rejection` | `POST /v1/leave-requests/{id}/reject` | Same current direct manager rule | **Supported without rejection reason.** **Gap**: endpoint takes no JSON body and DB has no `decision_reason` column; if user supplies a rejection reason, agent must explain limitation before write or await Phase 2 design decision on whether to add a scoped `decision_reason` extension. |
| `team_summary` | Bounded paged `GET /v1/leave-requests` | `manager` | **No native report endpoint.** Must paginate authorized `GET /v1/leave-requests` pages and aggregate deterministically excluding `actor.id`; still **needs Phase 4 verification**. |

### 4.3 HR Agent

| Spec Operation | Candidate LeaveFlow Endpoint(s) | Who Can Perform | API Support & Verification Status |
|---|---|---|---|
| `employee_directory` / `managers` / `employee_detail` | `GET /v1/employees`, `GET /v1/employees/{id}` | `hr` (sees all employees, active & inactive) | **Supported with client-side filtering.** **Gap**: no pagination, `name`, `role`, `manager_id`, `active`, `external_code`, or `department` query params (`department` and `external_code` do not exist in schema). Manager list must be derived from `role == 'manager'` (or referenced `manager_id`). |
| `employee_balances` / `org_balances` | `GET /v1/employees/{id}/balances?year=` | `hr` (can read any employee) | **Per-employee supported; no bulk endpoint.** Org balances require bounded fan-out per employee ID. Still **needs Phase 5 verification**. |
| `org_requests` / `org_history` / `current_absences` | `GET /v1/leave-requests`, `GET /v1/leave-requests/{id}` | `hr` (all employees, all 4 statuses) | **Supported & verified** (`test_scoped_list_totals_and_detail_visibility`, `test_list_filters_date_bounds_and_stable_pagination`). Lacks native `leave_type_id` and `manager_id` filters. |
| `org_report` / `org_statistics` | Paged `GET /v1/leave-requests` + `work_dates` | `hr` | **No native report/export endpoint.** Monthly approved working days can be computed accurately from `work_dates` intersecting the target calendar window across all `pages`; department breakdown is impossible without schema support. Still **needs Phase 5 verification**. |
| `permitted_decision` | `POST /v1/leave-requests/{id}/approve`, `/reject` | **Direct manager only** (`owner.manager_id == actor.id` and `actor.role in ('manager','hr')`) | **Restricted by baseline backend rule** (`test_authorization_approval_debit_and_terminal_transitions`, probe confirmed `403 FORBIDDEN` for Kim on Mira's request). Baseline HR agent must keep general approval/rejection disabled unless the actor is the requester's direct manager. |
| HR admin CRUD (employees, leave types, holidays) | `POST/PATCH/DELETE /v1/employees`, `/v1/leave-types`, `/v1/holidays` | `hr` only (`403` otherwise) | **Supported & verified** (`test_non_hr_users_receive_403_for_admin_writes`, `test_hr_employee_crud_manager_validation_and_deactivation_history`, `test_leave_types_and_holidays_authorized_hr_and_staff_reads`). |

### 4.4 Capabilities & Gaps Requiring Phase 2 Design Decisions

1. **Unimplemented identifiers/attributes**: Neither `department` nor `external_code` exists on `employees` ([app/db/models.py](../../app/db/models.py#L40-L67)). Directory lookups must match by `id`, normalized `email`, or non-unique `name` (requiring disambiguation UI on duplicate names).
2. **Missing query filters & bulk endpoints**:
   - `GET /v1/employees` has no query filters or pagination.
   - `GET /v1/leave-requests` supports `status`, `employee_id`, `date_from`, `date_to`, `page`, `page_size` (`1..100`), but has no `leave_type_id` or `manager_id` filter.
   - No `/v1/reports`, `/v1/balances`, or `/v1/leave-requests/preview` (dry-run workday quote) endpoint exists.
3. **Rejection reason**: Neither `Approve` nor `Reject` accepts a body or stores a decision reason on `leave_requests`. Phase 2 must decide between (a) explicitly warning the user before a reasonless rejection or (b) adding a narrow `decision_reason` migration + schema update.
4. **Concurrency & idempotency**: Core writes use PostgreSQL `FOR UPDATE` / `FOR SHARE`, `transition_pending_request`, `try_debit`, and `ex_leave_requests_active_dates`, returning `409` cleanly on conflicts. However, there is no `ETag`/`If-Match` header, request `version` field, or `Idempotency-Key` header for gateway timeout reconciliation (`POST /v1/leave-requests` could duplicate only if replayed after dates didn't overlap — wait: active overlaps block identical date re-submission, whereas `approve`/`reject`/`cancel` transition out of `PENDING` so replays return `409 INVALID_STATE` rather than a second debit, though proving *which* caller won a race requires correlation via durable `agent_actions` / `agent_audit_events`).
5. **Audit trail**: Currently only `acted_by` and `acted_at` are recorded on `leave_requests`; there is no domain `audit_events` table. Agent gateway Phase 2+ needs dedicated `agent_conversations`, `agent_actions`, and `agent_audit_events` tables (under Alembic migrations + `db/grants.sql` grants for `lf_api`).
6. **Pre-existing code observation (not modified in Phase 1)**: [app/leave_service.py](../../app/leave_service.py#L217-L907) currently contains duplicate function definitions for `list_leave_requests_for_actor`, `get_leave_request_detail`, and `decide_leave_request` (later definitions shadow earlier identical ones; `edit_leave_request` is defined once at lines 503–621). Functionality passes all 29 tests; clean-up can be scheduled alongside Phase 2/3 backend work if desired.

---

## 5. Seeded Role-Comparison Probe & Sanitized HTTP Evidence

Executed in-process via `TestClient` against isolated PostgreSQL database `leaveflow_test` (`lf_api`, deterministic `today_provider = 2027-01-10`, seeded via `seed_demo`: Sam `#10` manager, Mira `#11` employee reporting to Sam `#10`, Lee `#20` manager, Dev `#21` employee reporting to Lee `#20`, Kim `#30` HR). Database tables were truncated before and after the probe.

### 5.1 Access Comparison on Mira's Pending Request `#1` (`2027-01-15..2027-01-19`, `annual`)

| Actor (`employee_id`, role) | `GET /v1/leave-requests/1` | `GET /v1/leave-requests` (`total`, `ids`) | `GET /v1/employees/11/balances?year=2027` | `POST /v1/leave-requests/1/approve` |
|---|---|---|---|---|
| **Mira (`11`, `employee`, owner)** | `200 OK` | `total: 1`, `[1]` | `200 OK` | `403 FORBIDDEN` |
| **Sam (`10`, `manager`, direct)** | `200 OK` | `total: 1`, `[1]` | `200 OK` | `200 OK` (`APPROVED`, `acted_by: 10`) |
| **Lee (`20`, `manager`, unrelated)** | `404 LEAVE_REQUEST_NOT_FOUND` | `total: 0`, `[]` | `404 EMPLOYEE_NOT_FOUND` | `403 FORBIDDEN` |
| **Kim (`30`, `hr`, unrelated manager)** | `200 OK` | `total: 1`, `[1]` | `200 OK` | `403 FORBIDDEN` |

### 5.2 Sanitized Request/Response Samples Captured on `leaveflow_test`

- **`401 UNAUTHORIZED`** (`GET /v1/me` without header):
  ```json
  { "code": "UNAUTHORIZED", "message": "Missing or invalid bearer authentication credential" }
  ```
- **`200 OK` Identity** (`GET /v1/me` as Mira):
  ```json
  { "id": 11, "name": "Mira", "email": "mira@leaveflow.example", "role": "employee", "manager_id": 10, "active": true }
  ```
- **`200 OK` Balance Before Approval** (`GET /v1/employees/11/balances?year=2027`):
  ```json
  {
    "employee_id": 11,
    "year": 2027,
    "items": [
      { "leave_type_id": 1000, "leave_type_code": "annual", "leave_type_name": "Annual Leave", "year": 2027, "allowance": 5, "remaining": 5, "active": true },
      { "leave_type_id": 1001, "leave_type_code": "sick", "leave_type_name": "Sick Leave", "year": 2027, "allowance": 5, "remaining": 5, "active": true },
      { "leave_type_id": 1002, "leave_type_code": "casual", "leave_type_name": "Casual Leave", "year": 2027, "allowance": 5, "remaining": 5, "active": true }
    ]
  }
  ```
- **`422 INVALID_DATE_RANGE`** (`POST /v1/leave-requests` with `start_date: 2027-01-19`, `end_date: 2027-01-15`):
  ```json
  { "code": "INVALID_DATE_RANGE", "message": "end_date must be on or after start_date" }
  ```
- **`201 Created` Submission** (`POST /v1/leave-requests` for Mira `2027-01-15..2027-01-19`):
  ```json
  {
    "id": 1, "employee_id": 11, "leave_type_id": 1000,
    "start_date": "2027-01-15", "end_date": "2027-01-19", "reason": "January break",
    "status": "PENDING", "created_at": "2026-12-05T15:46:30.788550Z",
    "acted_by": null, "acted_at": null, "chargeable_days": 2,
    "work_dates": ["2027-01-15", "2027-01-19"]
  }
  ```
- **`409 OVERLAPPING_LEAVE`** (`POST /v1/leave-requests` on `2027-01-15` while `#1` is `PENDING`):
  ```json
  { "code": "OVERLAPPING_LEAVE", "message": "Requested dates overlap an existing pending or approved leave request" }
  ```
- **`403 FORBIDDEN`** (`POST /v1/leave-requests/2/approve` as Lee `#20` or Kim `#30`):
  ```json
  { "code": "FORBIDDEN", "message": "Only the employee's current direct manager may decide this request" }
  ```
- **`200 OK` Direct Manager Approval** (`POST /v1/leave-requests/1/approve` as Sam `#10`) & **Post-Approval Balance** (`GET /v1/employees/11/balances?year=2027`):
  - Approval response: `status: "APPROVED"`, `acted_by: 10`, `acted_at: "2026-12-05T15:46:31.087012Z"`, `chargeable_days: 2`.
  - Balance item for `annual`: `{ "leave_type_id": 1000, "leave_type_code": "annual", "leave_type_name": "Annual Leave", "year": 2027, "allowance": 5, "remaining": 3, "active": true }`.
- **`409 INVALID_STATE`** (Mira attempts `POST /v1/leave-requests/1/cancel` after approval):
  ```json
  { "code": "INVALID_STATE", "message": "Cannot cancel a leave request in APPROVED status" }
  ```
- **`204 No Content` DELETE Cancellation** (`DELETE /v1/leave-requests/2` as Mira): HTTP `204`, response body `0` bytes.

---

## 6. Verification Commands & Actual Results (Isolated Test Database)

All checks ran against `db-test` (`leaveflow_test`, PostgreSQL `17`), with [tests/conftest.py](../../tests/conftest.py) enforcing `TEST_DATABASE_URL` (`lf_api`) and `TEST_MIGRATION_DATABASE_URL` (`lf_owner`). Secrets and tokens are omitted.

1. **Test database startup, Alembic migrations, runtime grants & pytest suite**:
   ```bash
   export PATH="$HOME/.local/bin:$PATH"
   set -a; . ./.env; set +a
   docker compose --profile test up -d --wait db-test
   MIGRATION_DATABASE_URL="$TEST_MIGRATION_DATABASE_URL" uv run alembic upgrade head
   docker compose exec -T db-test psql -v ON_ERROR_STOP=1 -U lf_owner -d leaveflow_test < db/grants.sql
   MIGRATION_DATABASE_URL="$TEST_MIGRATION_DATABASE_URL" uv run alembic current
   uv run pytest -v
   ```
   - **Observed output**:
     - `Container leaveflow-db-test-1 Healthy`
     - `GRANT` x3
     - `0002_active_overlap (head)`
     - **`29 passed, 2 warnings in 8.54s`** across `test_db_phase2.py` (`5`), `test_health.py` (`4`), `test_phase3_auth_hr.py` (`6`), `test_phase4_submit_edit.py` (`6`), `test_phase5_decisions.py` (`4`), and `test_phase6_queries_contract.py` (`4`). (Warnings: FastAPI `opentelemetry._logs` deprecation and Starlette `httpx`/`httpx2` deprecation.)

2. **OpenAPI route inventory & seeded role-comparison probe**:
   ```bash
   python3 -c "import json; spec=json.load(open('docs/openapi.json')); print('\n'.join(f'{m.upper()} {p} -> {op.get(\"operationId\")}' for p, ms in spec['paths'].items() for m, op in ms.items() if isinstance(op, dict)))"
   ```
   and in-process `TestClient` probe on `leaveflow_test` covering `401`, `200 /v1/me`, `200 /balances` (before & after approval), `422`, `201`, `409 OVERLAPPING_LEAVE`, `403` for Mira/Lee/Kim on `/approve`, `200` Sam approval, `409 INVALID_STATE`, and `204 DELETE`.
   - **Observed output**: Exit code `0`, all status codes and role visibility matched the contract above; `leaveflow_test` truncated clean afterward.

3. **Checks not applicable / not run in Phase 1**:
   - OpenRouter model-catalog or live LLM checks (deferred to Phase 6; no live API calls permitted or wired in Phase 1).
   - Frontend build or Playwright browser E2E checks (unchanged UI; Phase 1 analyzes backend capabilities only).
