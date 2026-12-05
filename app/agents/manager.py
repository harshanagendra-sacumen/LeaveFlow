"""Manager agent registry, validators, direct-report scoping, and tool executor."""

from datetime import date
from typing import Any, Literal
from uuid import UUID

from pydantic import Field, ValidationError

from app.agents.actions import create_pending_action
from app.agents.adapters.leaveflow import LeaveFlowAdapter
from app.agents.schemas import AgentChoice
from app.agents.tools_common import (
    StrictToolArgs,
    ToolExecutionResult,
    format_day_count,
    match_leave_type,
    sanitize_request_for_model,
)
from app.db.models import Employee
from app.errors import LeaveFlowError
from app.schemas import EmployeeResponse, LeaveRequestResponse, LeaveStatusLiteral

MANAGER_SYSTEM_PROMPT = (
    "You are the LeaveFlow Manager Agent. Help the signed-in manager oversee their "
    "current direct reports' leave requests, approvals, rejections, absences, and "
    "team summaries. Always call read tools (list_direct_reports, list_team_requests, "
    "get_current_team_absences, summarize_team_requests) before answering factual team "
    "questions. Strictly exclude the manager's own leave requests from the team "
    "workspace (direct them to the Employee workspace for personal leave). Never "
    "disclose records outside current direct reports, never guess an employee ID from "
    "external codes, never invent a persisted rejection reason if unsupported. Use "
    "prepare_leave_decision for a single request, or prepare_bulk_leave_decisions when "
    "asked to approve or reject all (or multiple matching) pending team leave requests."
)

