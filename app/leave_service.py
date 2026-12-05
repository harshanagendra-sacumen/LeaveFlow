"""Application services for leave request submission and editing."""

from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime
from typing import Literal, TypeVar

from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.auth import authenticate_actor
from app.calendar_rules import (
    compute_workdays,
    current_org_date,
    group_workdays_by_year,
)
from app.db.models import LeaveRequest, LeaveType
from app.errors import LeaveFlowError
from app.repositories.balances import ensure_balance, get_balance, try_debit
from app.repositories.employees import get_employee_by_id, lock_employees_shared
from app.repositories.requests import (
    create_leave_request,
    find_overlapping_active_request,
    get_for_decision,
    get_leave_request_by_id,
    get_leave_type_by_id,
    list_holiday_dates,
    list_scoped_leave_requests,
    list_workdays_for_request,
    list_workdays_for_requests,
    replace_request_workdays,
    transition_pending_request,
)
from app.schemas import (
    LeaveRequestCreateRequest,
    LeaveRequestListResponse,
    LeaveRequestResponse,
    LeaveRequestUpdateRequest,
    LeaveStatusLiteral,
)

T = TypeVar("T")
OVERLAP_CONSTRAINT_NAME = "ex_leave_requests_active_dates"


def _sqlstate(exc: BaseException) -> str | None:
    orig = getattr(exc, "orig", None)
    return getattr(orig, "sqlstate", None)


def _constraint_name(exc: IntegrityError) -> str | None:
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None)
    return getattr(diag, "constraint_name", None)


def _run_write_transaction(
    session: Session,
    operation: Callable[[], T],
    *,
    max_deadlock_attempts: int = 3,
) -> T:
    """Execute a transactional write, mapping rolled-back overlaps and retrying deadlocks."""
    for attempt in range(max_deadlock_attempts):
        try:
            with session.begin():
                return operation()
        except IntegrityError as exc:
            # `with session.begin():` has already rolled back before reaching here.
            if (
                _sqlstate(exc) == "23P01"
                and _constraint_name(exc) == OVERLAP_CONSTRAINT_NAME
            ):
                raise LeaveFlowError(
                    409,
                    "OVERLAPPING_LEAVE",
                    "Requested dates overlap an existing pending or approved leave request",
                ) from exc
            raise
        except DBAPIError as exc:
            # `with session.begin():` has already rolled back before reaching here.
            sqlstate = _sqlstate(exc)
            if sqlstate == "40P01":
                session.expire_all()
                if attempt + 1 < max_deadlock_attempts:
                    continue
                raise LeaveFlowError(
                    503,
                    "TRANSIENT_CONFLICT",
                    "Temporary concurrency conflict; please retry",
                ) from exc
            if sqlstate == "55P03":
                raise LeaveFlowError(
                    503,
                    "LOCK_TIMEOUT",
                    "Request is temporarily locked; please retry",
                ) from exc
            raise
    raise RuntimeError("Unreachable deadlock retry loop termination")


def _require_active_leave_type(
    session: Session,
    leave_type_id: int,
) -> LeaveType:
    leave_type = get_leave_type_by_id(session, leave_type_id)
    if leave_type is None:
        raise LeaveFlowError(404, "LEAVE_TYPE_NOT_FOUND", "Leave type not found")
    if not leave_type.active:
        raise LeaveFlowError(
            422,
            "RETIRED_LEAVE_TYPE",
            "Retired leave types cannot be used for new or reassigned requests",
        )
    return leave_type


def _ensure_sufficient_balances(
    session: Session,
    *,
    employee_id: int,
    leave_type: LeaveType,
    workdays: Sequence[date],
) -> None:
    charges_by_year = group_workdays_by_year(workdays)
    for year, needed_days in charges_by_year.items():
        ensure_balance(
            session,
            employee_id=employee_id,
            leave_type_id=leave_type.id,
            year=year,
            allowance=leave_type.yearly_allowance,
        )
        balance = get_balance(session, employee_id, leave_type.id, year)
        if balance is None or balance.remaining < needed_days:
            available = 0 if balance is None else balance.remaining
            raise LeaveFlowError(
                409,
                "INSUFFICIENT_BALANCE",
                f"Insufficient {leave_type.code} balance for {year}: "
                f"requested {needed_days}, available {available}",
            )


