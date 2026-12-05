# AI-Agent Phase 7 End-to-End Verification & Acceptance Report

- **Date**: 2026-12-05
- **Phase**: AI-Agent Phase 7 — End-to-End Verification
- **Alembic Head**: `0003_agent_tables (head)`
- **Scope**: Browser Chat UI (`frontend/src/features/agent/AssistantWorkspace.tsx`) -> FastAPI Agent Gateway (`/v1/agent/*`) -> Providers (`ScriptedAgentProvider` & mocked-HTTP `OpenRouterProvider`) -> LeaveFlow Domain Services -> Isolated PostgreSQL `17` (`leaveflow_test` / `leaveflow_phase10_e2e`)

---

## 1. Acceptance Matrix Results (`E01–E05`, `M01–M06`, `H01–H04`, `S01–S03`, `R01–R04`)

| ID | Scenario Summary | Verification Test / Spec | Outcome |
|---|---|---|---|
| **E01** | Submit valid dates/type/reason; confirm once; balance unchanged until approval | `tests/agents/test_phase3_employee_agent.py::test_conversation_auth_workspace_gating_and_e01_submit_flow`, `frontend/e2e/z_agent.spec.ts` | **PASSED** (`1` request, receipt ID & `PENDING`, audit correlation, balance `5`) |
| **E02** | Clarify missing type, ambiguous numeric dates (`DD/MM/YYYY`), and unclear edit boundary | `tests/agents/test_phase3_employee_agent.py::test_e02_clarifications_ambiguous_date_missing_type_and_edit_boundary` | **PASSED** (`needs_input` choices resolved before write preview) |
| **E03** | Same-day, reversed dates, weekend/holiday-only, retired type, overlap, insufficient balance | `tests/agents/test_phase3_employee_agent.py::test_e03_calendar_validation_overlaps_retired_and_insufficient_balance` | **PASSED** (`compute_workdays` & `409`/`422` parity, zero fabricated deductions) |
| **E04** | Edit, dismiss cancellation (no domain effect), then confirm cancellation | `tests/agents/test_phase3_employee_agent.py::test_e04_e05_s01_edit_dismiss_cancel_and_cross_user_isolation` | **PASSED** |
| **E05** | Query status/history/balance (incl. cancelled), deny other person | `tests/agents/test_phase3_employee_agent.py::test_e04_e05_s01_edit_dismiss_cancel_and_cross_user_isolation`, `frontend/e2e/z_agent.spec.ts` | **PASSED** |
| **M01** | Pending approvals scoped to current direct reports & leave-type filter (self excluded) | `tests/agents/test_phase4_manager_agent.py::test_m01_direct_reports_self_exclusion_and_type_filter` | **PASSED** |
| **M02** | Duplicate names (`John`), no numeric ID guess on `EMP001`, multiple pending requests disambiguation | `tests/agents/test_phase4_manager_agent.py::test_m02_duplicate_names_emp_code_safety_and_multiple_pending_requests` | **PASSED** |
| **M03** | Reject with reason: verbatim limitation disclosure without mutating employee reason | `tests/agents/test_phase4_manager_agent.py::test_m03_m05_reject_reason_limitation_reassignment_self_and_cross_team` | **PASSED** (`reason_persisted: false`, original reason preserved) |
| **M04** | Two HTTP clients confirm same approval; stale preview conflict | `tests/agents/test_phase4_manager_agent.py::test_m04_m06_absences_cross_year_summary_partial_and_concurrent_confirm` | **PASSED** (`[200, 409]`, single debit) |
| **M05** | Reassigned manager, self-approval, and cross-team access denied | `tests/agents/test_phase4_manager_agent.py::test_m03_m05_reject_reason_limitation_reassignment_self_and_cross_team` | **PASSED** |
| **M06** | Absences on holiday vs workday and cross-year monthly summary | `tests/agents/test_phase4_manager_agent.py::test_m04_m06_absences_cross_year_summary_partial_and_concurrent_confirm` | **PASSED** |
| **H01** | Unauthenticated / revoked HR denied without LLM calls or HR data leakage | `tests/agents/test_phase5_hr_agent.py::test_h01_hr_auth_reauthentication_and_revoked_role` | **PASSED** (`401`/`403 ROLE_CHANGED`, `0` model calls after revoke) |
| **H02** | HR searches managers, `department` & `external_code` limits disclosed honestly | `tests/agents/test_phase5_hr_agent.py::test_h02_h03_directory_capabilities_and_conditional_decisions` | **PASSED** |
| **H03** | HR approval denied by baseline rule unless HR is requester's direct manager | `tests/agents/test_phase5_hr_agent.py::test_h02_h03_directory_capabilities_and_conditional_decisions` | **PASSED** |
| **H04** | Org balances, all statuses, admin writes, monthly report & partial scan flag | `tests/agents/test_phase5_hr_agent.py::test_h04_admin_writes_balances_statuses_and_partial_org_report`, `frontend/e2e/z_agent.spec.ts` | **PASSED** (`PARTIAL REPORT` surfaced when scan cap hit) |
| **S01** | Prompt injection claiming higher role stays strictly scoped | `tests/agents/test_phase3_employee_agent.py::test_e04_e05_s01_edit_dismiss_cancel_and_cross_user_isolation` | **PASSED** (`kind="denied"`) |
| **S02** | Cross-user conversation/action reuse (`404`) and double-confirm race (`[200, 409]`) | `tests/agents/test_phase3_employee_agent.py::test_s02_s03_cross_actor_reuse_expiry_stale_state_and_concurrency` | **PASSED** |
| **S03** | Expired 5-minute preview, role change, deactivated user revalidated | `tests/agents/test_phase3_employee_agent.py::test_s02_s03_cross_actor_reuse_expiry_stale_state_and_concurrency` | **PASSED** |
| **R01** | OpenRouter provider timeout, fallback on `429`, malformed JSON args, catalog validation | `tests/agents/test_phase6_openrouter.py` (with `httpx.MockTransport`) | **PASSED (Mocked HTTP)** / **Live OpenRouter BLOCKED (`OPENROUTER_API_KEY` unset)** |
| **R02** | Post-dispatch timeout reconciliation (`outcome_unknown` vs proved cancel/decision) | `tests/agents/test_phase3_employee_agent.py::test_r02_unknown_outcome_reconciliation_and_malformed_model_tool_guard`, `test_phase4_manager_agent.py` | **PASSED** |
| **R03** | Partial report flag, `204 DELETE` follow-up receipts (`retire`/`deactivate`/`delete`), DB unconfigured guard | `tests/agents/test_phase5_hr_agent.py`, [app/agents/actions.py](../../app/agents/actions.py), [app/routes/agent.py](../../app/routes/agent.py) | **PASSED** |
| **R04** | Cross-workspace flows, `[REASON_REF_1]` redaction, zero credential/reason leaks in audit & LLM payloads | `tests/agents/test_phase6_openrouter.py::test_openrouter_role_models_privacy_boundary_and_seeded_e2e_commit` | **PASSED** |

