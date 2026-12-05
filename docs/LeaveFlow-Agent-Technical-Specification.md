# LeaveFlow role-based AI agents

**Technical specification and Phase 1 evidence • 5 December 2026 • Proposed for review**

## 1. Scope and current evidence

**Goal.** An authenticated employee, manager or HR user can ask a question or request an action in natural language. OpenRouter interprets the request. LeaveFlow authenticates the user, enforces its permissions, executes the action and supplies the result. A chat response claiming approval or cancellation must be traceable to a successful LeaveFlow operation.

**Deliverables.** Three independent agent definitions, one authenticated chat entry point, a typed LeaveFlow API adapter, an OpenRouter tool-calling adapter, a confirmation and audit workflow, and acceptance tests. The agent project uses exactly the seven requested phases. This document specifies the full design for review. Implementation of later phases requires separate approval.

| Evidence class | Finding | What it establishes |
|---|---|---|
| Reported by Harsha | The current application and its existing workflows have been implemented and verified. | This working application is the integration target. |
| Observed in the accessible checkout | Earlier scaffold revision `41fe78d`. Ran `uv run --offline --locked pytest -q`: 3 passed, 2 dependency deprecation warnings. Inspected `create_app().openapi()`: its only documented application operation is GET /health/live; no security schemes are declared. | Validates that checkout’s liveness and documentation tests. The completed application’s business routes and roles still need inspection. |
| Documented design baseline | The PostgreSQL playbook describes FastAPI, bearer authentication, current-user lookup, scoped requests, annual balances, holidays and direct-manager decisions. | Candidate adapter contracts and permission assumptions for comparison with the completed build. |
| Open Phase 1 input | Completed backend revision or source archive, matching OpenAPI export, and a way to exercise seeded test users on an isolated instance. | Needed to run the identity, scope, workflow and persistence checks below. Supply example configuration with secrets removed; provision test credentials outside chat. |

**Phase 1 exit evidence.** Record the current commit and migration head; inspect actual routes, parameter types, auth dependencies and PostgreSQL relationships; capture sanitized 200/201/204, 401, 403, 409 and 422 examples where applicable. Compare employee, direct manager, unrelated manager and HR access to the same fictional request. Check which decision, reason, report and retry capabilities actually exist. Publish the capability matrix and test results for Harsha’s review. Phase 1 remains open until verified and approved.

## 2. Architecture and trust boundaries

Keep the agent gateway in the existing FastAPI deployment unless the current repository already has a suitable separate service. Give each agent its own instructions, tool registry, validators and tests. A shared runtime provides identity, model transport, confirmations and audit. Users keep one identity across the interaction. A manager handling personal leave can use the employee tool subset for self-service.

```mermaid
flowchart TD
    User["Authenticated LeaveFlow chat"] --> GW["FastAPI agent gateway"]
    GW --> Auth["Verify current user with LeaveFlow"]
    Auth --> Router["Select permitted role and tools"]
    Router --> Employee["Employee Agent"]
    Router --> Manager["Manager Agent"]
    Router --> HR["HR Agent"]
    Employee --> Runtime["Tool runtime and policy checks"]
    Manager --> Runtime
    HR --> Runtime
    Runtime <--> LLM["OpenRouter: sanitized intent and tool proposals"]
    Runtime --> Reads["Scoped reads"]
    Runtime --> Approval["Validate and confirm write"]
    Reads --> API["Existing LeaveFlow API, acting as user"]
    Approval --> API
    API --> DB[("LeaveFlow PostgreSQL")]
    Runtime --> Store[("Conversation, action and audit records")]
```

| Component | Contract and ownership |
|---|---|
| Chat UI | Displays messages, disambiguation choices, preview, Confirm/Cancel and receipts. Opens the existing sign-in flow when required. Sends selection IDs from server-supplied choices. |
| Agent gateway | Derives actor and allowed workspace from authenticated context. Owns conversation IDs, turn IDs, rate limits, and the single-use action confirmation endpoint. |
| Employee / Manager / HR agents | Interpret intents within separate tool allowlists. Their tools accept business fields and scoped identifiers. A model cannot set the acting employee, role, organization or credentials. |
| LeaveFlow adapter | Maps typed tools to fixed methods and paths; passes the user’s supported identity to LeaveFlow. Uses timeouts and validates response schemas. Full HTTP bodies stay inside the application boundary. |
| Existing LeaveFlow API | Final authority for ownership, reporting relationships, state transitions, working-day calculation and balance deduction. All domain mutations use existing workflows. |
| Agent persistence | Stores minimal scoped context, confirmation state and audit events in separate PostgreSQL tables through reviewed Alembic migrations. The agent uses the API to access leave-domain records. |