def _build_response(
    leave_request: LeaveRequest,
    workdays: Sequence[date],
) -> LeaveRequestResponse:
    sorted_days = sorted(workdays)
    status_value: LeaveStatusLiteral = leave_request.status  # type: ignore[assignment]
    return LeaveRequestResponse(
        id=leave_request.id,
        employee_id=leave_request.employee_id,
        leave_type_id=leave_request.leave_type_id,
        start_date=leave_request.start_date,
        end_date=leave_request.end_date,
        reason=leave_request.reason,
        status=status_value,
        created_at=leave_request.created_at,
        acted_by=leave_request.acted_by,
        acted_at=leave_request.acted_at,
        chargeable_days=len(sorted_days),
        work_dates=sorted_days,
    )


def submit_leave_request(
    session: Session,
    raw_token: str,
    payload: LeaveRequestCreateRequest,
) -> LeaveRequestResponse:
    """Validate dates, overlaps, and balances, then persist a PENDING request."""

    def _op() -> tuple[LeaveRequest, list[date]]:
        actor = authenticate_actor(session, raw_token)
        leave_type = _require_active_leave_type(session, payload.leave_type_id)
        holiday_dates = list_holiday_dates(session)
        workdays = compute_workdays(
            payload.start_date,
            payload.end_date,
            holiday_dates,
        )
        if (
            find_overlapping_active_request(
                session,
                employee_id=actor.id,
                start_date=payload.start_date,
                end_date=payload.end_date,
            )
            is not None
        ):
            raise LeaveFlowError(
                409,
                "OVERLAPPING_LEAVE",
                "Requested dates overlap an existing pending or approved leave request",
            )
        _ensure_sufficient_balances(
            session,
            employee_id=actor.id,
            leave_type=leave_type,
            workdays=workdays,
        )
        leave_request = create_leave_request(
            session,
            employee_id=actor.id,
            leave_type_id=leave_type.id,
            start_date=payload.start_date,
            end_date=payload.end_date,
            reason=payload.reason,
        )
        replace_request_workdays(session, leave_request.id, workdays)
        return leave_request, workdays

    committed_request, committed_workdays = _run_write_transaction(session, _op)
    return _build_response(committed_request, committed_workdays)


def list_leave_requests_for_actor(
    session: Session,
    raw_token: str,
    *,
    status_filter: LeaveStatusLiteral | None = None,
    employee_id_filter: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    page: int = 1,
    page_size: int = 20,
) -> LeaveRequestListResponse:
    """List leave requests and total count scoped to the authenticated actor."""
    with session.begin():
        actor = authenticate_actor(session, raw_token)
        if (
            date_from is not None
            and date_to is not None
            and date_to < date_from
        ):
            raise LeaveFlowError(
                422,
                "INVALID_DATE_RANGE",
                "date_to must be on or after date_from",
            )
        rows, total = list_scoped_leave_requests(
            session,
            actor=actor,
            status_filter=status_filter,
            employee_id_filter=employee_id_filter,
            date_from=date_from,
            date_to=date_to,
            page=page,
            page_size=page_size,
        )
        workdays_by_req = list_workdays_for_requests(
            session,
            [row.id for row in rows],
        )

    items = [
        _build_response(row, workdays_by_req.get(row.id, []))
        for row in rows
    ]
    pages = (total + page_size - 1) // page_size if total > 0 else 0
    return LeaveRequestListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        pages=pages,
    )


def get_leave_request_detail(
    session: Session,
    raw_token: str,
    request_id: int,
) -> LeaveRequestResponse:
    """Fetch a leave request detail if visible to the caller, else 404."""
    with session.begin():
        actor = authenticate_actor(session, raw_token)
        leave_request = get_leave_request_by_id(session, request_id)
        if leave_request is None:
            raise LeaveFlowError(
                404,
                "LEAVE_REQUEST_NOT_FOUND",
                "Leave request not found",
            )

        is_visible = actor.role == "hr" or leave_request.employee_id == actor.id
        if not is_visible and actor.role == "manager":
            owner = get_employee_by_id(session, leave_request.employee_id)
            is_visible = owner is not None and owner.manager_id == actor.id

        if not is_visible:
            raise LeaveFlowError(
                404,
                "LEAVE_REQUEST_NOT_FOUND",
                "Leave request not found",
            )
        workdays = list_workdays_for_request(session, leave_request.id)

    return _build_response(leave_request, workdays)


