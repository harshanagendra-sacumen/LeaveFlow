# LeaveFlow `/v1` API Contract

Machine-readable OpenAPI specification: [`docs/openapi.json`](openapi.json).

## Authentication

All `/v1/*` endpoints require an active employee's opaque bearer token:

```http
Authorization: Bearer <TOKEN>
```

Tokens are issued per active employee via `uv run python -m app.admin issue-token --employee-id <ID>`. Only SHA-256 digests are persisted in `api_tokens`.

---

## Per-Role Visibility

| Resource | `employee` | `manager` | `hr` |
|---|---|---|---|
| `GET /v1/me` | Self | Self | Self |
| `GET /v1/employees` & `GET /v1/employees/{id}` | Self only (`404` otherwise) | Self + current direct reports (`404` otherwise) | All employees |
| `POST/PATCH/DELETE /v1/employees` | `403 FORBIDDEN` | `403 FORBIDDEN` | Full administration |
| `GET /v1/leave-types`, `GET /v1/holidays` | All records | All records | All records |
| `POST/PATCH/DELETE /v1/leave-types`, `/v1/holidays` | `403 FORBIDDEN` | `403 FORBIDDEN` | Full administration |
| `GET /v1/leave-requests` | Own requests (`items` & `total`) | Own + direct reports (`items` & `total`) | All requests (`items` & `total`) |
| `GET /v1/leave-requests/{id}` | Own only (`404` otherwise) | Own + direct reports (`404` otherwise) | Any request |
| `POST /v1/leave-requests` | Own request | Own request | Own request |
| `PATCH /v1/leave-requests/{id}`, `POST .../cancel`, `DELETE` | Owner only, `PENDING`, `today < start_date` | Owner only (`403` otherwise) | Owner only (`403` otherwise) |
| `POST /v1/leave-requests/{id}/approve`, `/reject` | `403 FORBIDDEN` | Current direct manager of owner (`403` otherwise) | `403 FORBIDDEN` unless direct manager |
| `GET /v1/employees/{id}/balances?year=2027` | Self only (`404` otherwise) | Self + direct reports (`404` otherwise) | Any employee |

---

## Pagination & Filtering (`GET /v1/leave-requests`)

- **Query parameters**:
  - `status`: `PENDING | APPROVED | REJECTED | CANCELLED`
  - `employee_id`: integer employee ID (combined with caller scope so out-of-scope IDs yield `items: []`, `total: 0`)
  - `date_from`: `YYYY-MM-DD` (matches requests with `end_date >= date_from`)
  - `date_to`: `YYYY-MM-DD` (matches requests with `start_date <= date_to`; rejected with `422 INVALID_DATE_RANGE` if `date_to < date_from`)
  - `page`: integer `>= 1` (default `1`)
  - `page_size`: integer `1..100` (default `20`)
- **Ordering**: `created_at DESC, id DESC` (deterministic tie-breaker).
- **Response envelope**: `{ "items": [...], "total": int, "page": int, "page_size": int, "pages": int }`. Both `items` and `total` enforce identical caller scope.

---

## Success & Error Responses

- **Success status codes**: `200 OK` (reads, edits, explicit approve/reject/cancel), `201 Created` (creates/submissions), `204 No Content` (`DELETE` deactivation/retirement/holiday removal/request cancellation).
- **Structured domain error payload** (`ErrorResponse`):

```json
{
  "code": "OVERLAPPING_LEAVE",
  "message": "Requested dates overlap an existing pending or approved leave request"
}
```

| HTTP | Error Codes | Cause |
|---|---|---|
| `401` | `UNAUTHORIZED`, `INVALID_CREDENTIALS` | Missing, malformed, unknown, or inactive employee bearer token |
| `403` | `FORBIDDEN` | Non-HR admin write, non-owner edit/cancel, or non-direct-manager approve/reject |
| `404` | `EMPLOYEE_NOT_FOUND`, `LEAVE_TYPE_NOT_FOUND`, `HOLIDAY_NOT_FOUND`, `LEAVE_REQUEST_NOT_FOUND` | Absent resource or out-of-scope read |
| `409` | `OVERLAPPING_LEAVE`, `INSUFFICIENT_BALANCE`, `INVALID_STATE`, `EDIT_WINDOW_CLOSED`, `CANCELLATION_WINDOW_CLOSED`, `DUPLICATE_EMAIL`, `DUPLICATE_LEAVE_TYPE`, `DUPLICATE_HOLIDAY` | Active interval overlap, balance shortfall, terminal transition, closed local cutoff window, or duplicate unique key |
| `422` | `INVALID_DATE_RANGE`, `ZERO_CHARGEABLE_DAYS`, `RETIRED_LEAVE_TYPE`, `INVALID_MANAGER`, `REPORTING_CYCLE`, FastAPI validation errors | Reversed dates, weekend/holiday-only interval, retired type, invalid manager/cycle, or schema validation failure |
| `503` | `TRANSIENT_CONFLICT`, `LOCK_TIMEOUT`, `DATABASE_NOT_CONFIGURED`, `DATABASE_NOT_READY`, `SCHEMA_NOT_READY` | Exhausted deadlock/lock retry or database/migration unavailability |