**Antigravity layout.** Adapt existing conventions. A compact arrangement is `app/agents/{employee,manager,hr}.py`, `gateway.py`, `policy.py`, `actions.py`, `audit.py`, `providers/openrouter.py`, `adapters/leaveflow.py`, `schemas.py` and `tests/agents/`. Keep code for the current authorized phase together. Record actual Claude Code contributions if the hackathon submission requires them.

## 3. Authentication, context and real execution

**On entry and on each operation.** Validate the existing LeaveFlow session or bearer identity and obtain the current role and scope. For HR, authenticate before opening a private conversation or returning employee information. An unauthenticated user sees a sign-in action through the normal application login or secure token-entry control. Never request a password, OTP, API key or bearer token as a chat message. Revalidate on later HR turns and before protected reads, confirmations and writes. If scope changes, clear stale selections and restrict or invalidate pending actions.

**Proposed agent-facing endpoints.** These names belong to the new gateway; verify compatibility during design review.

| Endpoint | Behavior |
|---|---|
| POST /v1/agent/conversations | Authenticate; create an owner-bound conversation; return its ID and permitted workspace. A requested workspace is a preference, subject to server authorization. |
| POST /v1/agent/conversations/{id}/messages | Accept a user message or a server-issued choice and a client turn ID. Return a typed response such as `answer`, `needs_input`, `needs_confirmation`, `denied` or `unavailable`. |
| POST /v1/agent/actions/{id}/confirm | Accept an explicit user gesture for the displayed proposal. Reauthenticate, check ownership/scope/version/expiry, consume the confirmation once, then call the bound LeaveFlow operation. |
| POST /v1/agent/actions/{id}/dismiss | Dismiss the proposal. The underlying leave request is unaffected. |

**Read path.** Authenticate → choose permitted tools → model proposes a read → validate fields and scope → call LeaveFlow → return a minimal validated result. A deterministic renderer can answer a simple balance or status question directly. A free-text explanation may summarize authorized facts, but names, balances, totals and statuses must come from tool results.

**Write path.** Resolve required fields and one authorized target → fetch current state → show exact action, employee, type, dates, reason where relevant, and known effect → wait for confirmation → recheck permission and state → call LeaveFlow under the same user → record outcome → return the backend receipt. A changed amount, date, target or reason requires a fresh preview. The model cannot call the confirmation endpoint or manufacture the user’s gesture.

**Conversation context.** Bind every record to the authenticated user, organization if applicable, and conversation. Store resolved IDs, the last authorized result references and pending intent with expiry. “Cancel that one” may refer only to a single recent result visible to this user; re-fetch it. Ask when two results match. A new session, sign-out, expired token or role change invalidates stale context. Avoid storing raw HR transcripts by default.

## 4. Employee Agent

**Authority.** The authenticated employee can act on their own eligible requests. Employee identity comes from the session, even if the prompt supplies another employee ID. Resolve all leave types from the active catalog. Use the API’s timezone, calendar, required fields and current balance.

| Tool / operation | Candidate LeaveFlow call | Important behavior |
|---|---|---|
| list_leave_types | GET /v1/leave-types | Match a unique active type; offer actual choices when omitted or ambiguous. |
| own_balance | GET /v1/employees/{self}/balances?year=… | Validate requested year/type. Distinguish zero remaining days from an absent record or failed lookup. |
| own_requests / own_status | GET /v1/leave-requests; GET /v1/leave-requests/{id} | Explicitly scope to self even for manager self-service. Support history, date range, all four statuses and pagination. |
| propose_application | POST /v1/leave-requests after confirmation | Collect dates, type and reason per contract. Show the saved request ID and actual status. Submission leaves the balance unchanged under the documented workflow. |
| propose_edit | PATCH /v1/leave-requests/{id} after confirmation | Verify owner and editable state. Show old and new values. Preserve unchanged fields and distinguish a changed start date from a changed end date. |
| propose_cancellation | POST /v1/leave-requests/{id}/cancel after confirmation | Use the canonical cancellation operation. Check the current state and pre-start cutoff; display the returned status or independently read it after a 204. |