DecisionAction = Literal["approve", "reject", "cancel"]
_DECISION_TARGET_STATUS: dict[DecisionAction, str] = {
    "approve": "APPROVED",
    "reject": "REJECTED",
    "cancel": "CANCELLED",
}


def decide_leave_request(
    session: Session,
    raw_token: str,
    request_id: int,
    action: DecisionAction,
    *,
    today_provider: Callable[[], date] = current_org_date,
) -> LeaveRequestResponse:
    """Execute approve, reject, or cancel atomically inside one transaction."""

    def _op() -> tuple[LeaveRequest, list[date]]:
        actor = authenticate_actor(session, raw_token)
        leave_request = get_for_decision(session, request_id)
        if leave_request is None:
            raise LeaveFlowError(
                404,
                "LEAVE_REQUEST_NOT_FOUND",
                "Leave request not found",
            )

        locked_employees = lock_employees_shared(
            session,
            [actor.id, leave_request.employee_id],
        )
        locked_actor = locked_employees.get(actor.id)
        locked_owner = locked_employees.get(leave_request.employee_id)
        if locked_actor is None or not locked_actor.active:
            raise LeaveFlowError(
                401,
                "INVALID_CREDENTIALS",
                "Invalid or inactive authentication credential",
            )
        if locked_owner is None:
            raise LeaveFlowError(
                404,
                "LEAVE_REQUEST_NOT_FOUND",
                "Leave request not found",
            )

        if action in ("approve", "reject"):
            if (
                locked_owner.manager_id != locked_actor.id
                or locked_actor.role not in ("manager", "hr")
            ):
                raise LeaveFlowError(
                    403,
                    "FORBIDDEN",
                    "Only the employee's current direct manager may decide this request",
                )
        else:
            if leave_request.employee_id != locked_actor.id:
                raise LeaveFlowError(
                    403,
                    "FORBIDDEN",
                    "Only the request owner may cancel a leave request",
                )

        if leave_request.status != "PENDING":
            raise LeaveFlowError(
                409,
                "INVALID_STATE",
                f"Cannot {action} a leave request in {leave_request.status} status",
            )

        if action == "cancel" and today_provider() >= leave_request.start_date:
            raise LeaveFlowError(
                409,
                "CANCELLATION_WINDOW_CLOSED",
                "Leave requests can only be cancelled before the start date",
            )

        workdays = list_workdays_for_request(session, leave_request.id)
        if action == "approve":
            charges_by_year = group_workdays_by_year(workdays)
            for year, charge_days in charges_by_year.items():
                remaining = try_debit(
                    session,
                    leave_request.employee_id,
                    leave_request.leave_type_id,
                    year,
                    charge_days,
                )
                if remaining is None:
                    raise LeaveFlowError(
                        409,
                        "INSUFFICIENT_BALANCE",
                        f"Insufficient leave balance for {year}",
                    )

        updated = transition_pending_request(
            session,
            request_id=leave_request.id,
            new_status=_DECISION_TARGET_STATUS[action],
            acted_by=locked_actor.id,
            acted_at=datetime.now(UTC),
        )
        if updated is None:
            raise LeaveFlowError(
                409,
                "INVALID_STATE",
                "Leave request is no longer pending",
            )
        return updated, workdays

    committed_request, committed_workdays = _run_write_transaction(session, _op)
    return _build_response(committed_request, committed_workdays)


def list_leave_requests_for_actor(
    session: Session,
    raw_token: str,
    *,
    status_filter: LeaveStatusLiteral | None = None,
    employee_id_filter: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    page: int = 1,
    page_size: int = 20,
) -> LeaveRequestListResponse:
    """List leave requests and total count scoped to the authenticated actor."""
    with session.begin():
        actor = authenticate_actor(session, raw_token)
        if (
            date_from is not None
            and date_to is not None
            and date_to < date_from
        ):
            raise LeaveFlowError(
                422,
                "INVALID_DATE_RANGE",
                "date_to must be on or after date_from",
            )
        rows, total = list_scoped_leave_requests(
            session,
            actor=actor,
            status_filter=status_filter,
            employee_id_filter=employee_id_filter,
            date_from=date_from,
            date_to=date_to,
            page=page,
            page_size=page_size,
        )
        workdays_by_req = list_workdays_for_requests(
            session,
            [row.id for row in rows],
        )

    items = [
        _build_response(row, workdays_by_req.get(row.id, []))
        for row in rows
    ]
    pages = (total + page_size - 1) // page_size if total > 0 else 0
    return LeaveRequestListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        pages=pages,
    )