---

## Sample Request / Response Pairs (Sanitized)

### 1. HR adds a holiday (`POST /v1/holidays`)
Request (`Authorization: Bearer <KIM_TOKEN>`):
```json
{ "day": "2027-03-19", "label": "Spring Founders Holiday" }
```
Response (`201 Created`):
```json
{ "day": "2027-03-19", "label": "Spring Founders Holiday" }
```

### 2. Employee submits leave (`POST /v1/leave-requests`)
Request (`Authorization: Bearer <MIRA_TOKEN>`):
```json
{
  "leave_type_id": 1000,
  "start_date": "2027-01-15",
  "end_date": "2027-01-19",
  "reason": "January break"
}
```
Response (`201 Created`):
```json
{
  "id": 1,
  "employee_id": 11,
  "leave_type_id": 1000,
  "start_date": "2027-01-15",
  "end_date": "2027-01-19",
  "reason": "January break",
  "status": "PENDING",
  "created_at": "2026-12-05T09:48:10.082448Z",
  "acted_by": null,
  "acted_at": null,
  "chargeable_days": 2,
  "work_dates": ["2027-01-15", "2027-01-19"]
}
```

### 3. Direct manager approves (`POST /v1/leave-requests/1/approve`)
Response (`200 OK`, `Authorization: Bearer <SAM_TOKEN>`):
```json
{
  "id": 1,
  "employee_id": 11,
  "leave_type_id": 1000,
  "start_date": "2027-01-15",
  "end_date": "2027-01-19",
  "reason": "January break",
  "status": "APPROVED",
  "created_at": "2026-12-05T09:48:10.082448Z",
  "acted_by": 10,
  "acted_at": "2026-12-05T09:48:10.139901Z",
  "chargeable_days": 2,
  "work_dates": ["2027-01-15", "2027-01-19"]
}
```

### 4. Scoped filtered list (`GET /v1/leave-requests?status=APPROVED&date_from=2027-01-18&date_to=2027-01-20&page=1&page_size=20`)
Response (`200 OK`, `Authorization: Bearer <SAM_TOKEN>`):
```json
{
  "items": [
    {
      "id": 1,
      "employee_id": 11,
      "leave_type_id": 1000,
      "start_date": "2027-01-15",
      "end_date": "2027-01-19",
      "reason": "January break",
      "status": "APPROVED",
      "created_at": "2026-12-05T09:48:10.082448Z",
      "acted_by": 10,
      "acted_at": "2026-12-05T09:48:10.139901Z",
      "chargeable_days": 2,
      "work_dates": ["2027-01-15", "2027-01-19"]
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20,
  "pages": 1
}
```

### 5. Yearly balance (`GET /v1/employees/11/balances?year=2027`)
Response (`200 OK`, `Authorization: Bearer <MIRA_TOKEN>`):
```json
{
  "employee_id": 11,
  "year": 2027,
  "items": [
    {
      "leave_type_id": 1000,
      "leave_type_code": "annual",
      "leave_type_name": "Annual Leave",
      "year": 2027,
      "allowance": 5,
      "remaining": 3,
      "active": true
    },
    {
      "leave_type_id": 1001,
      "leave_type_code": "sick",
      "leave_type_name": "Sick Leave",
      "year": 2027,
      "allowance": 5,
      "remaining": 5,
      "active": true
    },
    {
      "leave_type_id": 1002,
      "leave_type_code": "casual",
      "leave_type_name": "Casual Leave",
      "year": 2027,
      "allowance": 5,
      "remaining": 5,
      "active": true
    }
  ]
}
```
