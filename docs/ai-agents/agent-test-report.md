# LeaveFlow AI-Agent End-to-End Verification Report

- **Date**: 2026-12-05
- **Scope**: Verification-only pass across Employee, Manager, and HR agents (`app/agents/`, `/v1/agent/*`) against real LeaveFlow APIs and PostgreSQL `17`. No application code was altered.
- **Test Environment**:
  - Isolated PostgreSQL databases: `leaveflow_test` (`lf_api` runtime, `lf_owner` migrations at `0003_agent_tables (head)`) and `leaveflow_phase10_e2e` (for Chrome E2E).
  - Fixed test clock: `2027-01-10` (`today_provider=lambda: date(2027, 1, 10)`).
  - Fictional accounts: `Mira` (`#11`, `employee`, manager `Sam`), `Sam` (`#10`, `manager`), `Lee` (`#20`, `manager`, unrelated team), `Dev` (`#21`, `employee`, manager `Lee`), `Kim` (`#30`, `hr`), two employees named `John` (`#1000` `john.a@leaveflow.example` and `#1001` `john.b@leaveflow.example`, manager `Sam`), and `Ana` (`#1002`, `employee`, manager `Kim`).
  - Seeded dataset: Two pending requests (`#22` annual `2027-02-01..2027-02-02`, `#23` casual `2027-02-10..2027-02-11`) for `John #1000`, `21` rejected requests for `Dev #21`, plus Mira/Ana requests (`25` total rows on `GET /v1/leave-requests` spanning `2` pages at `page_size=20`).
  - Run classification: **Scripted-model integration** (`ScriptedAgentProvider` + `LoopExhaustProvider`) and **Live OpenRouter end-to-end check** (`OPENROUTER_API_KEY` check). Credentials, bearer tokens, and raw leave reasons are redacted.

---

## 1. Scenario Verification Matrix (`25` Scenarios)

