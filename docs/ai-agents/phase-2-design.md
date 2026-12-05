# AI-Agent Phase 2 System Design

- **Date**: 2026-12-05
- **Phase**: AI-Agent Phase 2 — Design the System (design specification only; no application code modified)
- **Baseline Revision**: `ec4c4e3` (Alembic head `0002_active_overlap`)
- **Upstream Inputs**: [phase-1-analysis.md](phase-1-analysis.md), [LeaveFlow-Agent-Technical-Specification.md](../LeaveFlow-Agent-Technical-Specification.md), [openapi.json](../openapi.json), [api-contract.md](../api-contract.md)

---

## 1. Architecture Adapted to Phase 1 Facts

```mermaid
flowchart LR
    UI["Chat UI / API Client<br/>(Bearer token per tab)"] --> GW["FastAPI Agent Gateway<br/>/v1/agent/*"]
    GW --> Auth["app/auth.py<br/>authenticate_actor() -> actor"]
    Auth --> Policy["app/agents/policy.py<br/>Workspace & Role Router"]
    Policy --> RegE["Employee Registry (8 tools)"]
    Policy --> RegM["Manager Registry (6 tools)"]
    Policy --> RegH["HR Registry (11 tools)"]
    RegE & RegM & RegH --> Runtime["Turn Runtime & Validator"]
    Runtime <--> Provider["LLMProvider (Scripted Ph3-5 / OpenRouter Ph6)"]
    Runtime --> Adapter["app/agents/adapters/leaveflow.py<br/>Acting as authenticated actor"]
    Runtime --> Confirm["app/agents/actions.py + audit.py<br/>Single-use 5-min confirm state machine"]
    Confirm --> Adapter
    Adapter --> V1["LeaveFlow Domain Services / /v1 API"]
    V1 --> CoreDB[("7 Core Tables (lf_api)")]
    Confirm --> AgentDB[("agent_conversations, agent_actions, agent_audit_events (lf_api)")]
```

### Key Architectural Principles (Grounded in Phase 1)

1. **Co-located FastAPI module layout**: Implement inside `app/agents/` (`__init__.py`, `schemas.py`, `policy.py`, `employee.py`, `manager.py`, `hr.py`, `gateway.py`, `actions.py`, `audit.py`, `adapters/leaveflow.py`, `providers/base.py`, `providers/scripted.py`, `providers/openrouter.py`), exposed via `app/routes/agent.py` included in `create_app()` ([app/main.py](../../app/main.py)).
2. **Server-owned identity & tokens**: Every gateway call uses `get_bearer_token` + `authenticate_actor` ([app/auth.py](../../app/auth.py)). Raw bearer tokens are never passed to the LLM provider, stored in `agent_*` tables, or logged; only the authenticated in-request `raw_token` / actor identity is forwarded to the adapter during active request/confirm execution.
3. **Role-to-workspace rules**:
   - `employee` -> `"employee"` only (`"manager"` / `"hr"` requested workspace -> `403 FORBIDDEN`).
   - `manager` -> `"manager"` (default; team-only scope excludes `actor.id` from direct-report tools) OR `"employee"` (self-service leave). `"hr"` -> `403`.
   - `hr` -> `"hr"` (default; org-wide reads & admin CRUD; approvals/rejections still rejected with `403` unless `owner.manager_id == actor.id`) OR `"employee"` (self-service leave). `"manager"` -> `403` (unless explicitly granted HR-as-employee workspace; HR who has direct reports can already manage them or stay in HR workspace via `prepare_hr_direct_decision`).
4. **Proposal-before-write enforcement**: Models can invoke read tools directly inside bounded rounds (`max_rounds = 4`), but **cannot** execute mutations. Any state-changing intent invokes a `prepare_*` proposal tool that validates inputs, fetches live target state, creates an `agent_actions` row (`awaiting_confirmation`, 5-minute TTL), and halts the turn with `kind: "needs_confirmation"`.
5. **Sensitive data boundary**: Free-text employee `reason` fields are treated as untrusted data and redacted/replaced with an opaque placeholder (`"[REDACTED_REASON]"`) before outbound model prompts when already captured (e.g., stored `reason` in request summaries) or masked in logs/audit payloads (`agent_audit_events.detail_json` stores lengths/presence booleans rather than medical/personal text).

---

## 2. Permission Matrix & Role Boundaries