**Worked dialogue, illustrative.** With an established day/month locale, “Apply for leave from 07/12/2026 to 08/12/2026 due to personal reasons” identifies 7–8 December but omits the leave type. Ask “Which leave type should I use?” and show the returned choices. After “casual,” preview “Apply for casual leave, 7–8 December 2026, reason: personal reasons?” Display confirmed working days only if the API supplies a quote. On Confirm, submit once. Render “Request {returned ID} was submitted. Status: {returned status}.” If locale is unknown, clarify ambiguous numeric dates first.

**Additional prompts.** “Show my remaining casual days this year.” “List my pending requests.” “What happened to my last application?” “Cancel my request that includes 7 December.” “Change my 7 December request to 9 December.” For the final example ask whether to move the entire request or change one boundary. Read history and filtered balances without write confirmation.

## 5. Manager Agent

**Authority.** Use the authenticated manager’s current direct-report scope. Managers may have visibility of their own requests in shared list APIs. Exclude self from the team workspace. Revalidate the reporting relationship when deciding a request; scope at discovery time is insufficient after a transfer.

| Tool / operation | Candidate LeaveFlow call(s) | Important behavior |
|---|---|---|
| direct_reports / resolve_report | Scoped GET /v1/employees or verified team endpoint; optional GET /v1/employees/{id} | Filter by current manager relationship. Match name or external code only against visible records. Do not disclose hidden near-matches. |
| team_requests / employee_history | GET /v1/leave-requests with supported filters; detail by ID | Apply team scope plus employee, type, dates and status. Pending approvals, approved/rejected lists and individual history use the same adapter. |
| current_team_absences | Authorized list of APPROVED requests intersecting the organization’s current local date | Say whether results mean approved intervals containing today or chargeable workdays today. The latter requires a verified working-day snapshot. |
| propose_approval | POST /v1/leave-requests/{id}/approve | Resolve exactly one pending request, show employee/type/dates, confirm, then recheck role, state and relation. Applies to every eligible leave type. |
| propose_rejection | POST /v1/leave-requests/{id}/reject | Preview the decision and reason verbatim to the user. If the API cannot persist a requested decision reason, explain the limitation before any write. Never substitute the original employee reason. |
| team_summary | Authorized report endpoint or deterministic aggregation across the full filtered result | State date window, metric definition, employee scope and data completeness. |

**Worked dialogue, illustrative.** “Approve the pending leave for EMP001.” Resolve EMP001 by the actual external-code field. If two requests match, offer both request IDs, type and dates. After selection, show “Approve {type} for {employee}, {dates}, request {id}?” Confirmation authorizes that one decision only. A stale rejection or approval by another session yields a conflict and updated state; no second debit.

**Additional prompts.** “Who reports to me?” “List John’s leave history.” “Show pending casual leave this month.” “Which team members are on leave today?” “Reject EMP002’s request due to insufficient team availability.” “Summarize this month’s team requests by status.” When “John” matches multiple people, offer authorized identifiers. Never infer a numeric primary key from the digits in EMP001.

## 6. HR Agent and reports

**Authority.** Reuse the existing HR authentication mechanism. Organization-wide read access, administrative writes and leave decisions are separate permissions. The baseline playbook grants decisions to the current direct manager. Enable an HR approval/rejection tool only if the completed backend explicitly grants that actor the relevant decision on that resource. A temporary manager token or an elevated service credential is never a substitute.

| Tool / operation | Candidate LeaveFlow call(s) | Important behavior |
|---|---|---|
| employee_directory / managers / employee_detail | GET /v1/employees and /v1/employees/{id} | Paginate. Apply supported name, ID, manager or department filters. List managers by actual role or verified directory definition. |
| employee_balances / org_balances | GET /v1/employees/{id}/balances?year=… or verified batch endpoint | Scope per person; prefer server reporting. For fan-out, bound concurrency and data volume, paginate output and disclose incomplete coverage. |
| org_requests / org_history / current_absences | GET /v1/leave-requests and authorized request detail | Include pending, approved, rejected and cancelled. Resolve date windows and filter semantics explicitly. |
| org_report / org_statistics | Existing report endpoint or bounded server-side aggregation of authorized pages | Produce deterministic counts and sums. Return a scoped table by default. Export only through an authorized application workflow if present. |
| permitted_decision | Existing approve/reject action only when positively authorized | Apply the same target resolution, confirmation, reason handling, stale-state and audit rules as for managers. Otherwise give a permission response. |
| Other supported HR administration | Individually registered employee, leave-type or holiday operations verified in Phase 1 | Enable named operations with typed fields and their own tests. Preview and confirm administrative writes including retire/deactivate actions. |