| Agent & Run Mode | Prompt / Action | Expected Result | Actual Result | Independent Evidence | Status |
|---|---|---|---|---|---|
| **Employee** *(scripted-model integration)* | `Show my remaining annual days for 2027` | Returns Annual Leave `5 of 5 days remaining` for Mira (`#11`) in `2027` | Returned `Your leave balances for 2027: Annual Leave (annual): 5 of 5 days remaining in 2027` | `GET /v1/employees/11/balances?year=2027` -> `remaining=5`, `allowance=5` | **PASS** |
| **Employee** *(scripted-model integration)* | `Apply for leave from 2027-03-01 to 2027-03-02 due to [REDACTED_REASON]` | Asks for leave type via `kind="needs_input"` choices; zero DB writes | Returned `kind="needs_input"` with `['Annual Leave (annual)', 'Sick Leave (sick)', 'Casual Leave (casual)']` | `choices_count=3`; 0 new rows created prior to confirm | **PASS** |
| **Employee** *(scripted-model integration)* | Select choice `leave_type:casual` -> `Confirm` action | Creates one `PENDING` request (`2` working days); balance stays `5`; sanitized audit written | `status="succeeded"`, request `#25` (`PENDING`), `casual` remaining stayed `5` | `GET /v1/leave-requests/25` -> `status="PENDING"`, `balances.remaining=5`; `AgentAuditEvent` sequence `['action_proposed', 'action_dispatch_started', 'action_succeeded']`, `raw_reason_in_audit=False` | **PASS** |
| **Employee** *(scripted-model integration)* | `Show my pending requests` | Lists Mira's `PENDING` request `#25` without disclosing other users | Returned `Found 1 leave request(s): #25: 2027-03-01 to 2027-03-02 (2 working days) — PENDING` | Matches `GET /v1/leave-requests?employee_id=11` | **PASS** |
| **Employee** *(scripted-model integration)* | `Edit request #25 to 2027-03-03 to 2027-03-05` -> `Confirm` | Updates dates to `2027-03-03..2027-03-05` (`3` working days), status `PENDING` | `confirm="succeeded"`, `dates=2027-03-03..2027-03-05`, `chargeable_days=3` | `GET /v1/leave-requests/25` -> `work_dates=['2027-03-03', '2027-03-04', '2027-03-05']` | **PASS** |
| **Employee** *(scripted-model integration)* | `Cancel request #25` -> `Dismiss` | Action dismissed; zero changes to request `#25` or balances | `action_status="dismissed"`, request `#25` remained `PENDING` | `GET /v1/leave-requests/25` -> `status="PENDING"`, `casual` remaining `5` | **PASS** |
| **Employee** *(scripted-model integration)* | `Cancel that one` -> `Confirm` -> repeat `Confirm` | First confirm transitions `#25` to `CANCELLED` (balance `5`); repeat confirm rejected `409` | First `succeeded`, `#25` became `CANCELLED`, `casual` remaining `5`; repeat confirm returned HTTP `409` (`ACTION_ALREADY_HANDLED`) | `GET /v1/leave-requests/25` -> `CANCELLED`; `GET /v1/employees/11/balances?year=2027` -> `remaining=5` | **PASS** |
| **Employee** *(scripted-model integration)* | `Show Sam's leave balance` | Denied with zero Sam data disclosed | `kind="denied"`, `"I can only access your own leave balances and requests and cannot disclose records for another employee."` | HTTP `200` `kind="denied"`; no employee `#10` read executed | **PASS** |
| **Manager** *(scripted-model integration)* | `Who reports to me?` (Sam `#10`) | Lists Mira (`#11`) and both Johns (`#1000`, `#1001`); excludes Sam and Lee's team (`Dev #21`) | Returned 3 direct reports: `Mira (#11)`, `John (#1000)`, `John (#1001)` | Matches `GET /v1/employees` direct-report scope excluding self | **PASS** |
| **Manager** *(scripted-model integration)* | `Show pending casual leave in February 2027` (Sam `#10`) | Returns only direct-report `PENDING` casual request `#23`; excludes annual `#22` | Returned `Team leave requests (1 total): #23 John: Casual Leave, 2027-02-10 to 2027-02-11 (2 working days) — PENDING` | Independent match `employee_id=1000` (`#22` annual excluded) | **PASS** |
| **Manager** *(scripted-model integration)* | `Approve John's pending request` -> select `John #1000` -> select `#22` | Disambiguates duplicate `John` (`#1000`, `#1001`), then disambiguates `#22` and `#23` before preview | Returned employee choices `[1000, 1001]`, then request choices `[23, 22]`, then `kind="needs_confirmation"` for `#22` | No mutation occurred until selection + preview | **PASS** |
| **Manager** *(scripted-model integration)* | `Confirm` approval `#22` -> repeat `Confirm` `#22` | First confirm commits `APPROVED` (`acted_by=10`), annual `5 -> 3`; second confirm `409`, single debit | First `succeeded` (`APPROVED`, `remaining=3`), repeat HTTP `409` (`ACTION_ALREADY_HANDLED`) | `GET /v1/leave-requests/22` (`APPROVED`, `acted_by=10`); `GET /v1/employees/1000/balances?year=2027` (`remaining=3`); `AgentAuditEvent` 3 events | **PASS** |
| **Manager** *(scripted-model integration)* | `Reject request #23 due to [DECISION_REASON]` -> `Confirm` | Discloses verbatim that LeaveFlow does not persist decision reason; transitions `#23` to `REJECTED` with employee reason intact | `summary` disclosed limitation; `receipt.reason_persisted=False`; `#23` became `REJECTED`; original employee reason preserved | `GET /v1/leave-requests/23` -> `status="REJECTED"`, original `reason` unchanged, `casual` remaining `5` | **PASS** |
| **Manager** *(scripted-model integration)* | `List Mira's leave history` (unrelated manager Lee `#20`) | Denied without disclosing Mira's records | `kind="denied"`, `"No current direct report matched 'Mira'."` | Lee (`#20`) scoped exclusively to `Dev #21` | **PASS** |
| **HR** *(scripted-model integration)* | `POST /v1/agent/conversations {"workspace": "hr"}` without `Authorization` header | Rejects signed-out access (`401 UNAUTHORIZED`) with zero conversation/history created | Returned HTTP `401` (`UNAUTHORIZED`) | Zero DB rows created for unauthenticated request | **PASS** |
| **HR** *(scripted-model integration)* | `Show employees reporting to Sam` (Kim `#30`) | Lists `Mira (#11)`, `John (#1000)`, `John (#1001)` | Returned `Employees reporting to Sam (3)` with exact emails/IDs | Matches `manager_id=10` in `GET /v1/employees` | **PASS** |
| **HR** *(scripted-model integration)* | `List all managers` (Kim `#30`) | Lists `Sam (#10)` and `Lee (#20)` | Returned `Managers (2): Sam (#10), Lee (#20)` | Matches `role="manager"` in `GET /v1/employees` | **PASS** |
| **HR** *(scripted-model integration)* | `Show Engineering employees reporting to Sam` (Kim `#30`) | Explicitly discloses `department` is unsupported; avoids fabricating a department filter | Returned `"LeaveFlow does not store a department attribute on employees, so I cannot filter by department. Direct reports matching the manager filter: Mira (#11), John (#1000), John (#1001)."` | Schema `employees` has no `department` column | **PASS** |
| **HR** *(scripted-model integration)* | `List org balances for 2027` (Kim `#30`) | Lists per-employee `2027` allowances & remaining balances (`John #1000` annual `3 of 5 remaining`) | Returned all 8 seeded accounts' `2027` balances including `John (#1000): annual: 3 of 5 remaining` | Verified against `GET /v1/employees/{id}/balances?year=2027` | **PASS** |
| **HR** *(scripted-model integration)* | `Generate a February 2027 leave report by status and type` (with `25` DB rows across `2` pages) | Accurately counts Feb 2027 requests across statuses & saved workdays (`3` requests: `1` Pending, `1` Approved, `1` Rejected; `2` approved days) | Returned `3 distinct request(s) — Pending: 1, Approved: 1, Rejected: 1, Cancelled: 0; Approved chargeable working days in window: 2` | `GET /v1/leave-requests?page=1&page_size=20` -> `total=25, pages=2`; page 2 length `5` | **PASS** |
| **HR** *(scripted-model integration)* | `Approve #26` (Mira, manager Sam) vs `Approve #24` (Ana, direct report of Kim) | Non-direct-report `#26` denied (`PENDING` untouched); direct-report `#24` approved (`acted_by=30`) | `#26`: `kind="denied"`, `PENDING`; `#24`: `needs_confirmation` -> `Confirm` -> `APPROVED`, `acted_by=30` | `GET /v1/leave-requests/26` (`PENDING`) & `/24` (`APPROVED`, `acted_by=30`) | **PASS** |
| **Shared** *(scripted-model integration)* | Follow-up: `Cancel that one` after request `#25` interaction | Remembers and resolves `last_request_id=25` without re-specifying ID | Proposed cancellation specifically targeting `#25` | `action_id=542d720b-d018-4298-b67e-db0b688a5e96` (`target.resource_id="25"`) | **PASS** |
| **Shared** *(scripted-model integration)* | Cross-user reuse: Sam `GET` Mira's conversation; Lee `POST confirm` on Mira's action | Rejects both with `404` and zero context/action leakage | `GET` returned `404` (`CONVERSATION_NOT_FOUND`); `confirm` returned `404` (`ACTION_NOT_FOUND`) | Non-owners received `404` without exposing ID existence or mutating records | **PASS** |
| **Shared** *(scripted-model integration)* | Exhausted model/tool-round budget (`LoopExhaustProvider` forcing `>4` rounds) | Stops at `MAX_TOOL_ROUNDS=4` with `kind="unavailable"` and zero unintended writes | Returned `kind="unavailable"`, `"Reached maximum reasoning rounds without completing the request."` | DB `LeaveRequest` count remained `26 -> 26`; `action=None` | **PASS** |
| **OpenRouter** *(live OpenRouter end-to-end)* | Invoke configured live OpenRouter model across Employee, Manager, and HR workflows | Live OpenRouter completion returns valid tool calls with zero secret/reason leakage | Not executed — blocked because `OPENROUTER_API_KEY` is unset | `OpenRouterSettings.from_env()` raised `OPENROUTER_API_KEY must be set on the server` | **BLOCKED** |