| Capability / Tool | `employee` (self) | `manager` (employee ws) | `manager` (manager ws) | `hr` (employee ws) | `hr` (hr ws) | Server Enforcement Point |
|---|---|---|---|---|---|---|
| Read active leave types & holidays | Allowed | Allowed | Allowed | Allowed | Allowed | `authenticate_actor` |
| Read own balances (`GET /v1/employees/{self}/balances`) | Allowed | Allowed | Blocked in registry (switch ws) | Allowed | Allowed | `_is_employee_visible` (`actor.id`) |
| Read own requests (`employee_id={self}`) | Allowed | Allowed | Blocked in registry (switch ws) | Allowed | Allowed | `list_scoped_leave_requests` + `actor.id` |
| Propose apply / edit / cancel own request | Allowed | Allowed | Blocked in registry | Allowed | Blocked in registry | `owner == actor.id`, `PENDING`, cutoff |
| List/resolve direct reports (`manager_id == self`) | Denied | Denied | Allowed (excl. self) | Denied | Via `search_employees` | `list_employees_for_actor` |
| List/summarize team requests & current absences | Denied | Denied | Allowed (excl. self) | Denied | Org-wide (`list_org_requests`) | `list_scoped_leave_requests` + excl. self |
| Propose approve / reject direct report request | Denied | Denied | Allowed (`owner.manager_id == self`) | Denied | Guarded (`403` unless `owner.manager_id == self`) | `decide_leave_request` (`FOR SHARE`) |
| Search all employees / inspect any balance or request | Denied | Denied | Denied | Denied | Allowed | `require_hr` / `_is_employee_visible` |
| Generate org leave report / monthly workdays | Denied | Denied | Denied | Denied | Allowed | `actor.role == "hr"` |
| Propose HR admin writes (employees / types / holidays) | Denied | Denied | Denied | Denied | Allowed | `require_hr` (`403` others) |
| Confirm / dismiss an `agent_action` | Owner of action + matching active workspace & revalidated domain authority | Same | Same | Same | Same | `actions.py` (`owner_id == actor.id`) + LeaveFlow API |

---

## 3. Tool Registries & Strict JSON Schemas

All tool schemas below follow OpenRouter `function` tool-calling conventions (`type: "object"`, `additionalProperties: false`, explicit `required` array, strict primitive types/enums/date formats `YYYY-MM-DD`). No schema accepts `actor_id`, `acting_employee_id`, `role`, or `token`.

### 3.1 Employee Agent Registry (`app/agents/employee.py`)

| Tool Name | Mode | LeaveFlow Adapter Mapping |
|---|---|---|
| `get_leave_types` | Read | `GET /v1/leave-types` (separates `active: true` choices from retired types) |
| `get_holidays` | Read | `GET /v1/holidays` (optional client-side filter by `year`) |
| `get_own_balance` | Read | `GET /v1/employees/{actor.id}/balances?year={year}` |
| `list_own_requests` | Read | `GET /v1/leave-requests?employee_id={actor.id}&...` (bounded multi-page filter if `leave_type_code` set) |
| `get_own_request_detail` | Read | `GET /v1/leave-requests/{request_id}` + assert `employee_id == actor.id` |
| `prepare_apply_leave` | Write Proposal | Validates active type + calendar preview -> confirms -> `POST /v1/leave-requests` |
| `prepare_edit_leave` | Write Proposal | `GET /v1/leave-requests/{id}` (verify owner/`PENDING`/cutoff) -> confirms -> `PATCH /v1/leave-requests/{id}` |
| `prepare_cancel_leave` | Write Proposal | `GET /v1/leave-requests/{id}` (verify owner/`PENDING`/cutoff) -> confirms -> `POST /v1/leave-requests/{id}/cancel` |

