"""Application services for caller identity and HR administration."""

from datetime import date

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import authenticate_actor, require_hr
from app.db.models import Employee
from app.errors import LeaveFlowError
from app.repositories.balances import list_balances_for_employee_year
from app.repositories.employees import (
    create_employee,
    get_employee_by_email,
    get_employee_by_id,
    list_employees_for_actor,
)
from app.repositories.requests import (
    create_holiday,
    create_leave_type,
    delete_holiday,
    get_holiday,
    get_leave_type_by_code,
    get_leave_type_by_id,
    list_holidays,
    list_leave_types,
)
from app.schemas import (
    BalanceItemResponse,
    EmployeeBalancesResponse,
    EmployeeCreateRequest,
    EmployeeResponse,
    EmployeeUpdateRequest,
    HolidayCreateRequest,
    HolidayResponse,
    HolidayUpdateRequest,
    LeaveTypeCreateRequest,
    LeaveTypeResponse,
    LeaveTypeUpdateRequest,
)


def _is_employee_visible(actor: Employee, target: Employee) -> bool:
    if actor.role == "hr":
        return True
    if actor.role == "manager":
        return target.id == actor.id or target.manager_id == actor.id
    return target.id == actor.id


def _validate_manager_assignment(
    session: Session,
    *,
    employee_id: int | None,
    manager_id: int,
) -> None:
    if employee_id is not None and manager_id == employee_id:
        raise LeaveFlowError(
            422,
            "INVALID_MANAGER",
            "An employee cannot be their own manager",
        )
    manager = get_employee_by_id(session, manager_id)
    if manager is None:
        raise LeaveFlowError(
            422,
            "INVALID_MANAGER",
            "Assigned manager does not exist",
        )
    if not manager.active:
        raise LeaveFlowError(
            422,
            "INVALID_MANAGER",
            "Assigned manager must be active",
        )
    if manager.role not in ("manager", "hr"):
        raise LeaveFlowError(
            422,
            "INVALID_MANAGER",
            "Assigned manager must have a manager or hr role",
        )
    if employee_id is None:
        return

    # Walk upward from the candidate manager to prevent reporting cycles.
    visited: set[int] = set()
    current: Employee | None = manager
    while current is not None:
        if current.id == employee_id:
            raise LeaveFlowError(
                422,
                "REPORTING_CYCLE",
                "Manager assignment creates a reporting cycle",
            )
        if current.id in visited or current.manager_id is None:
            break
        visited.add(current.id)
        current = get_employee_by_id(session, current.manager_id)


def get_me(session: Session, raw_token: str) -> EmployeeResponse:
    """Return the authenticated caller's employee profile."""
    with session.begin():
        actor = authenticate_actor(session, raw_token)
        response = EmployeeResponse.model_validate(actor)
    return response


def get_own_reporting_manager(session: Session, raw_token: str) -> EmployeeResponse | None:
    """Return the authenticated caller's assigned direct manager, if any."""
    with session.begin():
        actor = authenticate_actor(session, raw_token)
        if actor.manager_id is None:
            return None
        manager = get_employee_by_id(session, actor.manager_id)
        if manager is None:
            return None
        return EmployeeResponse.model_validate(manager)


def list_visible_employees(
    session: Session,
    raw_token: str,
) -> list[EmployeeResponse]:
    """List employees visible within the caller's role scope."""
    with session.begin():
        actor = authenticate_actor(session, raw_token)
        employees = list_employees_for_actor(session, actor)
        responses = [EmployeeResponse.model_validate(emp) for emp in employees]
    return responses


def get_visible_employee(
    session: Session,
    raw_token: str,
    employee_id: int,
) -> EmployeeResponse:
    """Fetch an employee if visible to the caller, else raise 404."""
    with session.begin():
        actor = authenticate_actor(session, raw_token)
        target = get_employee_by_id(session, employee_id)
        if target is None or not _is_employee_visible(actor, target):
            raise LeaveFlowError(404, "EMPLOYEE_NOT_FOUND", "Employee not found")
        response = EmployeeResponse.model_validate(target)
    return response


def get_employee_yearly_balances(
    session: Session,
    raw_token: str,
    employee_id: int,
    year: int,
) -> EmployeeBalancesResponse:
    """Return yearly allowance and remaining days per leave type within caller scope."""
    with session.begin():
        actor = authenticate_actor(session, raw_token)
        target = get_employee_by_id(session, employee_id)
        if target is None or not _is_employee_visible(actor, target):
            raise LeaveFlowError(404, "EMPLOYEE_NOT_FOUND", "Employee not found")
        leave_types = list_leave_types(session)
        persisted = {
            bal.leave_type_id: bal
            for bal in list_balances_for_employee_year(session, target.id, year)
        }

    items: list[BalanceItemResponse] = []
    for leave_type in leave_types:
        existing = persisted.get(leave_type.id)
        if existing is not None:
            items.append(
                BalanceItemResponse(
                    leave_type_id=leave_type.id,
                    leave_type_code=leave_type.code,
                    leave_type_name=leave_type.name,
                    year=year,
                    allowance=existing.allowance,
                    remaining=existing.remaining,
                    active=leave_type.active,
                )
            )
        elif leave_type.active:
            items.append(
                BalanceItemResponse(
                    leave_type_id=leave_type.id,
                    leave_type_code=leave_type.code,
                    leave_type_name=leave_type.name,
                    year=year,
                    allowance=leave_type.yearly_allowance,
                    remaining=leave_type.yearly_allowance,
                    active=leave_type.active,
                )
            )
    return EmployeeBalancesResponse(employee_id=target.id, year=year, items=items)