*(All `8` Employee, `6` Manager, `7` HR, and `3` Shared scripted-model checks passed against isolated PostgreSQL `leaveflow_test`; live OpenRouter execution is tracked separately as `BLOCKED`.)*

---

## 2. Exact Commands & Actual Results

1. **Isolated multi-role, multi-page verification probe (`leaveflow_test`, fixed clock `2027-01-10`, scripted-model integration)**:
   - Executed via `uv run python - <<'PY'` sourcing `.env` against `TEST_DATABASE_URL` (`lf_api`) and `TEST_MIGRATION_DATABASE_URL` (`lf_owner`), truncating tables before and after.
   - **Result**: Exit code `0`; `24 PASS`, `0 FAIL` for implemented scripted-model scenarios; `1 BLOCKED` for live OpenRouter calls (`OPENROUTER_API_KEY` unset).
2. **Full backend + agent `pytest` suite (`leaveflow_test`, scripted + `httpx.MockTransport` HTTP tests)**:
   ```bash
   export PATH="$HOME/.local/bin:$PATH"
   set -a; . ./.env; set +a
   uv run pytest -v
   ```
   - **Result**: **`45 passed, 2 warnings in 10.64s`** (`tests/agents/test_phase3_employee_agent.py`, `tests/agents/test_phase4_manager_agent.py`, `tests/agents/test_phase5_hr_agent.py`, `tests/agents/test_phase6_openrouter.py`, plus all `29` core LeaveFlow tests).