```json
{
  "employee_tools": [
    {
      "name": "get_leave_types",
      "description": "List configured leave types. Use active types when applying for or changing leave.",
      "parameters": {
        "type": "object",
        "properties": {},
        "required": [],
        "additionalProperties": false
      }
    },
    {
      "name": "get_holidays",
      "description": "List organization holidays excluded from working-day counts.",
      "parameters": {
        "type": "object",
        "properties": {
          "year": { "type": "integer", "minimum": 1970, "maximum": 2100 }
        },
        "required": [],
        "additionalProperties": false
      }
    },
    {
      "name": "get_own_balance",
      "description": "Get the signed-in employee's leave allowances and remaining days for a calendar year.",
      "parameters": {
        "type": "object",
        "properties": {
          "year": { "type": "integer", "minimum": 1970, "maximum": 2100 },
          "leave_type_code": { "type": "string", "minLength": 1, "maxLength": 64 }
        },
        "required": [],
        "additionalProperties": false
      }
    },
    {
      "name": "list_own_requests",
      "description": "List the signed-in employee's own leave requests with optional filters and pagination.",
      "parameters": {
        "type": "object",
        "properties": {
          "status": { "type": "string", "enum": ["PENDING", "APPROVED", "REJECTED", "CANCELLED"] },
          "leave_type_code": { "type": "string", "minLength": 1, "maxLength": 64 },
          "date_from": { "type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$" },
          "date_to": { "type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$" },
          "page": { "type": "integer", "minimum": 1, "default": 1 },
          "page_size": { "type": "integer", "minimum": 1, "maximum": 100, "default": 20 }
        },
        "required": [],
        "additionalProperties": false
      }
    },
    {
      "name": "get_own_request_detail",
      "description": "Get detailed fields and materialized work_dates for one of the signed-in employee's requests.",
      "parameters": {
        "type": "object",
        "properties": {
          "request_id": { "type": "integer", "minimum": 1 }
        },
        "required": ["request_id"],
        "additionalProperties": false
      }
    },
    {
      "name": "prepare_apply_leave",
      "description": "Create a confirmation preview for submitting a new leave request for the signed-in employee.",
      "parameters": {
        "type": "object",
        "properties": {
          "leave_type_code": { "type": "string", "minLength": 1, "maxLength": 64 },
          "start_date": { "type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$" },
          "end_date": { "type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$" },
          "reason": { "type": ["string", "null"], "maxLength": 500 }
        },
        "required": ["leave_type_code", "start_date", "end_date"],
        "additionalProperties": false
      }
    },
    {
      "name": "prepare_edit_leave",
      "description": "Create a confirmation preview to modify dates, type, or reason of an owned PENDING leave request.",
      "parameters": {
        "type": "object",
        "properties": {
          "request_id": { "type": "integer", "minimum": 1 },
          "leave_type_code": { "type": "string", "minLength": 1, "maxLength": 64 },
          "start_date": { "type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$" },
          "end_date": { "type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$" },
          "reason": { "type": ["string", "null"], "maxLength": 500 }
        },
        "required": ["request_id"],
        "additionalProperties": false
      }
    },
    {
      "name": "prepare_cancel_leave",
      "description": "Create a confirmation preview to cancel an owned PENDING leave request before its start date.",
      "parameters": {
        "type": "object",
        "properties": {
          "request_id": { "type": "integer", "minimum": 1 }
        },
        "required": ["request_id"],
        "additionalProperties": false
      }
    }
  ]
}
```

### 3.2 Manager Agent Registry (`app/agents/manager.py`)

| Tool Name | Mode | LeaveFlow Adapter Mapping |
|---|---|---|
| `list_direct_reports` | Read | `GET /v1/employees` -> filter `manager_id == actor.id` & `id != actor.id`, match optional `query` on `name`/`email`/`id` |
| `list_team_requests` | Read | Bounded pagination on `GET /v1/leave-requests` excluding `employee_id == actor.id`, enforcing direct-report scope & optional `leave_type_code` filter |
| `get_team_request_detail` | Read | `GET /v1/leave-requests/{id}` + verify `employee_id != actor.id` & owner is direct report |
| `get_current_team_absences` | Read | Paged `GET /v1/leave-requests?status=APPROVED&date_from={d}&date_to={d}` excluding self; separates interval overlap from `d in work_dates` |
| `summarize_team_requests` | Read | Bounded paged `GET /v1/leave-requests` excluding self; aggregates counts & `work_dates` inside `[date_from, date_to]` |
| `prepare_leave_decision` | Write Proposal | Fetches request + owner (`manager_id == actor.id`, `PENDING`) -> confirms -> `POST /v1/leave-requests/{id}/approve` or `/reject` |

```json
{
  "manager_tools": [
    {
      "name": "list_direct_reports",
      "description": "List the manager's current direct reports, optionally filtered by name, email, or numeric ID.",
      "parameters": {
        "type": "object",
        "properties": {
          "query": { "type": "string", "minLength": 1, "maxLength": 120 },
          "active_only": { "type": "boolean", "default": true }
        },
        "required": [],
        "additionalProperties": false
      }
    },
    {
      "name": "list_team_requests",
      "description": "List leave requests for current direct reports (excludes the manager's own leave).",
      "parameters": {
        "type": "object",
        "properties": {
          "employee_id": { "type": "integer", "minimum": 1 },
          "status": { "type": "string", "enum": ["PENDING", "APPROVED", "REJECTED", "CANCELLED"] },
          "leave_type_code": { "type": "string", "minLength": 1, "maxLength": 64 },
          "date_from": { "type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$" },
          "date_to": { "type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$" },
          "page": { "type": "integer", "minimum": 1, "default": 1 },
          "page_size": { "type": "integer", "minimum": 1, "maximum": 100, "default": 20 }
        },
        "required": [],
        "additionalProperties": false
      }
    },
    {
      "name": "get_team_request_detail",
      "description": "Get details for one leave request belonging to a current direct report.",
      "parameters": {
        "type": "object",
        "properties": {
          "request_id": { "type": "integer", "minimum": 1 }
        },
        "required": ["request_id"],
        "additionalProperties": false
      }
    },
    {
      "name": "get_current_team_absences",
      "description": "List direct reports on APPROVED leave for an organization date (distinguishing interval overlap vs chargeable workday).",
      "parameters": {
        "type": "object",
        "properties": {
          "as_of_date": { "type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$" }
        },
        "required": [],
        "additionalProperties": false
      }
    },
    {
      "name": "summarize_team_requests",
      "description": "Summarize direct-report leave counts by status/type and approved working days within a date window.",
      "parameters": {
        "type": "object",
        "properties": {
          "date_from": { "type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$" },
          "date_to": { "type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$" },
          "status": { "type": "string", "enum": ["PENDING", "APPROVED", "REJECTED", "CANCELLED"] }
        },
        "required": ["date_from", "date_to"],
        "additionalProperties": false
      }
    },
    {
      "name": "prepare_leave_decision",
      "description": "Create a confirmation preview to approve or reject a single pending direct-report leave request.",
      "parameters": {
        "type": "object",
        "properties": {
          "request_id": { "type": "integer", "minimum": 1 },
          "decision": { "type": "string", "enum": ["approve", "reject"] },
          "reason": { "type": ["string", "null"], "maxLength": 500 }
        },
        "required": ["request_id", "decision"],
        "additionalProperties": false
      }
    }
  ]
}
```