def get_leave_request_detail(
    session: Session,
    raw_token: str,
    request_id: int,
) -> LeaveRequestResponse:
    """Fetch a leave request detail if visible to the caller, else 404."""
    with session.begin():
        actor = authenticate_actor(session, raw_token)
        leave_request = get_leave_request_by_id(session, request_id)
        if leave_request is None:
            raise LeaveFlowError(
                404,
                "LEAVE_REQUEST_NOT_FOUND",
                "Leave request not found",
            )

        is_visible = actor.role == "hr" or leave_request.employee_id == actor.id
        if not is_visible and actor.role == "manager":
            owner = get_employee_by_id(session, leave_request.employee_id)
            is_visible = owner is not None and owner.manager_id == actor.id

        if not is_visible:
            raise LeaveFlowError(
                404,
                "LEAVE_REQUEST_NOT_FOUND",
                "Leave request not found",
            )
        workdays = list_workdays_for_request(session, leave_request.id)

    return _build_response(leave_request, workdays)


def edit_leave_request(
    session: Session,
    raw_token: str,
    request_id: int,
    payload: LeaveRequestUpdateRequest,
    *,
    today_provider: Callable[[], date] = current_org_date,
) -> LeaveRequestResponse:
    """Edit an eligible pending leave request owned by the caller."""
    fields_set = payload.model_fields_set

    def _op() -> tuple[LeaveRequest, list[date]]:
        actor = authenticate_actor(session, raw_token)
        leave_request = get_for_decision(session, request_id)
        if leave_request is None:
            raise LeaveFlowError(
                404,
                "LEAVE_REQUEST_NOT_FOUND",
                "Leave request not found",
            )
        if leave_request.employee_id != actor.id:
            raise LeaveFlowError(
                403,
                "FORBIDDEN",
                "Only the request owner may edit a leave request",
            )
        if leave_request.status != "PENDING":
            raise LeaveFlowError(
                409,
                "INVALID_STATE",
                "Only pending leave requests can be edited",
            )
        if today_provider() >= leave_request.start_date:
            raise LeaveFlowError(
                409,
                "EDIT_WINDOW_CLOSED",
                "Pending leave requests can only be edited before the original start date",
            )

        new_start = (
            payload.start_date
            if "start_date" in fields_set and payload.start_date is not None
            else leave_request.start_date
        )
        new_end = (
            payload.end_date
            if "end_date" in fields_set and payload.end_date is not None
            else leave_request.end_date
        )
        new_type_id = (
            payload.leave_type_id
            if "leave_type_id" in fields_set and payload.leave_type_id is not None
            else leave_request.leave_type_id
        )

        dates_changed = (
            new_start != leave_request.start_date
            or new_end != leave_request.end_date
        )
        type_changed = new_type_id != leave_request.leave_type_id

        if type_changed:
            leave_type = _require_active_leave_type(session, new_type_id)
        else:
            existing_type = get_leave_type_by_id(session, leave_request.leave_type_id)
            if existing_type is None:
                raise LeaveFlowError(
                    404,
                    "LEAVE_TYPE_NOT_FOUND",
                    "Leave type not found",
                )
            leave_type = existing_type

        if "reason" in fields_set:
            leave_request.reason = payload.reason

        if not dates_changed and not type_changed:
            workdays = list_workdays_for_request(session, leave_request.id)
            session.flush()
            return leave_request, workdays

        if dates_changed:
            holiday_dates = list_holiday_dates(session)
            workdays = compute_workdays(new_start, new_end, holiday_dates)
            if (
                find_overlapping_active_request(
                    session,
                    employee_id=actor.id,
                    start_date=new_start,
                    end_date=new_end,
                    exclude_request_id=leave_request.id,
                )
                is not None
            ):
                raise LeaveFlowError(
                    409,
                    "OVERLAPPING_LEAVE",
                    "Requested dates overlap an existing pending or approved leave request",
                )
        else:
            workdays = list_workdays_for_request(session, leave_request.id)

        _ensure_sufficient_balances(
            session,
            employee_id=actor.id,
            leave_type=leave_type,
            workdays=workdays,
        )

        leave_request.leave_type_id = new_type_id
        leave_request.start_date = new_start
        leave_request.end_date = new_end
        session.flush()
        if dates_changed:
            replace_request_workdays(session, leave_request.id, workdays)
        return leave_request, workdays

    committed_request, committed_workdays = _run_write_transaction(session, _op)
    return _build_response(committed_request, committed_workdays)