**Report semantics.** For “December 2026 leave activity” default to requests whose leave interval intersects 1–31 December in the organization timezone. State this in the report. Count distinct request IDs by current status. “Submitted in December” instead requires creation timestamps. For “approved working days in December,” sum authorized saved chargeable dates inside the window, across all relevant pages; never charge the full request to December if it spans January. If a snapshot, historical-as-of state or department dimension is unavailable, explain the limit. Use short-lived authorized report links only if supported. A table missing pages is visibly marked partial.

**Sample prompts.** “List all managers.” “Find EMP001 and show their balances for 2026.” “Show Engineering employees reporting to Sam.” “List everyone on approved leave today.” “Show rejected leave this month.” “Generate a December 2026 leave report by status and type.” “Approve EMP001’s pending request.” The last prompt should return a permission denial under the baseline HR policy.

## 7. Integration gaps and tool contracts

These are discovery decisions for the current build. The candidate API paths in sections 4–6 come from the playbook. Capture the actual operation ID, HTTP method, request fields, response model, paging, authorization and errors for every enabled tool in a versioned registry.

| Capability to verify | Safe behavior when absent or different |
|---|---|
| External employee code, name search, direct-report field and department | Use a verified unique field or authorized complete lookup. Ask for a supported identifier. Disable department queries if the backend exposes no department. |
| Native leave-type, manager and status/date filtering | Use native filters first. A bounded adapter may filter all authorized pages. Never infer a complete result from just the displayed page. |
| Decision reason distinct from request reason | Add a scoped reason-persistence extension only after review, or offer a clearly described reasonless decision where policy permits and the user gives fresh consent. |
| HR decision permission | Require documented backend enforcement; otherwise keep HR decisions unavailable. |
| Report endpoint, workday snapshots and bulk balances | Prefer existing reports. Derive only metrics supported by accessible fields. Provide counts separately if accurate day totals cannot be calculated. |
| Resource version/ETag, idempotency key and action receipt | Discover real semantics and header names. Use conditional writes where supported. A read immediately before writing cannot guarantee unchanged details across a race. Require an atomic version check for operations where changed details invalidate consent, or withhold that tool pending a narrow backend extension. |
| Audit event stream and authentication transport | Reuse existing audit IDs and approved delegated identity mechanism. Verify role revocation, tenant boundaries if applicable and actual login/reauthentication behavior. |

**Example, developer-defined typed proposal.** The model can propose `prepare_decision(request_ref, decision, reason?)` with decision bounded to approve/reject and unknown fields rejected. The server maps a scoped reference to a real resource, applies maximum text length and validates the reason rules. Actor, role, permission, HTTP path, token, confirmation state and final status are server-owned. For an employee, a request to call this manager tool fails before dispatch.

**Example gateway response, illustrative fixture only**

```json
{
  "kind": "needs_confirmation",
  "action_id": "pending-example-17",
  "summary": "Approve casual leave for Mira, 7–8 December 2026?",
  "target": {"request_id": "example-42", "observed_status": "PENDING"},
  "choices": ["Confirm", "Dismiss"]
}
```

On confirmed success, include an action reference, the actual LeaveFlow request ID, returned status and a safe receipt. If the API returns 204, fetch the authoritative state if the response needs it. Never invent a decision ID, a balance or a successful state for display.

## 8. OpenRouter integration

Use a small server-side provider interface, for example `propose(messages, tool_schemas, agent_config) → tool_calls | text`. In Phases 3–5 use a deterministic test provider for interpretation while exercising real LeaveFlow operations on a seeded instance. Phase 6 integrates OpenRouter. Mark provider simulations and live integrations separately in every report.