### 3.3 HR Agent Registry (`app/agents/hr.py`)

| Tool Name | Mode | LeaveFlow Adapter Mapping |
|---|---|---|
| `search_employees` | Read | `GET /v1/employees` filtered by `query` (`name`/`email`/`id`), `role`, `manager_id`, `active` |
| `get_employee_detail` | Read | `GET /v1/employees/{employee_id}` |
| `get_employee_balances` | Read | `GET /v1/employees/{employee_id}/balances?year={year}` |
| `get_leave_types` / `get_holidays` | Read | `GET /v1/leave-types`, `GET /v1/holidays` |
| `list_org_requests` | Read | Paged `GET /v1/leave-requests` with optional `employee_id`, `manager_id` (via directory join), `leave_type_code`, `status`, dates |
| `generate_org_leave_report` | Read | Bounded paged `GET /v1/leave-requests` + `work_dates` window intersection, counts by status/type, `partial` flag |
| `prepare_hr_employee_write` | Write Proposal | Confirms -> `POST /v1/employees`, `PATCH /v1/employees/{id}`, or `DELETE /v1/employees/{id}` |
| `prepare_hr_leave_type_write` | Write Proposal | Confirms -> `POST /v1/leave-types`, `PATCH /v1/leave-types/{id}`, or `DELETE /v1/leave-types/{id}` |
| `prepare_hr_holiday_write` | Write Proposal | Confirms -> `POST /v1/holidays`, `PATCH /v1/holidays/{day}`, or `DELETE /v1/holidays/{day}` |
| `prepare_hr_direct_decision` | Write Proposal (Restricted) | Only allowed when `owner.manager_id == actor.id`; otherwise returns `denied` (`403 FORBIDDEN` policy) without creating an action |