def create_employee_record(
    session: Session,
    raw_token: str,
    payload: EmployeeCreateRequest,
) -> EmployeeResponse:
    """Create a new employee (HR only)."""
    try:
        with session.begin():
            actor = authenticate_actor(session, raw_token)
            require_hr(actor)
            if get_employee_by_email(session, payload.email) is not None:
                raise LeaveFlowError(
                    409,
                    "DUPLICATE_EMAIL",
                    "An employee with that email already exists",
                )
            if payload.manager_id is not None:
                _validate_manager_assignment(
                    session,
                    employee_id=None,
                    manager_id=payload.manager_id,
                )
            employee = create_employee(
                session,
                name=payload.name,
                email=payload.email,
                role=payload.role,
                manager_id=payload.manager_id,
                active=payload.active,
            )
            response = EmployeeResponse.model_validate(employee)
        return response
    except IntegrityError as exc:
        raise LeaveFlowError(
            409,
            "DUPLICATE_EMAIL",
            "An employee with that email already exists",
        ) from exc


def update_employee_record(
    session: Session,
    raw_token: str,
    employee_id: int,
    payload: EmployeeUpdateRequest,
) -> EmployeeResponse:
    """Update an employee record and reporting line (HR only)."""
    fields_set = payload.model_fields_set
    try:
        with session.begin():
            actor = authenticate_actor(session, raw_token)
            require_hr(actor)
            target = get_employee_by_id(session, employee_id)
            if target is None:
                raise LeaveFlowError(404, "EMPLOYEE_NOT_FOUND", "Employee not found")

            if "email" in fields_set and payload.email is not None:
                existing = get_employee_by_email(session, payload.email)
                if existing is not None and existing.id != employee_id:
                    raise LeaveFlowError(
                        409,
                        "DUPLICATE_EMAIL",
                        "An employee with that email already exists",
                    )
                target.email = payload.email

            if "name" in fields_set and payload.name is not None:
                target.name = payload.name

            if "role" in fields_set and payload.role is not None:
                target.role = payload.role

            if "active" in fields_set and payload.active is not None:
                target.active = payload.active

            if "manager_id" in fields_set:
                if payload.manager_id is not None:
                    _validate_manager_assignment(
                        session,
                        employee_id=employee_id,
                        manager_id=payload.manager_id,
                    )
                target.manager_id = payload.manager_id

            session.flush()
            response = EmployeeResponse.model_validate(target)
        return response
    except IntegrityError as exc:
        raise LeaveFlowError(
            409,
            "DUPLICATE_EMAIL",
            "An employee with that email already exists",
        ) from exc


def deactivate_employee_record(
    session: Session,
    raw_token: str,
    employee_id: int,
) -> None:
    """Deactivate an employee while preserving historical references (HR only)."""
    with session.begin():
        actor = authenticate_actor(session, raw_token)
        require_hr(actor)
        target = get_employee_by_id(session, employee_id)
        if target is None:
            raise LeaveFlowError(404, "EMPLOYEE_NOT_FOUND", "Employee not found")
        target.active = False


def list_all_leave_types(
    session: Session,
    raw_token: str,
) -> list[LeaveTypeResponse]:
    """List all leave types for any authenticated active employee."""
    with session.begin():
        authenticate_actor(session, raw_token)
        items = list_leave_types(session)
        responses = [LeaveTypeResponse.model_validate(item) for item in items]
    return responses


def get_leave_type_record(
    session: Session,
    raw_token: str,
    leave_type_id: int,
) -> LeaveTypeResponse:
    """Fetch one leave type by ID."""
    with session.begin():
        authenticate_actor(session, raw_token)
        leave_type = get_leave_type_by_id(session, leave_type_id)
        if leave_type is None:
            raise LeaveFlowError(404, "LEAVE_TYPE_NOT_FOUND", "Leave type not found")
        response = LeaveTypeResponse.model_validate(leave_type)
    return response


def create_leave_type_record(
    session: Session,
    raw_token: str,
    payload: LeaveTypeCreateRequest,
) -> LeaveTypeResponse:
    """Create a leave type (HR only)."""
    try:
        with session.begin():
            actor = authenticate_actor(session, raw_token)
            require_hr(actor)
            if get_leave_type_by_code(session, payload.code) is not None:
                raise LeaveFlowError(
                    409,
                    "DUPLICATE_LEAVE_TYPE",
                    "A leave type with that code already exists",
                )
            leave_type = create_leave_type(
                session,
                code=payload.code,
                name=payload.name,
                yearly_allowance=payload.yearly_allowance,
                active=payload.active,
            )
            response = LeaveTypeResponse.model_validate(leave_type)
        return response
    except IntegrityError as exc:
        raise LeaveFlowError(
            409,
            "DUPLICATE_LEAVE_TYPE",
            "A leave type with that code already exists",
        ) from exc