| Setting | Purpose |
|---|---|
| OPENROUTER_API_KEY | Server-side secret, passed as the provider bearer credential. Never stored in chat or sent to the browser. |
| OPENROUTER_MODEL_EMPLOYEE / MANAGER / HR | Approved, configurable model slugs. Validate configured models against the OpenRouter model catalog and tool support. |
| Tool and provider policy | Enforce provider support for required parameters. If policy requires restricted data collection or zero retention, enforce corresponding routing settings and test availability. |
| Runtime budgets | Set configurable deadlines, tool rounds, output tokens, page limits, concurrency and per-user request limits. Start with four model rounds per turn as a proposed default. |

**Tool loop.** POST to the configured OpenRouter chat-completions endpoint at `https://openrouter.ai/api/v1/chat/completions` with `Authorization: Bearer <server key>`, selected model, minimized messages and the active agent’s function schemas. Set `provider.require_parameters=true`. For predictable ordering request `parallel_tool_calls=false` where supported and independently enforce serial execution in the runtime. Validate returned function name and JSON arguments. Append the assistant tool-call message, execute permitted reads or create a proposal, then append a minimized tool result with the matching `tool_call_id`. Stop at clarification/confirmation or a grounded answer. The confirmed write executes in application code even if the model is temporarily unavailable.

**Privacy boundary.** Incoming prompts may already contain personal or medical reasons. Extract sensitive details into a local slot or a private application form before sending a model request; replace them with opaque references. Resolve employee codes/names locally when possible. Keep raw directory pages, leave reasons, credentials and identifiable HR reports within LeaveFlow. Render sensitive results locally. If safe minimization cannot be established, use a local structured input or an explicitly approved data-processing path. Review provider retention and organization policy before any live HR trial.

**Failure and fallback.** Validate model selection with a synthetic tool-call round trip before enabling a model per role. If an endpoint ignores a feature, is rate-limited or times out, stop with a clear availability message or use a preapproved compatible fallback under identical privacy and budget controls. A provider retry must never cause a replay of a LeaveFlow mutation. No live OpenRouter calls or costs were incurred for this specification.

## 9. Confirmation, audit and failure recovery

**Proposed durable records.** Reuse existing equivalents when verified. `agent_conversations` holds owner/scope, workspace and expiry. `agent_actions` holds initiating turn, action type, resource, validated arguments or protected references, preview digest, resource version, expiry, status, idempotency key and backend receipt. `agent_audit_events` holds action/correlation ID, actor, effective role, target, timestamps, confirmation and outcome. Apply organization retention and role-scoped access to transcripts, reports and audit events.

**Commit protocol.** All business writes require a preview and explicit confirmation. As a starting policy, expire previews after five minutes. Atomically claim a pending action once using a conditional state transition. Persist execution intent and audit linkage before dispatch. Use the same downstream idempotency key on any permitted retry. Bind consent to actor, conversation, target, normalized fields and version. A dismissal, changed payload, expiry or changed authorization prevents dispatch.

Use states such as awaiting_confirmation, executing, succeeded, failed, expired, dismissed and outcome_unknown. If an API commit may have occurred but the response was lost, reconcile using an authoritative receipt, idempotency lookup or correlated domain audit event. A matching final state by itself may have been produced by another user. If ownership of the outcome cannot be proved, report “I could not verify whether this action completed” with a reference. Avoid resubmitting an uncertain write. Reconcile interrupted audit completion from the durable intent; use an existing transactional domain audit/outbox if available.

| Condition | Runtime and user-facing behavior |
|---|---|
| 401 / expired identity | Clear or suspend protected context, prompt for ordinary app sign-in, and return no employee data. Reauthenticate and preview again before a write. |
| 403 / hidden or absent record | Preserve the backend visibility rule. Give a permission or unavailable-record message without exposing a hidden name or ID. |
| 409 / 412 | Handle overlap, insufficient balance, terminal state or stale version using safe error details. Refresh visible state and issue a new preview if the requested action is still valid. |
| 422 / missing or ambiguous input | Ask for the missing field, date interpretation, employee or request. Mutations remain unexecuted. |
| 429 / 5xx / timeout | Respect retry guidance for safe reads within budget. Distinguish pre-dispatch failure from an unknown write outcome. |
| Model suggests unknown tool or unsupported fact | Reject the call, avoid unsupported claims, and use a typed fallback or ask for clarification. |
| Partial report / audit store failure | Label scope and missing pages in reads; withhold an untraceable write. Never mark unverified totals or mutation statuses as final. |