def list_leave_requests_for_actor(
    session: Session,
    raw_token: str,
    *,
    status_filter: LeaveStatusLiteral | None = None,
    employee_id_filter: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    page: int = 1,
    page_size: int = 20,
) -> LeaveRequestListResponse:
    """List leave requests and total count scoped to the authenticated actor."""
    with session.begin():
        actor = authenticate_actor(session, raw_token)
        if (
            date_from is not None
            and date_to is not None
            and date_to < date_from
        ):
            raise LeaveFlowError(
                422,
                "INVALID_DATE_RANGE",
                "date_to must be on or after date_from",
            )
        rows, total = list_scoped_leave_requests(
            session,
            actor=actor,
            status_filter=status_filter,
            employee_id_filter=employee_id_filter,
            date_from=date_from,
            date_to=date_to,
            page=page,
            page_size=page_size,
        )
        workdays_by_req = list_workdays_for_requests(
            session,
            [row.id for row in rows],
        )

    items = [
        _build_response(row, workdays_by_req.get(row.id, []))
        for row in rows
    ]
    pages = (total + page_size - 1) // page_size if total > 0 else 0
    return LeaveRequestListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        pages=pages,
    )


def get_leave_request_detail(
    session: Session,
    raw_token: str,
    request_id: int,
) -> LeaveRequestResponse:
    """Fetch a leave request detail if visible to the caller, else 404."""
    with session.begin():
        actor = authenticate_actor(session, raw_token)
        leave_request = get_leave_request_by_id(session, request_id)
        if leave_request is None:
            raise LeaveFlowError(
                404,
                "LEAVE_REQUEST_NOT_FOUND",
                "Leave request not found",
            )

        is_visible = actor.role == "hr" or leave_request.employee_id == actor.id
        if not is_visible and actor.role == "manager":
            owner = get_employee_by_id(session, leave_request.employee_id)
            is_visible = owner is not None and owner.manager_id == actor.id

        if not is_visible:
            raise LeaveFlowError(
                404,
                "LEAVE_REQUEST_NOT_FOUND",
                "Leave request not found",
            )
        workdays = list_workdays_for_request(session, leave_request.id)

    return _build_response(leave_request, workdays)


DecisionAction = Literal["approve", "reject", "cancel"]
_DECISION_TARGET_STATUS: dict[DecisionAction, str] = {
    "approve": "APPROVED",
    "reject": "REJECTED",
    "cancel": "CANCELLED",
}