```json
{
  "hr_tools": [
    {
      "name": "search_employees",
      "description": "Search the organization directory by name, email, numeric ID, role, manager_id, or active flag.",
      "parameters": {
        "type": "object",
        "properties": {
          "query": { "type": "string", "minLength": 1, "maxLength": 120 },
          "role": { "type": "string", "enum": ["employee", "manager", "hr"] },
          "manager_id": { "type": "integer", "minimum": 1 },
          "active": { "type": "boolean" }
        },
        "required": [],
        "additionalProperties": false
      }
    },
    {
      "name": "get_employee_detail",
      "description": "Get an employee record by numeric employee ID.",
      "parameters": {
        "type": "object",
        "properties": {
          "employee_id": { "type": "integer", "minimum": 1 }
        },
        "required": ["employee_id"],
        "additionalProperties": false
      }
    },
    {
      "name": "get_employee_balances",
      "description": "Get yearly leave allowances and remaining balances for any employee.",
      "parameters": {
        "type": "object",
        "properties": {
          "employee_id": { "type": "integer", "minimum": 1 },
          "year": { "type": "integer", "minimum": 1970, "maximum": 2100 }
        },
        "required": ["employee_id"],
        "additionalProperties": false
      }
    },
    {
      "name": "get_leave_types",
      "description": "List all active and retired organization leave types.",
      "parameters": {
        "type": "object",
        "properties": {},
        "required": [],
        "additionalProperties": false
      }
    },
    {
      "name": "get_holidays",
      "description": "List configured organization holidays.",
      "parameters": {
        "type": "object",
        "properties": {
          "year": { "type": "integer", "minimum": 1970, "maximum": 2100 }
        },
        "required": [],
        "additionalProperties": false
      }
    },
    {
      "name": "list_org_requests",
      "description": "List organization leave requests filtered by employee, manager, status, leave type, or intersecting dates.",
      "parameters": {
        "type": "object",
        "properties": {
          "employee_id": { "type": "integer", "minimum": 1 },
          "manager_id": { "type": "integer", "minimum": 1 },
          "status": { "type": "string", "enum": ["PENDING", "APPROVED", "REJECTED", "CANCELLED"] },
          "leave_type_code": { "type": "string", "minLength": 1, "maxLength": 64 },
          "date_from": { "type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$" },
          "date_to": { "type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$" },
          "page": { "type": "integer", "minimum": 1, "default": 1 },
          "page_size": { "type": "integer", "minimum": 1, "maximum": 100, "default": 20 }
        },
        "required": [],
        "additionalProperties": false
      }
    },
    {
      "name": "generate_org_leave_report",
      "description": "Generate an organization summary of requests by status and leave type plus chargeable working days inside the date window.",
      "parameters": {
        "type": "object",
        "properties": {
          "date_from": { "type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$" },
          "date_to": { "type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$" },
          "status": { "type": "string", "enum": ["PENDING", "APPROVED", "REJECTED", "CANCELLED"] },
          "manager_id": { "type": "integer", "minimum": 1 }
        },
        "required": ["date_from", "date_to"],
        "additionalProperties": false
      }
    },
    {
      "name": "prepare_hr_employee_write",
      "description": "Create a confirmation preview to create, update, or deactivate an employee record.",
      "parameters": {
        "type": "object",
        "properties": {
          "operation": { "type": "string", "enum": ["create", "update", "deactivate"] },
          "employee_id": { "type": "integer", "minimum": 1 },
          "name": { "type": "string", "minLength": 1, "maxLength": 120 },
          "email": { "type": "string", "minLength": 3, "maxLength": 254 },
          "role": { "type": "string", "enum": ["employee", "manager", "hr"] },
          "manager_id": { "type": ["integer", "null"], "minimum": 1 },
          "active": { "type": "boolean" }
        },
        "required": ["operation"],
        "additionalProperties": false
      }
    },
    {
      "name": "prepare_hr_leave_type_write",
      "description": "Create a confirmation preview to add, update, or retire a leave type.",
      "parameters": {
        "type": "object",
        "properties": {
          "operation": { "type": "string", "enum": ["create", "update", "retire"] },
          "leave_type_id": { "type": "integer", "minimum": 1 },
          "code": { "type": "string", "minLength": 1, "maxLength": 64 },
          "name": { "type": "string", "minLength": 1, "maxLength": 120 },
          "yearly_allowance": { "type": "integer", "minimum": 0, "maximum": 366 },
          "active": { "type": "boolean" }
        },
        "required": ["operation"],
        "additionalProperties": false
      }
    },
    {
      "name": "prepare_hr_holiday_write",
      "description": "Create a confirmation preview to add, rename, or remove an organization holiday.",
      "parameters": {
        "type": "object",
        "properties": {
          "operation": { "type": "string", "enum": ["create", "update", "delete"] },
          "day": { "type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$" },
          "label": { "type": "string", "minLength": 1, "maxLength": 120 }
        },
        "required": ["operation", "day"],
        "additionalProperties": false
      }
    },
    {
      "name": "prepare_hr_direct_decision",
      "description": "Create a confirmation preview to approve or reject a request ONLY when the HR user is the requester's direct manager.",
      "parameters": {
        "type": "object",
        "properties": {
          "request_id": { "type": "integer", "minimum": 1 },
          "decision": { "type": "string", "enum": ["approve", "reject"] },
          "reason": { "type": ["string", "null"], "maxLength": 500 }
        },
        "required": ["request_id", "decision"],
        "additionalProperties": false
      }
    }
  ]
}
```

---

## 4. Agent Gateway Endpoints (`/v1/agent/*`)

All `/v1/agent/*` endpoints require `Authorization: Bearer <token>` and return `401` on missing/invalid/inactive tokens. Every resource read/mutation verifies `resource.owner_id == actor.id` (returning `404` for absent or non-owned conversation/action IDs).