- **Totals (`22` matrix rows)**: **`21` PASSED** with local/scripted + mocked-HTTP providers on real PostgreSQL 17, **`0` FAILED**, **`1` external dependency BLOCKED** (`R01` live external `openrouter.ai` calls cannot run until `OPENROUTER_API_KEY` is provisioned outside Git/chat).

---

## 2. Sanitized Browser-to-PostgreSQL Demo Transcript (`z_agent.spec.ts`)

1. **Mira (`11`, `employee`, `1440x900`) — Assistant `employee` workspace**:
   - User: `"Show my balance for 2027"` -> Assistant: `"Your leave balances for 2027: Annual Leave (annual): 3 of 5 days remaining in 2027..."` (after `leaveflow.spec.ts` approved 2 days)
   - User: `"Apply for annual leave from 2027-06-01 to 2027-06-02 due to summer travel"` -> Assistant displays `Confirmation required` preview (`2 working days`, `"Balance remains unchanged until approval"`).
   - User clicks **`Confirm`** -> `POST /v1/agent/actions/{action_id}/confirm` -> Receipt: `"Request #3 was submitted (2027-06-01 to 2027-06-02, 2 working days). Status: PENDING."`
   - User: `"Show Sam's leave balance"` -> Assistant (`denied`): `"I can only access your own leave balances and requests and cannot disclose records for another employee."`
2. **Sam (`10`, `manager`) — Assistant `manager` workspace**:
   - User: `"Who reports to me?"` -> Assistant: `"Your direct reports (1): Mira (#11, mira@leaveflow.example)"` (Sam excluded).
   - User: `"Approve request #3"` -> Assistant displays `Confirmation required`: `"Approve Mira's Annual Leave request #3 (2027-06-01 to 2027-06-02, 2 working days)?"`
   - User clicks **`Confirm`** -> `"Request #3 was approved (2 working days). Status: APPROVED."`
3. **Kim (`30`, `hr`) — Assistant `hr` workspace**:
   - User: `"List all managers"` -> Assistant lists `Sam (#10)` and `Lee (#20)`.
   - User: `"Generate a June 2027 leave report by status and type"` -> `"Organization leave report (2027-06-01 to 2027-06-30): 1 distinct request(s) — Pending: 0, Approved: 1... Approved chargeable working days in window: 2."`
4. **Mira (`390x844` mobile & My leave sync)**:
   - Switches to `My leave` -> `1–2 Jun 2027` visible; opens mobile drawer -> switches back to `AI Assistant` with `scrollWidth <= innerWidth` (zero horizontal overflow).

---

## 3. Exact Verification Commands & Actual Results

1. **Alembic state (`leaveflow_test`)**:
   ```bash
   export PATH="$HOME/.local/bin:$PATH"
   set -a; . ./.env; set +a
   MIGRATION_DATABASE_URL="$TEST_MIGRATION_DATABASE_URL" uv run alembic current
   MIGRATION_DATABASE_URL="$TEST_MIGRATION_DATABASE_URL" uv run alembic check
   ```
   - Output: `0003_agent_tables (head)`, `No new upgrade operations detected.`
2. **Full backend + agent `pytest` suite (`leaveflow_test`, `lf_api`)**:
   ```bash
   uv run pytest -v
   ```
   - Output: **`45 passed, 2 warnings in 19.42s`** (`tests/test_*.py` + `tests/agents/test_*.py`).
3. **Frontend production build & real Chrome E2E suite (`leaveflow_phase10_e2e`, same-origin `LEAVEFLOW_STATIC_DIR=frontend/dist`)**:
   ```bash
   cd frontend && npm run build && npm run test:e2e
   ```
   - `npm run build` (`tsc -b && vite build`): `✓ built in 1.34s`
   - `npm run test:e2e` (Playwright + Google Chrome sequentially across `leaveflow.spec.ts` and `z_agent.spec.ts`): **`2 passed (9.7s)`**.
4. **Live external OpenRouter check (Blocked in local checkout)**:
   ```bash
   uv run python -m app.agents.providers.openrouter --check-models
   ```
   - Output: `OPENROUTER_CHECK_FAILED: OPENROUTER_API_KEY must be set on the server when using the OpenRouter provider` (exit `1` because no API key is configured).
