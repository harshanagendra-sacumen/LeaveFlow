"""HR administrator agent registry, organization reporting, and admin write proposals."""

from datetime import date
from typing import Any, Literal
from uuid import UUID

from pydantic import Field, ValidationError

from app.agents.actions import create_pending_action
from app.agents.adapters.leaveflow import LeaveFlowAdapter
from app.agents.tools_common import (
    StrictToolArgs,
    ToolExecutionResult,
    format_day_count,
    match_leave_type,
    sanitize_request_for_model,
)
from app.auth import require_hr
from app.db.models import Employee
from app.errors import LeaveFlowError
from app.schemas import LeaveStatusLiteral, RoleLiteral

HR_SYSTEM_PROMPT = (
    "You are the LeaveFlow HR Agent. Help the authenticated HR administrator query "
    "the organization directory, balances, leave requests, and reports, and prepare "
    "confirmed employee, leave-type, or holiday updates. Always call read tools "
    "before answering factual organization questions, never fabricate unsupported "
    "fields such as department or external_code, disclose partial scan coverage whenever "
    "present, and enforce LeaveFlow's rule that approvals and rejections belong solely to "
    "the requester's current direct manager."
)

HR_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search_employees",
            "description": "Search the organization directory by name, email, numeric ID, role, manager_id, or active flag.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "minLength": 1, "maxLength": 120},
                    "role": {"type": "string", "enum": ["employee", "manager", "hr"]},
                    "manager_id": {"type": "integer", "minimum": 1},
                    "active": {"type": "boolean"},
                },
                "required": [],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_employee_detail",
            "description": "Get an employee record by numeric employee ID.",
            "parameters": {
                "type": "object",
                "properties": {
                    "employee_id": {"type": "integer", "minimum": 1},
                },
                "required": ["employee_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_employee_balances",
            "description": "Get yearly leave allowances and remaining balances for any employee.",
            "parameters": {
                "type": "object",
                "properties": {
                    "employee_id": {"type": "integer", "minimum": 1},
                    "year": {"type": "integer", "minimum": 1970, "maximum": 2100},
                },
                "required": ["employee_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_leave_types",
            "description": "List all active and retired organization leave types.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_holidays",
            "description": "List configured organization holidays.",
            "parameters": {
                "type": "object",
                "properties": {
                    "year": {"type": "integer", "minimum": 1970, "maximum": 2100},
                },
                "required": [],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_org_requests",
            "description": "List organization leave requests filtered by employee, manager, status, leave type, or intersecting dates.",
            "parameters": {
                "type": "object",
                "properties": {
                    "employee_id": {"type": "integer", "minimum": 1},
                    "manager_id": {"type": "integer", "minimum": 1},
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
            "name": "generate_org_leave_report",
            "description": "Generate an organization summary of requests by status and leave type plus chargeable working days inside the date window.",
            "parameters": {
                "type": "object",
                "properties": {
                    "date_from": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
                    "date_to": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
                    "status": {
                        "type": "string",
                        "enum": ["PENDING", "APPROVED", "REJECTED", "CANCELLED"],
                    },
                    "manager_id": {"type": "integer", "minimum": 1},
                },
                "required": ["date_from", "date_to"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "prepare_hr_employee_write",
            "description": "Create a confirmation preview to create, update, or deactivate an employee record.",
            "parameters": {
                "type": "object",
                "properties": {
                    "operation": {"type": "string", "enum": ["create", "update", "deactivate"]},
                    "employee_id": {"type": "integer", "minimum": 1},
                    "name": {"type": "string", "minLength": 1, "maxLength": 120},
                    "email": {"type": "string", "minLength": 3, "maxLength": 254},
                    "role": {"type": "string", "enum": ["employee", "manager", "hr"]},
                    "manager_id": {"type": ["integer", "null"], "minimum": 1},
                    "active": {"type": "boolean"},
                },
                "required": ["operation"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "prepare_hr_leave_type_write",
            "description": "Create a confirmation preview to add, update, or retire a leave type.",
            "parameters": {
                "type": "object",
                "properties": {
                    "operation": {"type": "string", "enum": ["create", "update", "retire"]},
                    "leave_type_id": {"type": "integer", "minimum": 1},
                    "code": {"type": "string", "minLength": 1, "maxLength": 64},
                    "name": {"type": "string", "minLength": 1, "maxLength": 120},
                    "yearly_allowance": {"type": "integer", "minimum": 0, "maximum": 366},
                    "active": {"type": "boolean"},
                },
                "required": ["operation"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "prepare_hr_holiday_write",
            "description": "Create a confirmation preview to add, rename, or remove an organization holiday.",
            "parameters": {
                "type": "object",
                "properties": {
                    "operation": {"type": "string", "enum": ["create", "update", "delete"]},
                    "day": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
                    "label": {"type": "string", "minLength": 1, "maxLength": 120},
                },
                "required": ["operation", "day"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "prepare_hr_direct_decision",
            "description": "Create a confirmation preview to approve or reject a request ONLY when the HR user is the requester's direct manager.",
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
]

HR_TOOL_NAMES: frozenset[str] = frozenset(
    entry["function"]["name"] for entry in HR_TOOL_SCHEMAS
)


class _SearchEmployeesArgs(StrictToolArgs):
    query: str | None = Field(default=None, min_length=1, max_length=120)
    role: RoleLiteral | None = None
    manager_id: int | None = Field(default=None, ge=1)
    active: bool | None = None


class _EmployeeIdArgs(StrictToolArgs):
    employee_id: int = Field(ge=1)


class _EmployeeBalancesArgs(StrictToolArgs):
    employee_id: int = Field(ge=1)
    year: int | None = Field(default=None, ge=1970, le=2100)


class _NoArgs(StrictToolArgs):
    pass


class _GetHolidaysArgs(StrictToolArgs):
    year: int | None = Field(default=None, ge=1970, le=2100)


class _ListOrgRequestsArgs(StrictToolArgs):
    employee_id: int | None = Field(default=None, ge=1)
    manager_id: int | None = Field(default=None, ge=1)
    status: LeaveStatusLiteral | None = None
    leave_type_code: str | None = Field(default=None, min_length=1, max_length=64)
    date_from: date | None = None
    date_to: date | None = None
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)


class _GenerateOrgReportArgs(StrictToolArgs):
    date_from: date
    date_to: date
    status: LeaveStatusLiteral | None = None
    manager_id: int | None = Field(default=None, ge=1)


class _PrepareHrEmployeeWriteArgs(StrictToolArgs):
    operation: Literal["create", "update", "deactivate"]
    employee_id: int | None = Field(default=None, ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    email: str | None = Field(default=None, min_length=3, max_length=254)
    role: RoleLiteral | None = None
    manager_id: int | None = Field(default=None, ge=1)
    active: bool | None = None


class _PrepareHrLeaveTypeWriteArgs(StrictToolArgs):
    operation: Literal["create", "update", "retire"]
    leave_type_id: int | None = Field(default=None, ge=1)
    code: str | None = Field(default=None, min_length=1, max_length=64)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    yearly_allowance: int | None = Field(default=None, ge=0, le=366)
    active: bool | None = None


class _PrepareHrHolidayWriteArgs(StrictToolArgs):
    operation: Literal["create", "update", "delete"]
    day: date
    label: str | None = Field(default=None, min_length=1, max_length=120)


class _PrepareHrDecisionArgs(StrictToolArgs):
    request_id: int = Field(ge=1)
    decision: Literal["approve", "reject"]
    reason: str | None = Field(default=None, max_length=500)


def execute_hr_tool(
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
    """Validate and execute one allowlisted HR agent tool call."""
    if tool_name not in HR_TOOL_NAMES:
        return ToolExecutionResult(
            tool_result_for_model={
                "error": "UNKNOWN_TOOL",
                "message": f"Tool '{tool_name}' is not available to the HR Agent.",
            }
        )

    try:
        require_hr(actor)

        if tool_name == "search_employees":
            args = _SearchEmployeesArgs.model_validate(raw_arguments)
            employees = adapter.list_employees()
            by_id = {e.id: e for e in employees}
            filtered = []
            for emp in employees:
                if args.role is not None and emp.role != args.role:
                    continue
                if args.manager_id is not None and emp.manager_id != args.manager_id:
                    continue
                if args.active is not None and emp.active != args.active:
                    continue
                if args.query is not None:
                    q = args.query.strip().lower()
                    if not (
                        q in emp.name.lower()
                        or q in emp.email.lower()
                        or (q.isdigit() and str(emp.id) == q)
                    ):
                        continue
                row = emp.model_dump(mode="json")
                mgr = by_id.get(emp.manager_id) if emp.manager_id else None
                row["manager_name"] = mgr.name if mgr is not None else None
                filtered.append(row)
            return ToolExecutionResult(
                tool_result_for_model={
                    "employees": filtered,
                    "count": len(filtered),
                    "unsupported_fields": ["department", "external_code"],
                }
            )

        if tool_name == "get_employee_detail":
            args = _EmployeeIdArgs.model_validate(raw_arguments)
            emp = adapter.get_employee(args.employee_id)
            return ToolExecutionResult(tool_result_for_model=emp.model_dump(mode="json"))

        if tool_name == "get_employee_balances":
            args = _EmployeeBalancesArgs.model_validate(raw_arguments)
            bal = adapter.get_employee_balances(args.employee_id, args.year)
            return ToolExecutionResult(tool_result_for_model=bal.model_dump(mode="json"))

        if tool_name == "get_leave_types":
            _NoArgs.model_validate(raw_arguments)
            types = adapter.list_leave_types()
            return ToolExecutionResult(
                tool_result_for_model={
                    "leave_types": [lt.model_dump(mode="json") for lt in types]
                }
            )

        if tool_name == "get_holidays":
            args = _GetHolidaysArgs.model_validate(raw_arguments)
            holidays = adapter.list_holidays()
            if args.year is not None:
                holidays = [h for h in holidays if h.day.year == args.year]
            return ToolExecutionResult(
                tool_result_for_model={
                    "holidays": [h.model_dump(mode="json") for h in holidays]
                }
            )

        if tool_name == "list_org_requests":
            args = _ListOrgRequestsArgs.model_validate(raw_arguments)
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
            employees = adapter.list_employees()
            emps_by_id = {e.id: e for e in employees}
            all_types = adapter.list_leave_types()
            types_by_id = {lt.id: (lt.code, lt.name) for lt in all_types}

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

            if args.manager_id is None and leave_type_id is None:
                listed = adapter.list_leave_requests(
                    status_filter=args.status,
                    employee_id_filter=args.employee_id,
                    date_from=args.date_from,
                    date_to=args.date_to,
                    page=args.page,
                    page_size=args.page_size,
                )
                page_items = listed.items
                total = listed.total
                pages = listed.pages
                partial = False
            else:
                report_ids = (
                    {e.id for e in employees if e.manager_id == args.manager_id}
                    if args.manager_id is not None
                    else None
                )
                scanned, partial = adapter.scan_leave_requests(
                    status_filter=args.status,
                    employee_id_filter=args.employee_id,
                    leave_type_id=leave_type_id,
                    date_from=args.date_from,
                    date_to=args.date_to,
                )
                filtered_items = [
                    it
                    for it in scanned
                    if report_ids is None or it.employee_id in report_ids
                ]
                total = len(filtered_items)
                pages = (total + args.page_size - 1) // args.page_size if total > 0 else 0
                start = (args.page - 1) * args.page_size
                page_items = filtered_items[start : start + args.page_size]

            serialized: list[dict[str, Any]] = []
            for req in page_items:
                d = sanitize_request_for_model(req.model_dump(mode="json"))
                emp = emps_by_id.get(req.employee_id)
                lt = types_by_id.get(req.leave_type_id)
                d["employee_name"] = emp.name if emp else f"#{req.employee_id}"
                d["leave_type_code"] = lt[0] if lt else str(req.leave_type_id)
                d["leave_type_name"] = lt[1] if lt else str(req.leave_type_id)
                serialized.append(d)

            return ToolExecutionResult(
                tool_result_for_model={
                    "total": total,
                    "partial": partial,
                    "page": args.page,
                    "page_size": args.page_size,
                    "pages": pages,
                    "items": serialized,
                }
            )

        if tool_name == "generate_org_leave_report":
            args = _GenerateOrgReportArgs.model_validate(raw_arguments)
            if args.date_to < args.date_from:
                raise LeaveFlowError(
                    422,
                    "INVALID_DATE_RANGE",
                    "date_to must be on or after date_from",
                )
            employees = adapter.list_employees()
            report_ids = (
                {e.id for e in employees if e.manager_id == args.manager_id}
                if args.manager_id is not None
                else None
            )
            all_types = adapter.list_leave_types()
            types_by_id = {lt.id: lt.code for lt in all_types}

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
                if req.id in seen_ids:
                    continue
                if report_ids is not None and req.employee_id not in report_ids:
                    continue
                seen_ids.add(req.id)
                counts_by_status[req.status] = counts_by_status.get(req.status, 0) + 1
                lt_code = types_by_id.get(req.leave_type_id, str(req.leave_type_id))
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
                    "total_requests": len(seen_ids),
                    "counts_by_status": counts_by_status,
                    "counts_by_leave_type": counts_by_type,
                    "approved_chargeable_days_in_window": approved_workdays_in_window,
                    "partial": partial,
                    "unsupported_dimensions": ["department"],
                    "metric_definition": (
                        "Distinct requests intersecting [date_from, date_to] across all statuses; "
                        "approved_chargeable_days_in_window sums saved request_workdays strictly "
                        "inside [date_from, date_to]."
                    ),
                }
            )

        if tool_name == "prepare_hr_employee_write":
            args = _PrepareHrEmployeeWriteArgs.model_validate(raw_arguments)
            fields_set = args.model_fields_set
            payload: dict[str, Any] = {"operation": args.operation}
            snapshot: dict[str, Any] = {}
            target_id = "new"

            if args.operation == "create":
                if not args.name or not args.email or not args.role:
                    raise LeaveFlowError(
                        422,
                        "VALIDATION_ERROR",
                        "Creating an employee requires name, email, and role",
                    )
                payload["body"] = {
                    "name": args.name,
                    "email": args.email,
                    "role": args.role,
                    "manager_id": args.manager_id,
                    "active": args.active if args.active is not None else True,
                }
                summary = f"Create employee {args.name} ({args.email}, role={args.role})?"
                effects = ["Creates a new employee record in LeaveFlow"]
            else:
                if args.employee_id is None:
                    raise LeaveFlowError(
                        422,
                        "VALIDATION_ERROR",
                        "employee_id is required for update or deactivate",
                    )
                existing = adapter.get_employee(args.employee_id)
                target_id = str(existing.id)
                snapshot = existing.model_dump(mode="json")
                if args.operation == "deactivate":
                    summary = f"Deactivate employee {existing.name} (#{existing.id}, {existing.email})?"
                    effects = [
                        f"Sets active=false for {existing.name} (#{existing.id})",
                        "Immediately invalidates issued bearer tokens while preserving history",
                    ]
                else:
                    body: dict[str, Any] = {}
                    for k in ("name", "email", "role", "manager_id", "active"):
                        if k in fields_set:
                            body[k] = getattr(args, k)
                    if not body:
                        raise LeaveFlowError(
                            422,
                            "VALIDATION_ERROR",
                            "Provide at least one field to update",
                        )
                    payload["body"] = body
                    summary = f"Update employee {existing.name} (#{existing.id}): {', '.join(body.keys())}?"
                    effects = [f"Updates fields {', '.join(body.keys())} on employee #{existing.id}"]

            preview = create_pending_action(
                session_factory,
                conversation_id=conversation_id,
                actor=actor,
                workspace="hr",
                turn_id=turn_id,
                correlation_id=correlation_id,
                action_type="hr_employee_write",
                target_resource_type="employee",
                target_resource_id=target_id,
                payload=payload,
                observed_snapshot=snapshot,
                summary_text=summary,
                effects=effects,
            )
            return ToolExecutionResult(
                tool_result_for_model={
                    "status": "needs_confirmation",
                    "action_id": str(preview.action_id),
                    "summary": summary,
                },
                confirmation_preview=preview,
                user_facing_message=summary,
            )

        if tool_name == "prepare_hr_leave_type_write":
            args = _PrepareHrLeaveTypeWriteArgs.model_validate(raw_arguments)
            fields_set = args.model_fields_set
            payload = {"operation": args.operation}
            snapshot = {}
            target_id = "new"

            if args.operation == "create":
                if not args.code or not args.name or args.yearly_allowance is None:
                    raise LeaveFlowError(
                        422,
                        "VALIDATION_ERROR",
                        "Creating a leave type requires code, name, and yearly_allowance",
                    )
                payload["body"] = {
                    "code": args.code,
                    "name": args.name,
                    "yearly_allowance": args.yearly_allowance,
                    "active": args.active if args.active is not None else True,
                }
                summary = f"Create leave type {args.name} ({args.code}, allowance={args.yearly_allowance} days/year)?"
                effects = ["Adds a new active leave category"]
            else:
                if args.leave_type_id is None:
                    raise LeaveFlowError(
                        422,
                        "VALIDATION_ERROR",
                        "leave_type_id is required for update or retire",
                    )
                all_types = adapter.list_leave_types()
                existing_lt = next(
                    (lt for lt in all_types if lt.id == args.leave_type_id),
                    None,
                )
                if existing_lt is None:
                    raise LeaveFlowError(404, "LEAVE_TYPE_NOT_FOUND", "Leave type not found")
                target_id = str(existing_lt.id)
                snapshot = existing_lt.model_dump(mode="json")
                if args.operation == "retire":
                    summary = f"Retire leave type {existing_lt.name} (#{existing_lt.id})?"
                    effects = [
                        f"Sets active=false on leave type #{existing_lt.id}",
                        "Blocks new requests of this type while preserving historical records",
                    ]
                else:
                    body = {}
                    for k in ("code", "name", "yearly_allowance", "active"):
                        if k in fields_set:
                            body[k] = getattr(args, k)
                    if not body:
                        raise LeaveFlowError(
                            422,
                            "VALIDATION_ERROR",
                            "Provide at least one leave type field to update",
                        )
                    payload["body"] = body
                    summary = f"Update leave type {existing_lt.name} (#{existing_lt.id})?"
                    effects = [
                        "Allowance updates apply to employee-years without an existing balance row; existing initialized balances stay unchanged."
                    ]

            preview = create_pending_action(
                session_factory,
                conversation_id=conversation_id,
                actor=actor,
                workspace="hr",
                turn_id=turn_id,
                correlation_id=correlation_id,
                action_type="hr_leave_type_write",
                target_resource_type="leave_type",
                target_resource_id=target_id,
                payload=payload,
                observed_snapshot=snapshot,
                summary_text=summary,
                effects=effects,
            )
            return ToolExecutionResult(
                tool_result_for_model={
                    "status": "needs_confirmation",
                    "action_id": str(preview.action_id),
                    "summary": summary,
                },
                confirmation_preview=preview,
                user_facing_message=summary,
            )

        if tool_name == "prepare_hr_holiday_write":
            args = _PrepareHrHolidayWriteArgs.model_validate(raw_arguments)
            holidays = adapter.list_holidays()
            existing_h = next((h for h in holidays if h.day == args.day), None)
            payload = {"operation": args.operation, "day": args.day.isoformat()}
            snapshot = existing_h.model_dump(mode="json") if existing_h else {}

            if args.operation == "create":
                if not args.label:
                    raise LeaveFlowError(422, "VALIDATION_ERROR", "Holiday label is required")
                if existing_h is not None:
                    raise LeaveFlowError(
                        409,
                        "DUPLICATE_HOLIDAY",
                        "A holiday is already configured for that date",
                    )
                payload["body"] = {"day": args.day.isoformat(), "label": args.label}
                summary = f"Add holiday {args.day.isoformat()} ({args.label})?"
                effects = ["Excludes this date from chargeable working days for future requests"]
            elif args.operation == "update":
                if existing_h is None:
                    raise LeaveFlowError(404, "HOLIDAY_NOT_FOUND", "Holiday not found")
                if not args.label:
                    raise LeaveFlowError(422, "VALIDATION_ERROR", "Holiday label is required")
                payload["body"] = {"label": args.label}
                summary = f"Rename holiday {args.day.isoformat()} from '{existing_h.label}' to '{args.label}'?"
                effects = ["Updates holiday label; saved request workdays remain unchanged"]
            else:
                if existing_h is None:
                    raise LeaveFlowError(404, "HOLIDAY_NOT_FOUND", "Holiday not found")
                summary = f"Remove holiday {args.day.isoformat()} ({existing_h.label})?"
                effects = ["Removes holiday date for future working-day calculations"]

            preview = create_pending_action(
                session_factory,
                conversation_id=conversation_id,
                actor=actor,
                workspace="hr",
                turn_id=turn_id,
                correlation_id=correlation_id,
                action_type="hr_holiday_write",
                target_resource_type="holiday",
                target_resource_id=args.day.isoformat(),
                payload=payload,
                observed_snapshot=snapshot,
                summary_text=summary,
                effects=effects,
            )
            return ToolExecutionResult(
                tool_result_for_model={
                    "status": "needs_confirmation",
                    "action_id": str(preview.action_id),
                    "summary": summary,
                },
                confirmation_preview=preview,
                user_facing_message=summary,
            )

        if tool_name == "prepare_hr_direct_decision":
            args = _PrepareHrDecisionArgs.model_validate(raw_arguments)
            req = adapter.get_leave_request(args.request_id)
            owner = adapter.get_employee(req.employee_id)
            if owner.manager_id != actor.id:
                raise LeaveFlowError(
                    403,
                    "FORBIDDEN",
                    "HR users are not permitted to approve or reject requests unless they are the requester's current direct manager.",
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
            summary = (
                f"{verb} direct report {owner.name}'s {lt_name} request #{req.id} "
                f"({req.start_date.isoformat()} to {req.end_date.isoformat()}, "
                f"{format_day_count(req.chargeable_days)})?"
            )
            preview = create_pending_action(
                session_factory,
                conversation_id=conversation_id,
                actor=actor,
                workspace="hr",
                turn_id=turn_id,
                correlation_id=correlation_id,
                action_type="decide_leave",
                target_resource_type="leave_request",
                target_resource_id=str(req.id),
                payload={"decision": args.decision, "requested_reason": cleaned_reason},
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
                effects=[
                    f"Transitions direct-report request #{req.id} to {'APPROVED' if args.decision == 'approve' else 'REJECTED'}"
                ],
                reason_for_audit=cleaned_reason,
            )
            return ToolExecutionResult(
                tool_result_for_model={
                    "status": "needs_confirmation",
                    "action_id": str(preview.action_id),
                    "summary": summary,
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