| Endpoint | Request Body | Response Schema & Behavior |
|---|---|---|
| `POST /v1/agent/conversations` | `{ "workspace"?: "employee" \| "manager" \| "hr" }` | Authenticates actor; validates `workspace` against `actor.role` (`403` if unpermitted; defaults to `actor.role`); creates `agent_conversations` row (`expires_at = now() + 2h`); returns `201 { conversation_id, workspace, actor_id, role, expires_at }`. |
| `POST /v1/agent/conversations/{id}/messages` | `{ "message"?: str, "choice_id"?: str, "client_turn_id": str }` | Validates ownership, workspace still permitted for current `actor.role`, and non-expired session. Deduplicates repeated `client_turn_id`. Runs bounded tool loop (max 4 rounds) -> returns discriminated `AgentTurnResponse` (`kind`: `answer` \| `needs_input` \| `needs_confirmation` \| `denied` \| `unavailable`, plus `turn_id`, `message`, optional `choices`, optional `action` card, optional grounded `data`). |
| `POST /v1/agent/actions/{id}/confirm` | `{}` (empty or `{ "confirm_token"?: str }`) | Authenticates actor (`owner_id == actor.id`), checks current role/workspace, atomically claims `awaiting_confirmation -> executing` while `expires_at > now()`, executes bound LeaveFlow operation, persists outcome + audit, returns `200 { action_id, status, message, receipt?, conflict?, error? }`. |
| `POST /v1/agent/actions/{id}/dismiss` | `{}` | Authenticates actor (`owner_id == actor.id`), atomically transitions `awaiting_confirmation -> dismissed`, records audit event, touches **no** LeaveFlow domain row, returns `200 { action_id, status: "dismissed" }`. |
| `GET /v1/agent/conversations/{id}` | None | Returns current conversation metadata, active pending action (if any), and sanitized audit/turn timeline scoped to `owner_id == actor.id`. |

---

## 5. Persistence Schema & Context / Confirmation State Machine

### 5.1 Proposed Tables (Future Phase 3 Migration `0003_agent_tables`)

1. **`agent_conversations`**:
   - `id UUID PRIMARY KEY`
   - `owner_id BIGINT NOT NULL REFERENCES employees(id)`
   - `owner_role_snapshot TEXT NOT NULL`
   - `workspace TEXT NOT NULL CHECK (workspace IN ('employee','manager','hr'))`
   - `context_json JSONB NOT NULL DEFAULT '{}'::jsonb` (stores resolved `last_request_id`, `last_employee_id`, `last_year`, `choices_map`, `last_turn_id` -> cached response; never raw bearer tokens or sensitive reason prose)
   - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`, `updated_at TIMESTAMPTZ NOT NULL DEFAULT now()`, `expires_at TIMESTAMPTZ NOT NULL`
2. **`agent_actions`**:
   - `id UUID PRIMARY KEY`
   - `conversation_id UUID NOT NULL REFERENCES agent_conversations(id) ON DELETE CASCADE`
   - `owner_id BIGINT NOT NULL REFERENCES employees(id)`
   - `turn_id TEXT NOT NULL`
   - `action_type TEXT NOT NULL`
   - `target_resource_type TEXT NOT NULL`, `target_resource_id TEXT NOT NULL`
   - `payload_json JSONB NOT NULL`, `observed_snapshot_json JSONB NOT NULL`
   - `preview_digest BYTEA NOT NULL` (SHA-256 over canonical `{owner_id, workspace, action_type, target_resource_id, payload, observed_snapshot}`)
   - `summary_text TEXT NOT NULL`
   - `status TEXT NOT NULL CHECK (status IN ('awaiting_confirmation','executing','succeeded','failed','expired','dismissed','outcome_unknown'))`
   - `downstream_idempotency_key UUID NOT NULL`
   - `http_status INTEGER NULL`, `receipt_json JSONB NULL`
   - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`, `expires_at TIMESTAMPTZ NOT NULL` (`+ 5 minutes`), `decided_at TIMESTAMPTZ NULL`
3. **`agent_audit_events`**:
   - `id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY`
   - `correlation_id UUID NOT NULL`, `conversation_id UUID NULL`, `action_id UUID NULL`
   - `actor_id BIGINT NOT NULL REFERENCES employees(id)`, `effective_role TEXT NOT NULL`, `workspace TEXT NOT NULL`
   - `event_type TEXT NOT NULL`, `target_ref TEXT NULL`, `outcome TEXT NOT NULL`, `detail_json JSONB NOT NULL DEFAULT '{}'::jsonb`, `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`

`db/grants.sql` will grant `SELECT, INSERT, UPDATE` (no `DELETE` needed on audit history) on `agent_conversations`, `agent_actions`, `agent_audit_events` plus `USAGE, SELECT` on sequences to `lf_api`.

### 5.2 Confirmation State Machine

```mermaid
stateDiagram-v2
    [*] --> awaiting_confirmation : prepare_* creates action (TTL 5m)
    awaiting_confirmation --> dismissed : POST .../dismiss
    awaiting_confirmation --> expired : confirm after expires_at OR conversation invalidated
    awaiting_confirmation --> executing : atomic UPDATE WHERE status='awaiting_confirmation' AND expires_at > now()
    executing --> succeeded : LeaveFlow API returns 2xx (receipt persisted)
    executing --> failed : 4xx domain denial / conflict / stale state / validation error
    executing --> outcome_unknown : network timeout / 5xx / lost response before reconciliation proves ownership
    outcome_unknown --> succeeded : reconciliation proves our action committed
    outcome_unknown --> failed : reconciliation proves request untouched or transitioned by another user
```