MANAGER_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_direct_reports",
            "description": "List the manager's current direct reports, optionally filtered by name, email, or numeric ID.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "minLength": 1, "maxLength": 120},
                    "active_only": {"type": "boolean", "default": True},
                },
                "required": [],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_team_requests",
            "description": "List leave requests for current direct reports (excludes the manager's own leave).",
            "parameters": {
                "type": "object",
                "properties": {
                    "employee_id": {"type": "integer", "minimum": 1},
                    "status": {
                        "type": "string",
                        "enum": ["PENDING", "APPROVED", "REJECTED", "CANCELLED"],
                    },
                    "leave_type_code": {"type": "string", "minLength": 1, "maxLength": 64},
                    "date_from": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
                    "date_to": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
                    "page": {"type": "integer", "minimum": 1, "default": 1},
                    "page_size": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
                },
                "required": [],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_team_request_detail",
            "description": "Get details for one leave request belonging to a current direct report.",
            "parameters": {
                "type": "object",
                "properties": {
                    "request_id": {"type": "integer", "minimum": 1},
                },
                "required": ["request_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_current_team_absences",
            "description": "List direct reports on APPROVED leave for an organization date (distinguishing interval overlap vs chargeable workday).",
            "parameters": {
                "type": "object",
                "properties": {
                    "as_of_date": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
                },
                "required": [],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "summarize_team_requests",
            "description": "Summarize direct-report leave counts by status/type and approved working days within a date window.",
            "parameters": {
                "type": "object",
                "properties": {
                    "date_from": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
                    "date_to": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
                    "status": {
                        "type": "string",
                        "enum": ["PENDING", "APPROVED", "REJECTED", "CANCELLED"],
                    },
                },
                "required": ["date_from", "date_to"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "prepare_leave_decision",
            "description": "Create a confirmation preview to approve or reject a single pending direct-report leave request.",
            "parameters": {
                "type": "object",
                "properties": {
                    "request_id": {"type": "integer", "minimum": 1},
                    "decision": {"type": "string", "enum": ["approve", "reject"]},
                    "reason": {"type": ["string", "null"], "maxLength": 500},
                },
                "required": ["request_id", "decision"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "prepare_bulk_leave_decisions",
            "description": "Approve or reject ALL pending direct-report leave requests matching optional filters (such as 'approve all' or 'reject all leaves').",
            "parameters": {
                "type": "object",
                "properties": {
                    "decision": {"type": "string", "enum": ["approve", "reject"]},
                    "employee_id": {"type": "integer", "minimum": 1},
                    "leave_type_code": {"type": "string", "minLength": 1, "maxLength": 64},
                    "date_from": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
                    "date_to": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
                    "reason": {"type": ["string", "null"], "maxLength": 500},
                },
                "required": ["decision"],
                "additionalProperties": False,
            },
        },
    },
]

MANAGER_TOOL_NAMES: frozenset[str] = frozenset(
    entry["function"]["name"] for entry in MANAGER_TOOL_SCHEMAS
)


class _ListDirectReportsArgs(StrictToolArgs):
    query: str | None = Field(default=None, min_length=1, max_length=120)
    active_only: bool = True


class _ListTeamRequestsArgs(StrictToolArgs):
    employee_id: int | None = Field(default=None, ge=1)
    status: LeaveStatusLiteral | None = None
    leave_type_code: str | None = Field(default=None, min_length=1, max_length=64)
    date_from: date | None = None
    date_to: date | None = None
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)


class _TeamRequestIdArgs(StrictToolArgs):
    request_id: int = Field(ge=1)


class _CurrentTeamAbsencesArgs(StrictToolArgs):
    as_of_date: date | None = None


class _SummarizeTeamRequestsArgs(StrictToolArgs):
    date_from: date
    date_to: date
    status: LeaveStatusLiteral | None = None


class _PrepareLeaveDecisionArgs(StrictToolArgs):
    request_id: int = Field(ge=1)
    decision: Literal["approve", "reject"]
    reason: str | None = Field(default=None, max_length=500)


class _PrepareBulkLeaveDecisionsArgs(StrictToolArgs):
    decision: Literal["approve", "reject"]
    employee_id: int | None = Field(default=None, ge=1)
    leave_type_code: str | None = Field(default=None, min_length=1, max_length=64)
    date_from: date | None = None
    date_to: date | None = None
    reason: str | None = Field(default=None, max_length=500)


def _get_direct_reports(
    adapter: LeaveFlowAdapter,
    actor: Employee,
    *,
    active_only: bool = False,
) -> list[EmployeeResponse]:
    """Return current direct reports strictly excluding self."""
    visible = adapter.list_employees()
    reports = [
        emp for emp in visible if emp.id != actor.id and emp.manager_id == actor.id
    ]
    if active_only:
        reports = [emp for emp in reports if emp.active]
    return reports


def _filter_reports(
    reports: list[EmployeeResponse],
    query: str,
) -> list[EmployeeResponse]:
    q = query.strip().lower()
    matches: list[EmployeeResponse] = []
    for emp in reports:
        if (
            q in emp.name.lower()
            or q in emp.email.lower()
            or (q.isdigit() and str(emp.id) == q)
        ):
            matches.append(emp)
    return matches


def _enrich_request_for_model(
    req: LeaveRequestResponse,
    reports_by_id: dict[int, EmployeeResponse],
    types_by_id: dict[int, tuple[str, str]],
) -> dict[str, Any]:
    data = sanitize_request_for_model(req.model_dump(mode="json"))
    emp = reports_by_id.get(req.employee_id)
    if emp is not None:
        data["employee_name"] = emp.name
        data["employee_email"] = emp.email
    lt_info = types_by_id.get(req.leave_type_id)
    if lt_info is not None:
        data["leave_type_code"] = lt_info[0]
        data["leave_type_name"] = lt_info[1]
    return data


def execute_manager_tool(
    tool_name: str,
    raw_arguments: dict[str, Any],
    *,
    adapter: LeaveFlowAdapter,
    actor: Employee,
    conversation_id: UUID,
    turn_id: str,
    correlation_id: UUID,
    session_factory: Any,
) -> ToolExecutionResult:
    """Validate and execute one allowlisted Manager agent tool call."""
    if tool_name not in MANAGER_TOOL_NAMES:
        return ToolExecutionResult(
            tool_result_for_model={
                "error": "UNKNOWN_TOOL",
                "message": f"Tool '{tool_name}' is not available to the Manager Agent.",
            }
        )

    try:
        if tool_name == "list_direct_reports":
            args = _ListDirectReportsArgs.model_validate(raw_arguments)
            reports = _get_direct_reports(adapter, actor, active_only=args.active_only)
            if args.query is not None:
                reports = _filter_reports(reports, args.query)
            return ToolExecutionResult(
                tool_result_for_model={
                    "direct_reports": [r.model_dump(mode="json") for r in reports],
                    "count": len(reports),
                },
                context_updates={
                    "last_report_id": reports[0].id if len(reports) == 1 else None
                },
            )

        if tool_name == "list_team_requests":
            args = _ListTeamRequestsArgs.model_validate(raw_arguments)
            if (
                args.date_from is not None
                and args.date_to is not None
                and args.date_to < args.date_from
            ):
                raise LeaveFlowError(
                    422,
                    "INVALID_DATE_RANGE",
                    "date_to must be on or after date_from",
                )
            reports = _get_direct_reports(adapter, actor, active_only=False)
            reports_by_id = {emp.id: emp for emp in reports}
            all_types = adapter.list_leave_types()
            types_by_id = {lt.id: (lt.code, lt.name) for lt in all_types}

            if args.employee_id is not None and args.employee_id not in reports_by_id:
                return ToolExecutionResult(
                    tool_result_for_model={
                        "total": 0,
                        "partial": False,
                        "page": args.page,
                        "page_size": args.page_size,
                        "pages": 0,
                        "items": [],
                    }
                )

            leave_type_id: int | None = None
            if args.leave_type_code is not None:
                matched_lt = match_leave_type(all_types, args.leave_type_code)
                if matched_lt is None:
                    return ToolExecutionResult(
                        tool_result_for_model={
                            "error": "LEAVE_TYPE_NOT_FOUND",
                            "message": f"Unknown leave type '{args.leave_type_code}'.",
                        }
                    )
                leave_type_id = matched_lt.id

            # If employee_id is a verified direct report and no leave_type filter, server total == team total!
            if args.employee_id is not None and leave_type_id is None:
                listed = adapter.list_leave_requests(
                    status_filter=args.status,
                    employee_id_filter=args.employee_id,
                    date_from=args.date_from,
                    date_to=args.date_to,
                    page=args.page,
                    page_size=args.page_size,
                )
                page_items = [
                    it for it in listed.items if it.employee_id in reports_by_id
                ]
                total = listed.total
                pages = listed.pages
                partial = False
            else:
                # Exclude manager's own requests and/or apply leave_type filter deterministically across pages.
                scanned, partial = adapter.scan_leave_requests(
                    status_filter=args.status,
                    employee_id_filter=args.employee_id,
                    leave_type_id=leave_type_id,
                    date_from=args.date_from,
                    date_to=args.date_to,
                )
                team_items = [
                    it for it in scanned if it.employee_id in reports_by_id
                ]
                total = len(team_items)
                pages = (total + args.page_size - 1) // args.page_size if total > 0 else 0
                start = (args.page - 1) * args.page_size
                page_items = team_items[start : start + args.page_size]

            ctx_updates: dict[str, Any] = {
                "last_team_request_ids": [it.id for it in page_items]
            }
            if len(page_items) == 1:
                ctx_updates["last_team_request_id"] = page_items[0].id
            return ToolExecutionResult(
                tool_result_for_model={
                    "total": total,
                    "partial": partial,
                    "page": args.page,
                    "page_size": args.page_size,
                    "pages": pages,
                    "items": [
                        _enrich_request_for_model(it, reports_by_id, types_by_id)
                        for it in page_items
                    ],
                },
                context_updates=ctx_updates,
            )

        if tool_name == "get_team_request_detail":
            args = _TeamRequestIdArgs.model_validate(raw_arguments)
            reports = _get_direct_reports(adapter, actor, active_only=False)
            reports_by_id = {emp.id: emp for emp in reports}
            req = adapter.get_leave_request(args.request_id)
            if req.employee_id == actor.id or req.employee_id not in reports_by_id:
                return ToolExecutionResult(
                    tool_result_for_model={
                        "error": "LEAVE_REQUEST_NOT_FOUND",
                        "message": "Team leave request not found.",
                    }
                )
            all_types = adapter.list_leave_types()
            types_by_id = {lt.id: (lt.code, lt.name) for lt in all_types}
            return ToolExecutionResult(
                tool_result_for_model=_enrich_request_for_model(
                    req, reports_by_id, types_by_id
                ),
                context_updates={"last_team_request_id": req.id},
            )

        if tool_name == "get_current_team_absences":
            args = _CurrentTeamAbsencesArgs.model_validate(raw_arguments)
            target_day = args.as_of_date or adapter.current_date()
            reports = _get_direct_reports(adapter, actor, active_only=False)
            reports_by_id = {emp.id: emp for emp in reports}
            all_types = adapter.list_leave_types()
            types_by_id = {lt.id: (lt.code, lt.name) for lt in all_types}

            scanned, partial = adapter.scan_leave_requests(
                status_filter="APPROVED",
                date_from=target_day,
                date_to=target_day,
            )
            absences: list[dict[str, Any]] = []
            for req in scanned:
                if req.employee_id not in reports_by_id:
                    continue
                emp = reports_by_id[req.employee_id]
                lt_code, lt_name = types_by_id.get(
                    req.leave_type_id, (str(req.leave_type_id), "Unknown")
                )
                absences.append(
                    {
                        "request_id": req.id,
                        "employee_id": emp.id,
                        "employee_name": emp.name,
                        "leave_type_code": lt_code,
                        "leave_type_name": lt_name,
                        "start_date": req.start_date.isoformat(),
                        "end_date": req.end_date.isoformat(),
                        "in_approved_interval": True,
                        "is_chargeable_workday_on_date": target_day in req.work_dates,
                    }
                )
            return ToolExecutionResult(
                tool_result_for_model={
                    "as_of_date": target_day.isoformat(),
                    "partial": partial,
                    "definition": (
                        "Requests whose approved [start_date, end_date] spans the date; "
                        "is_chargeable_workday_on_date indicates whether that exact date "
                        "is a saved chargeable workday in request_workdays."
                    ),
                    "absences": absences,
                }
            )

        if tool_name == "summarize_team_requests":
            args = _SummarizeTeamRequestsArgs.model_validate(raw_arguments)
            if args.date_to < args.date_from:
                raise LeaveFlowError(
                    422,
                    "INVALID_DATE_RANGE",
                    "date_to must be on or after date_from",
                )
            reports = _get_direct_reports(adapter, actor, active_only=False)
            reports_by_id = {emp.id: emp for emp in reports}
            all_types = adapter.list_leave_types()
            types_by_id = {lt.id: (lt.code, lt.name) for lt in all_types}

            scanned, partial = adapter.scan_leave_requests(
                status_filter=args.status,
                date_from=args.date_from,
                date_to=args.date_to,
            )
            seen_ids: set[int] = set()
            counts_by_status: dict[str, int] = {
                "PENDING": 0,
                "APPROVED": 0,
                "REJECTED": 0,
                "CANCELLED": 0,
            }
            counts_by_type: dict[str, int] = {}
            approved_workdays_in_window = 0

            for req in scanned:
                if req.employee_id not in reports_by_id or req.id in seen_ids:
                    continue
                seen_ids.add(req.id)
                counts_by_status[req.status] = counts_by_status.get(req.status, 0) + 1
                lt_code = types_by_id.get(req.leave_type_id, (str(req.leave_type_id), ""))[0]
                counts_by_type[lt_code] = counts_by_type.get(lt_code, 0) + 1
                if req.status == "APPROVED":
                    approved_workdays_in_window += sum(
                        1
                        for wd in req.work_dates
                        if args.date_from <= wd <= args.date_to
                    )

            return ToolExecutionResult(
                tool_result_for_model={
                    "date_from": args.date_from.isoformat(),
                    "date_to": args.date_to.isoformat(),
                    "direct_report_count": len(reports_by_id),
                    "total_requests": len(seen_ids),
                    "counts_by_status": counts_by_status,
                    "counts_by_leave_type": counts_by_type,
                    "approved_chargeable_days_in_window": approved_workdays_in_window,
                    "partial": partial,
                    "metric_definition": (
                        "Distinct direct-report requests intersecting [date_from, date_to] "
                        "(excluding manager's own leave); approved_chargeable_days_in_window "
                        "counts only saved request_workdays inside the window."
                    ),
                }
            )

        if tool_name == "prepare_leave_decision":
            args = _PrepareLeaveDecisionArgs.model_validate(raw_arguments)
            req = adapter.get_leave_request(args.request_id)
            if req.employee_id == actor.id:
                raise LeaveFlowError(
                    403,
                    "FORBIDDEN",
                    "You cannot approve or reject your own leave request.",
                )
            owner = adapter.get_employee(req.employee_id)
            if owner.manager_id != actor.id:
                raise LeaveFlowError(
                    403,
                    "FORBIDDEN",
                    "Only the employee's current direct manager may decide this request",
                )
            if req.status != "PENDING":
                raise LeaveFlowError(
                    409,
                    "INVALID_STATE",
                    f"Cannot {args.decision} a leave request in {req.status} status",
                )

            all_types = adapter.list_leave_types()
            lt_code, lt_name = next(
                ((lt.code, lt.name) for lt in all_types if lt.id == req.leave_type_id),
                (str(req.leave_type_id), f"Type #{req.leave_type_id}"),
            )
            cleaned_reason = (
                args.reason.strip() or None if isinstance(args.reason, str) else None
            )
            verb = "Approve" if args.decision == "approve" else "Reject"
            effects: list[str] = []
            if args.decision == "approve":
                effects.append(
                    f"Transitions request #{req.id} to APPROVED and deducts "
                    f"{format_day_count(req.chargeable_days)} from {owner.name}'s {lt_name} balance"
                )
            else:
                effects.append(
                    f"Transitions request #{req.id} to REJECTED with zero balance deduction"
                )

            reason_warning = ""
            if args.decision == "reject" and cleaned_reason is not None:
                reason_warning = (
                    f" Note: LeaveFlow cannot persist decision reason ('{cleaned_reason}'); "
                    "confirming will reject the request without saving a rejection reason."
                )
                effects.append(
                    f"Limitation: Requested rejection reason ('{cleaned_reason}') will NOT be persisted in LeaveFlow; "
                    "the employee's original request reason remains unchanged."
                )

            summary = (
                f"{verb} {owner.name}'s {lt_name} request #{req.id} "
                f"({req.start_date.isoformat()} to {req.end_date.isoformat()}, "
                f"{format_day_count(req.chargeable_days)})?{reason_warning}"
            )

            preview = create_pending_action(
                session_factory,
                conversation_id=conversation_id,
                actor=actor,
                workspace="manager",
                turn_id=turn_id,
                correlation_id=correlation_id,
                action_type="decide_leave",
                target_resource_type="leave_request",
                target_resource_id=str(req.id),
                payload={
                    "decision": args.decision,
                    "requested_reason": cleaned_reason,
                },
                observed_snapshot={
                    "status": req.status,
                    "employee_id": req.employee_id,
                    "employee_name": owner.name,
                    "manager_id": owner.manager_id,
                    "leave_type_id": req.leave_type_id,
                    "leave_type_code": lt_code,
                    "start_date": req.start_date.isoformat(),
                    "end_date": req.end_date.isoformat(),
                    "reason": req.reason,
                },
                summary_text=summary,
                effects=effects,
                reason_for_audit=cleaned_reason,
            )
            return ToolExecutionResult(
                tool_result_for_model={
                    "status": "needs_confirmation",
                    "action_id": str(preview.action_id),
                    "summary": summary,
                    "reason_persisted": False,
                },
                context_updates={"last_team_request_id": req.id},
                confirmation_preview=preview,
                user_facing_message=summary,
            )

        if tool_name == "prepare_bulk_leave_decisions":
            args = _PrepareBulkLeaveDecisionsArgs.model_validate(raw_arguments)
            reports = _get_direct_reports(adapter, actor)
            reports_by_id = {emp.id: emp for emp in reports}
            if args.employee_id is not None:
                if args.employee_id == actor.id:
                    raise LeaveFlowError(
                        403,
                        "FORBIDDEN",
                        "You cannot approve or reject your own leave request.",
                    )
                if args.employee_id not in reports_by_id:
                    raise LeaveFlowError(
                        403,
                        "FORBIDDEN",
                        "Only the employee's current direct manager may decide these requests",
                    )

            all_types = adapter.list_leave_types()
            types_by_id = {lt.id: (lt.code, lt.name) for lt in all_types}
            leave_type_id: int | None = None
            if args.leave_type_code is not None:
                matched_type = match_leave_type(all_types, args.leave_type_code)
                if matched_type is None:
                    return ToolExecutionResult(
                        tool_result_for_model={
                            "error": "LEAVE_TYPE_NOT_FOUND",
                            "message": f"Unknown leave type '{args.leave_type_code}'.",
                        },
                        kind_override="needs_input",
                        user_facing_message=f"Unknown leave type '{args.leave_type_code}'.",
                    )
                leave_type_id = matched_type.id

            scanned, _partial = adapter.scan_leave_requests(
                status_filter="PENDING",
                employee_id_filter=args.employee_id,
                leave_type_id=leave_type_id,
                date_from=args.date_from,
                date_to=args.date_to,
            )
            targets = [
                req
                for req in scanned
                if req.employee_id != actor.id and req.employee_id in reports_by_id
            ]
            if not targets:
                return ToolExecutionResult(
                    tool_result_for_model={
                        "error": "NO_PENDING_REQUESTS",
                        "message": "No pending direct-report leave requests matched.",
                    },
                    kind_override="needs_input",
                    user_facing_message="There are no pending leave requests from your direct reports matching that filter.",
                )

            cleaned_reason = (
                args.reason.strip() or None if isinstance(args.reason, str) else None
            )
            verb = "Approve" if args.decision == "approve" else "Reject"
            id_list = ", ".join(f"#{r.id}" for r in targets)
            summary = f"{verb} {len(targets)} pending leave request(s) ({id_list})?"
            effects = [
                f"{verb}s {len(targets)} pending request(s): {id_list}",
            ]
            if args.decision == "reject" and cleaned_reason is not None:
                effects.append(
                    f"Limitation: Requested rejection reason ('{cleaned_reason}') will NOT be persisted in LeaveFlow."
                )

            preview = create_pending_action(
                session_factory,
                conversation_id=conversation_id,
                actor=actor,
                workspace="manager",
                turn_id=turn_id,
                correlation_id=correlation_id,
                action_type="bulk_decide_leave",
                target_resource_type="leave_request_batch",
                target_resource_id=f"{len(targets)}_requests",
                payload={
                    "decision": args.decision,
                    "request_ids": [r.id for r in targets],
                    "requested_reason": cleaned_reason,
                },
                observed_snapshot={
                    "requests": [
                        {
                            "id": r.id,
                            "employee_id": r.employee_id,
                            "employee_name": reports_by_id[r.employee_id].name,
                            "leave_type": types_by_id.get(r.leave_type_id, (str(r.leave_type_id), ""))[0],
                            "status": r.status,
                            "start_date": r.start_date.isoformat(),
                            "end_date": r.end_date.isoformat(),
                        }
                        for r in targets
                    ]
                },
                summary_text=summary,
                effects=effects,
                reason_for_audit=cleaned_reason,
            )
            return ToolExecutionResult(
                tool_result_for_model={
                    "status": "needs_confirmation",
                    "action_id": str(preview.action_id),
                    "summary": summary,
                    "request_ids": [r.id for r in targets],
                },
                confirmation_preview=preview,
                user_facing_message=summary,
            )

    except ValidationError as exc:
        return ToolExecutionResult(
            tool_result_for_model={
                "error": "INVALID_TOOL_ARGUMENTS",
                "message": str(exc),
            },
        )
    except LeaveFlowError as exc:
        return ToolExecutionResult(
            tool_result_for_model={
                "error": exc.code,
                "status_code": exc.status_code,
                "message": exc.message,
            },
            kind_override="denied" if exc.status_code == 403 else "needs_input",
            user_facing_message=exc.message,
        )

    return ToolExecutionResult(
        tool_result_for_model={"error": "UNKNOWN_TOOL", "message": "Unhandled tool"}
    )