def decide_leave_request(
    session: Session,
    raw_token: str,
    request_id: int,
    action: DecisionAction,
    *,
    today_provider: Callable[[], date] = current_org_date,
) -> LeaveRequestResponse:
    """Execute approve, reject, or cancel atomically inside one transaction."""

    def _op() -> tuple[LeaveRequest, list[date]]:
        actor = authenticate_actor(session, raw_token)
        leave_request = get_for_decision(session, request_id)
        if leave_request is None:
            raise LeaveFlowError(
                404,
                "LEAVE_REQUEST_NOT_FOUND",
                "Leave request not found",
            )

        locked_employees = lock_employees_shared(
            session,
            [actor.id, leave_request.employee_id],
        )
        locked_actor = locked_employees.get(actor.id)
        locked_owner = locked_employees.get(leave_request.employee_id)
        if locked_actor is None or not locked_actor.active:
            raise LeaveFlowError(
                401,
                "INVALID_CREDENTIALS",
                "Invalid or inactive authentication credential",
            )
        if locked_owner is None:
            raise LeaveFlowError(
                404,
                "LEAVE_REQUEST_NOT_FOUND",
                "Leave request not found",
            )

        if action in ("approve", "reject"):
            if (
                locked_owner.manager_id != locked_actor.id
                or locked_actor.role not in ("manager", "hr")
            ):
                raise LeaveFlowError(
                    403,
                    "FORBIDDEN",
                    "Only the employee's current direct manager may decide this request",
                )
        else:
            if leave_request.employee_id != locked_actor.id:
                raise LeaveFlowError(
                    403,
                    "FORBIDDEN",
                    "Only the request owner may cancel a leave request",
                )

        if leave_request.status != "PENDING":
            raise LeaveFlowError(
                409,
                "INVALID_STATE",
                f"Cannot {action} a leave request in {leave_request.status} status",
            )

        if action == "cancel" and today_provider() >= leave_request.start_date:
            raise LeaveFlowError(
                409,
                "CANCELLATION_WINDOW_CLOSED",
                "Leave requests can only be cancelled before the start date",
            )

        workdays = list_workdays_for_request(session, leave_request.id)
        if action == "approve":
            charges_by_year = group_workdays_by_year(workdays)
            for year, charge_days in charges_by_year.items():
                remaining = try_debit(
                    session,
                    leave_request.employee_id,
                    leave_request.leave_type_id,
                    year,
                    charge_days,
                )
                if remaining is None:
                    raise LeaveFlowError(
                        409,
                        "INSUFFICIENT_BALANCE",
                        f"Insufficient leave balance for {year}",
                    )

        updated = transition_pending_request(
            session,
            request_id=leave_request.id,
            new_status=_DECISION_TARGET_STATUS[action],
            acted_by=locked_actor.id,
            acted_at=datetime.now(UTC),
        )
        if updated is None:
            raise LeaveFlowError(
                409,
                "INVALID_STATE",
                "Leave request is no longer pending",
            )
        return updated, workdays

    committed_request, committed_workdays = _run_write_transaction(session, _op)
    return _build_response(committed_request, committed_workdays)


def list_leave_requests_for_actor(
    session: Session,
    raw_token: str,
    *,
    status_filter: LeaveStatusLiteral | None = None,
    employee_id_filter: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    page: int = 1,
    page_size: int = 20,
) -> LeaveRequestListResponse:
    """List leave requests and total count scoped to the authenticated actor."""
    with session.begin():
        actor = authenticate_actor(session, raw_token)
        if (
            date_from is not None
            and date_to is not None
            and date_to < date_from
        ):
            raise LeaveFlowError(
                422,
                "INVALID_DATE_RANGE",
                "date_to must be on or after date_from",
            )
        rows, total = list_scoped_leave_requests(
            session,
            actor=actor,
            status_filter=status_filter,
            employee_id_filter=employee_id_filter,
            date_from=date_from,
            date_to=date_to,
            page=page,
            page_size=page_size,
        )
        workdays_by_req = list_workdays_for_requests(
            session,
            [row.id for row in rows],
        )

    items = [
        _build_response(row, workdays_by_req.get(row.id, []))
        for row in rows
    ]
    pages = (total + page_size - 1) // page_size if total > 0 else 0
    return LeaveRequestListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        pages=pages,
    )


def get_leave_request_detail(
    session: Session,
    raw_token: str,
    request_id: int,
) -> LeaveRequestResponse:
    """Fetch a leave request detail if visible to the caller, else 404."""
    with session.begin():
        actor = authenticate_actor(session, raw_token)
        leave_request = get_leave_request_by_id(session, request_id)
        if leave_request is None:
            raise LeaveFlowError(
                404,
                "LEAVE_REQUEST_NOT_FOUND",
                "Leave request not found",
            )

        is_visible = actor.role == "hr" or leave_request.employee_id == actor.id
        if not is_visible and actor.role == "manager":
            owner = get_employee_by_id(session, leave_request.employee_id)
            is_visible = owner is not None and owner.manager_id == actor.id

        if not is_visible:
            raise LeaveFlowError(
                404,
                "LEAVE_REQUEST_NOT_FOUND",
                "Leave request not found",
            )
        workdays = list_workdays_for_request(session, leave_request.id)

    return _build_response(leave_request, workdays)