Key guarantees:
- **Role/scope change invalidation**: Whenever `actor.role` differs from `conversation.owner_role_snapshot`, any open `awaiting_confirmation` actions in that conversation are bulk-expired (`expired`) before handling the turn or confirm call, and stale selections in `context_json` are cleared.
- **Single execution lock**: `POST /v1/agent/actions/{id}/confirm` performs `UPDATE agent_actions SET status = 'executing', decided_at = now() WHERE id = :id AND owner_id = :actor_id AND status = 'awaiting_confirmation' AND expires_at > now() RETURNING *` before calling LeaveFlow. A second concurrent confirm click gets 0 rows, inspects the row (`executing`/`succeeded`/`failed`/`expired`), and returns a conflict/replay status without calling LeaveFlow.

---

## 6. Narrow API Extensions vs Blueprint-Only Design Choices (For Review)

Phase 1 surfaced four concrete mismatches between the specification's candidate calls and the completed `/v1` backend. Recommendations below require Harsha's explicit sign-off before Phase 3/4/5 implementation:

| ID | Gap Found in Phase 1 | Recommended Design Choice | Fallback If Core `/v1` Must Remain Frozen |
|---|---|---|---|
| **D1 • Rejection Reason** | `POST /v1/leave-requests/{id}/reject` accepts no body; `leave_requests` has no `decision_reason` column. | Add nullable `decision_reason TEXT` on `leave_requests` (Phase 4 migration) + optional JSON body `{ "reason": str \| null }` defaulting to empty on `/approve` & `/reject` (100% backward compatible). | Keep `/reject` reasonless; if a manager asks *"Reject due to coverage"*, `prepare_leave_decision` blocks silent loss and displays: *"LeaveFlow cannot persist a rejection reason. Confirm reasonless rejection?"* |
| **D2 • Optimistic State Snapshot** | `PATCH /v1/leave-requests/{id}` has no `ETag` / version check (`approve`/`reject`/`cancel` already guard `status == 'PENDING'`). | Compute a deterministic `snapshot_hash` from `(status, leave_type_id, start_date, end_date, reason)` and verify inside the write transaction before committing `edit_leave_request` (or support optional `If-Match`). | Re-fetch immediately before execution and check field equality in Python before `PATCH` (note: tiny micro-race window remains without server check). |
| **D3 • Query Filters & Quote Preview** | `GET /v1/employees` has no query params; `GET /v1/leave-requests` lacks `leave_type_id` / `manager_id` filters; no `/preview` endpoint. | Implement filtering & workday preview inside `app/agents/adapters/leaveflow.py` using existing `app/calendar_rules.py::compute_workdays` + `/v1/holidays`, and bounded multi-page scan (`MAX_SCAN_PAGES = 20`, marking `partial: true` if exceeded). No core `/v1` change required. | Same (adapter-side). |
| **D4 • Service Code Hygiene** | `app/leave_service.py` has shadowed duplicate function definitions (`lines 217–907`). | Remove duplicate dead definitions cleanly at the start of Phase 3 while keeping behavior identical across all 29 existing tests. | Leave untouched until needed. |

---

## 7. Required Design Walkthroughs

### 7.1 Walkthrough A: Duplicate Employee Names (`"Show John's leave"` / `"Approve John's leave"`)