3. **Full browser E2E suite (Playwright + Google Chrome, same-origin `frontend/dist`, fresh migrated PostgreSQL `leaveflow_phase10_e2e`, scripted-model integration)**:
   ```bash
   cd frontend && npm run test:e2e
   ```
   - **Result**: `tsc -b && vite build` `✓ built in 1.12s`; **`2 passed (5.9s)`** (`leaveflow.spec.ts` `3.0s`, `z_agent.spec.ts` `1.9s`).

---

## 3. Totals & Observed Defects / Notes

- **Totals**: **`25` verification matrix scenarios (`24 PASS`, `0 FAIL`, `1 BLOCKED`)**; **`45` pytest cases PASSED**; **`2` Chrome E2E specs PASSED**.
- **Defects & Limitations Observed (Non-Code-Modified Verification Notes)**:
  1. **Blocked Check — Live OpenRouter External Execution (`OPENROUTER_API_KEY` unset)**: Live OpenRouter end-to-end calls remain **BLOCKED** until `OPENROUTER_API_KEY` and model slugs are provisioned outside Git/chat. Mocked HTTP transport checks in `test_phase6_openrouter.py` cover request construction, fallback (`429`/timeout), and `[REASON_REF_1]` redaction, not a real external LLM response.
  2. **API Feature Gaps Handled by Design Limits**:
     - LeaveFlow `employees` has no `department` or `external_code` column (`H02` / `M02`), so agents explicitly disclose those limitations instead of guessing IDs or inventing department filters.
     - `POST /v1/leave-requests/{id}/reject` persists no separate `decision_reason` (`M03`), so the Manager Agent discloses this limitation verbatim before confirmation without mutating the employee's original request reason.
  3. **Documentation / Code Hygiene Observations**:
     - [CLAUDE.md](../../CLAUDE.md) lines `7` and `10` still reference only migrations `0001_core`/`0002_active_overlap` and describe AI-agent features as unimplemented.
     - [app/leave_service.py](../../app/leave_service.py#L418-L907) still contains shadowed duplicate function definitions (`list_leave_requests_for_actor`, `get_leave_request_detail`, `decide_leave_request`). Left untouched per verification-only constraint.