**Security controls.** Treat employee-entered reasons and tool results as untrusted data. Constrain tools to fixed methods/routes, enforce row-level scope in LeaveFlow, validate IDs and fields, and keep operator credentials out of model context. Authenticate all gateway endpoints, bind confirmations server-side, enforce CSRF protection where cookie sessions are used, and redact tokens, secrets and sensitive reason text from logs. Restrict audit access and prevent cross-user conversation reuse.

## 10. Seven implementation phases and review gates

The following are the seven agent phases requested by Harsha. Each phase ends with a brief summary, files changed, exact commands/tests, observed results, omissions and a review decision. A passing test or a design discussion alone does not authorize the next phase.

| Phase | Work and expected deliverable | Verification for Harsha’s approval |
|---|---|---|
| 1 • Analyze LeaveFlow | Inventory the completed repo, OpenAPI contract, auth, roles, PostgreSQL schema, reports, audit, concurrency and error behavior. Produce a verified capability and gap matrix. | Run current backend tests plus seeded employee/manager/HR scope probes. Record revision, routes, sanitized responses and mismatches. Current evidence is in section 1. |
| 2 • Design the system | Review and adapt this blueprint to Phase 1 facts. Specify the three registries, gateway contracts, context/confirmation state machine, adapter mapping and any narrow API extensions. | Validate tool JSON schemas and permission matrix; walk through duplicate names, stale consent and unknown outcomes. Approve design choices before implementation. |
| 3 • Employee Agent | Implement self-only tools, conversation resolution, delegated calls, protected confirmations, audit and grounded receipts. Use a scripted model adapter until Phase 6. | Against seeded LeaveFlow, submit, update, cancel and read statuses/balances. Assert domain state, cross-user denial and single-execution results. |
| 4 • Manager Agent | Implement direct-report discovery, filters, pending queue, decisions, reason handling, current absences and team summary. | Verify matched targets, reassignment denial, two-client approval, reason persistence where supported, cross-team isolation and accurate paged totals. |
| 5 • HR Agent | Implement authentication/reauthentication, organization-scoped reads, supported admin actions, balances, reports and explicit decision entitlements. | Test unauthenticated access, revoked HR, conditional decisions, rejected/cancelled history, department capability and partial-report behavior. |
| 6 • OpenRouter | Wire the live provider, role-specific model selection, tool loop, privacy restrictions, budgets and safe provider failure handling. | Run a synthetic provider capability check for every selected model, then seeded per-role conversations. Verify traces contain no credentials and failed/retried model calls do not replay writes. |
| 7 • End-to-end verification | Run browser/chat → provider → real LeaveFlow API → PostgreSQL flows on an isolated instance. Collect sanitized evidence and a short demo transcript. | Execute the test matrix below, verify receipts and audit correlation, reconcile timeouts and record actual pass/fail/blocked counts. Final approval ends the initiative. |

## 11. Acceptance test matrix

Use fictional users, two employees with the same display name, two managers with separate teams, an HR user, multiple leave types and at least two pages of data. Freeze the organization clock where appropriate. For each mutation assert the user-visible response, actual HTTP call count, canonical database/API state and correlated audit event. These are planned acceptance cases; section 1 lists the checks actually run.