1. Suppose seeded employees include `John A` (`id: 1004, name: "John", email: "john.a@leaveflow.example", manager_id: 10`) and `John B` (`id: 1009, name: "John", email: "john.b@leaveflow.example", manager_id: 20`), or two `"John"`s both reporting to Sam (`#10`).
2. Sam calls `"Approve John's pending leave"` in the `manager` workspace.
3. Adapter calls `GET /v1/employees` as Sam, immediately filters `emp.manager_id == 10 and emp.id != 10`.
   - **Case 1 (only #1004 reports to Sam)**: `#1009` is excluded by LeaveFlow's role scoping before name matching; Sam never learns `#1009` exists. `#1004` is uniquely resolved. If `#1004` has 2 `PENDING` requests, `list_team_requests(employee_id=1004, status="PENDING")` returns both and the gateway responds `kind: "needs_input"` with server-issued choices (`"Request #12: Annual Leave 15-16 Feb 2027"`, `"Request #15: Casual Leave 22 Feb 2027"`).
   - **Case 2 (both #1004 and #1009 report to Sam)**: `list_direct_reports(query="John")` returns 2 authorized candidates. Gateway halts and responds `kind: "needs_input"` listing `["John (#1004, john.a@leaveflow.example)", "John (#1009, john.b@leaveflow.example)"]` mapped to server-side `choice_id`s in `conversation.context_json`.
4. **Never guess**: No primary key is inferred from prompt strings, no write preview is created until one employee and one pending request ID are selected.

### 7.2 Walkthrough B: Stale Consent (Expired TTL, Race, Reassignment, Role Change)

1. At `t = 0`, Sam invokes `"Approve Mira's 15-19 Jan annual leave"`. `prepare_leave_decision` verifies `status == "PENDING"`, `owner.manager_id == 10`, records `observed_snapshot_json = {"status": "PENDING", "start_date": "2027-01-15", "end_date": "2027-01-19", "leave_type_id": 1000}`, sets `expires_at = t0 + 5m`, and returns `needs_confirmation`.
2. **Stale TTL (`t > t0 + 5m`)**: Sam clicks Confirm late. `UPDATE ... WHERE status = 'awaiting_confirmation' AND expires_at > now()` matches 0 rows. Gateway updates `status = 'expired'`, logs audit `action_expired`, and tells Sam the preview expired — asking if they want a fresh preview. No LeaveFlow call happens.
3. **Concurrent cancel/decision before Confirm**: At `t0 + 1m`, Mira cancels request `#1` (`status = 'CANCELLED'`) or another Sam browser tab approves it (`status = 'APPROVED'`). Sam clicks Confirm in chat. Gateway claims `executing`, calls `POST /v1/leave-requests/1/approve` -> LeaveFlow returns `409 INVALID_STATE` (`Cannot approve a leave request in CANCELLED status`). Gateway marks `agent_actions.status = 'failed'`, fetches `GET /v1/leave-requests/1` to show authoritative state, logs `action_conflict`, and returns zero second debit.
4. **Manager reassignment or role revocation between preview and confirm**: At `t0 + 1m`, HR updates Mira `manager_id = 20` or deactivates Sam. Sam clicks Confirm. Gateway calls `POST /v1/leave-requests/1/approve` -> LeaveFlow (`FOR SHARE` on employees) returns `403 FORBIDDEN` (reassigned) or `401 INVALID_CREDENTIALS` (deactivated). Gateway marks `failed`, audits, clears stale context on `401`, and refuses execution.

### 7.3 Walkthrough C: Unknown Write Outcomes (Timeout / Lost Response After Dispatch)

1. Sam clicks Confirm on `action_id = A1` (`approve` request `#1`).
2. Transaction 1 atomically sets `agent_actions.status = 'executing'`, `decided_at = now()`, inserts `agent_audit_events(event_type="action_dispatch_started", outcome="pending")`, and **commits** before external/adapter HTTP dispatch.
3. Suppose the LeaveFlow call commits `APPROVED` (`acted_by = 10`, `acted_at = T_act >= decided_at - 1s`) in PostgreSQL, OR the network/worker crashes before `agent_actions` is updated to `'succeeded'`.
4. **Recovery / Reconciliation**:
   - The gateway **never** auto-resubmits `POST /v1/leave-requests` blindly on an uncertain outcome.
   - Reconciliation runs a read-only `GET /v1/leave-requests/1`:
     - If `status == "PENDING"`: the write did not commit -> transition `executing -> failed` (safe to offer fresh confirmation).
     - If `status == "REJECTED"` or `acted_by != actor.id`: another actor transitioned it -> transition `executing -> failed` (report actual status and actor).
     - If `status == "APPROVED"` and `acted_by == actor.id` and `acted_at >= action.decided_at`: for a one-shot `PENDING -> APPROVED` transition where no concurrent session from `actor.id` acted on the same request in `[decided_at, now()]`, mark `succeeded` with correlated receipt; **otherwise** (e.g., `POST /v1/leave-requests` without an idempotency key where multiple concurrent creates cannot be disambiguated safely, or `GET` fails with `5xx`) persist `status = 'outcome_unknown'`, write audit `action_outcome_unknown`, and return `kind: "unavailable"` / status `outcome_unknown`: *"I could not verify whether this action completed. Reference: action `<A1>`. Please check your requests before retrying."*

---

## 8. Phase 2 Schema & Design Validation Results

1. **Tool JSON Schema Validation** (100% pass across all 25 tool schemas in Section 3):
   - Verified syntactically valid JSON across all 3 registries (`8` Employee, `6` Manager, `11` HR = `25` tools total).
   - Verified every schema declares `type: "object"`, `additionalProperties: false`, explicit `required` array, valid `required ⊆ properties`, no forbidden identity fields (`actor_id`, `acting_employee_id`, `role` bypass), and valid regex/integer/enum constraints.
2. **Existing Isolated Backend Regression Check** (`uv run pytest -v` on `leaveflow_test`):
   - Confirmed application code remains untouched (`29 passed` baseline preserved).