def update_leave_type_record(
    session: Session,
    raw_token: str,
    leave_type_id: int,
    payload: LeaveTypeUpdateRequest,
) -> LeaveTypeResponse:
    """Update a leave type (HR only)."""
    fields_set = payload.model_fields_set
    try:
        with session.begin():
            actor = authenticate_actor(session, raw_token)
            require_hr(actor)
            leave_type = get_leave_type_by_id(session, leave_type_id)
            if leave_type is None:
                raise LeaveFlowError(
                    404,
                    "LEAVE_TYPE_NOT_FOUND",
                    "Leave type not found",
                )
            if "code" in fields_set and payload.code is not None:
                existing = get_leave_type_by_code(session, payload.code)
                if existing is not None and existing.id != leave_type_id:
                    raise LeaveFlowError(
                        409,
                        "DUPLICATE_LEAVE_TYPE",
                        "A leave type with that code already exists",
                    )
                leave_type.code = payload.code
            if "name" in fields_set and payload.name is not None:
                leave_type.name = payload.name
            if (
                "yearly_allowance" in fields_set
                and payload.yearly_allowance is not None
            ):
                leave_type.yearly_allowance = payload.yearly_allowance
            if "active" in fields_set and payload.active is not None:
                leave_type.active = payload.active

            session.flush()
            response = LeaveTypeResponse.model_validate(leave_type)
        return response
    except IntegrityError as exc:
        raise LeaveFlowError(
            409,
            "DUPLICATE_LEAVE_TYPE",
            "A leave type with that code already exists",
        ) from exc


def retire_leave_type_record(
    session: Session,
    raw_token: str,
    leave_type_id: int,
) -> None:
    """Retire a leave type while preserving historical references (HR only)."""
    with session.begin():
        actor = authenticate_actor(session, raw_token)
        require_hr(actor)
        leave_type = get_leave_type_by_id(session, leave_type_id)
        if leave_type is None:
            raise LeaveFlowError(404, "LEAVE_TYPE_NOT_FOUND", "Leave type not found")
        leave_type.active = False


def list_all_holidays(
    session: Session,
    raw_token: str,
) -> list[HolidayResponse]:
    """List all configured organization holidays."""
    with session.begin():
        authenticate_actor(session, raw_token)
        holidays = list_holidays(session)
        responses = [HolidayResponse.model_validate(item) for item in holidays]
    return responses


def get_holiday_record(
    session: Session,
    raw_token: str,
    day: date,
) -> HolidayResponse:
    """Fetch a configured holiday by date."""
    with session.begin():
        authenticate_actor(session, raw_token)
        holiday = get_holiday(session, day)
        if holiday is None:
            raise LeaveFlowError(404, "HOLIDAY_NOT_FOUND", "Holiday not found")
        response = HolidayResponse.model_validate(holiday)
    return response


def create_holiday_record(
    session: Session,
    raw_token: str,
    payload: HolidayCreateRequest,
) -> HolidayResponse:
    """Add an organization holiday (HR only)."""
    try:
        with session.begin():
            actor = authenticate_actor(session, raw_token)
            require_hr(actor)
            if get_holiday(session, payload.day) is not None:
                raise LeaveFlowError(
                    409,
                    "DUPLICATE_HOLIDAY",
                    "A holiday is already configured for that date",
                )
            holiday = create_holiday(session, day=payload.day, label=payload.label)
            response = HolidayResponse.model_validate(holiday)
        return response
    except IntegrityError as exc:
        raise LeaveFlowError(
            409,
            "DUPLICATE_HOLIDAY",
            "A holiday is already configured for that date",
        ) from exc


def update_holiday_record(
    session: Session,
    raw_token: str,
    day: date,
    payload: HolidayUpdateRequest,
) -> HolidayResponse:
    """Update a configured holiday label (HR only)."""
    with session.begin():
        actor = authenticate_actor(session, raw_token)
        require_hr(actor)
        holiday = get_holiday(session, day)
        if holiday is None:
            raise LeaveFlowError(404, "HOLIDAY_NOT_FOUND", "Holiday not found")
        holiday.label = payload.label
        session.flush()
        response = HolidayResponse.model_validate(holiday)
    return response


def delete_holiday_record(
    session: Session,
    raw_token: str,
    day: date,
) -> None:
    """Delete a configured holiday (HR only)."""
    with session.begin():
        actor = authenticate_actor(session, raw_token)
        require_hr(actor)
        holiday = get_holiday(session, day)
        if holiday is None:
            raise LeaveFlowError(404, "HOLIDAY_NOT_FOUND", "Holiday not found")
        delete_holiday(session, holiday)