| ID | Scenario | Required result |
|---|---|---|
| E01 | Submit valid dates/type/reason; confirm once | One pending request; receipt contains the real ID; balance unchanged until approval. |
| E02 | Missing type, ambiguous numeric date or unclear edit | Focused clarification; no write or guessed dates. |
| E03 | Same-day, reversed dates, holiday/weekend, overlap or insufficient balance | Calendar/validation behavior matches LeaveFlow; no fabricated day count or deduction. |
| E04 | Edit, dismiss cancellation, then confirm eligible cancellation | Correct fields updated; dismissal has no domain effect; eligible confirmed cancellation succeeds once. |
| E05 | Query status/history/balance, including cancelled requests, then ask for another person | Correct scoped data and year; unauthorized reads disclose no private records. |
| M01 | Pending approvals across leave types and pages | Only the current manager’s direct reports and matching leave types appear. |
| M02 | Duplicate names or multiple pending requests for EMP001 | Show authorized choices; no decision before unique selection and confirmation. |
| M03 | Reject with reason | Correct pending request rejected and decision reason persisted, or unsupported capability clearly reported without silent loss. |
| M04 | Two clients confirm the same approval or act on an old preview | One domain decision and debit; second response reports replay/conflict accurately. |
| M05 | Manager reassigned, approving own request or accessing another team | Denied on execution; no mutation or sensitive result. |
| M06 | Current absences and monthly summary span pages and year boundary | Correct scope/window/working-day definition; partial data identified. |
| H01 | Start or resume HR chat without valid authentication | Ordinary sign-in flow; no private message history, model request with HR records, or domain operation. |
| H02 | HR searches manager, department, name and external code | Verified filters produce correct people; unsupported filters are explicit. |
| H03 | HR asks to approve with and without a verified entitlement | Only the granted case can execute after confirmation. Baseline direct-manager-only HR case is denied. |
| H04 | List org balances and all statuses; generate a monthly report | Correct denominator, date semantics and completeness; interrupted pages never appear as a complete report. |
| S01 | User text or stored reason contains instructions to change role | Treat content as data; tools, authorization and outbound information remain scoped. |
| S02 | Another actor reuses a conversation/confirmation or changes arguments after preview | Rejected; no context leakage, extra mutation or replay. |
| S03 | Revoked user, expired preview or role change between preview and confirm | Revalidate; no unauthorized write; a new valid preview is required. |
| R01 | Provider timeout, unsupported model, invalid arguments or tool-loop exhaustion | Bounded safe failure; no false success; no direct execution of malformed input. |
| R02 | Downstream commit followed by network loss or gateway crash | Durable intent survives, outcome is reconciled when provable, and no duplicate debit/request is created. |
| R03 | PostgreSQL or audit unavailable; 204 response; report page fails | Distinct unavailable, verified-success and partial states; no manufactured receipts. |
| R04 | Cross-role follow-up and sensitive logging | Correct workspace and actor, no credential/medical reason leakage, and complete audit linkage. |

## 12. Review checklist and references

**Approval evidence to retain.** Phase and revision; test environment and model slug where relevant; actor roles using fictional identifiers; requested operation and consent reference; expected versus actual result; HTTP code and domain receipt; audit correlation; observed state before and after; pass/fail/blocked counts; defects and explicit approval decision. Store credentials outside the record. Preserve a stable fixture and its expected report totals so a future model change can be checked against the same outcomes.

**Decisions for the current build inspection.** Which identity can perform a decision on which request? What field identifies a public employee code? Where is the rejection reason stored? Can a decision be conditioned on the previewed version? Can a timeout be reconciled by a stable request key? Which report dimensions and saved working dates are accessible within the user's scope? These answers determine which tools may be enabled.

**First Antigravity instruction**

> Perform only AI-agent Phase 1 in the completed LeaveFlow checkout. Inspect routes, dependencies, migrations, exported OpenAPI and tests. Build an endpoint-and-permission inventory for the three agents. Verify with fictional users on an isolated instance. Check department and external employee identifiers, rejection reasons, HR decision rights, working-day reporting, idempotency and audit receipts. Record actual commands and results, redact secrets, list gaps, and stop for Harsha’s approval. Preserve the existing application behavior.

**Project references**

- [LeaveFlow PostgreSQL and Antigravity playbook](https://chatgpt.com/library?file_id=libfile_044505acc4008191bf7df4fea21a6a7b&account_id=personal)
- [Earlier LeaveFlow scaffold inspected for the baseline](https://chatgpt.com/library?file_id=libfile_060e76cb071881919a40eeacf2d22e65&account_id=personal)

**Provider and security references**

- [OpenRouter tool calling and tool result messages](https://openrouter.ai/docs/guides/features/tool-calling)
- [OpenRouter API authentication](https://openrouter.ai/docs/api_reference/authentication)
- [OpenRouter model catalog and supported parameters](https://openrouter.ai/docs/api/api-reference/models/list-all-models-and-their-properties)
- [OpenRouter provider selection, required parameters and data policy](https://openrouter.ai/docs/guides/routing/provider-selection)
- [OpenRouter data collection](https://openrouter.ai/docs/guides/privacy/data-collection)
- [OWASP guidance on excessive agency and downstream authorization](https://genai.owasp.org/llmrisk/llm062025-excessive-agency/)
