"""Leave type, holiday, and leave request repository queries."""

from collections.abc import Sequence
from datetime import date, datetime

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.models import Employee, Holiday, LeaveRequest, LeaveType, RequestWorkday


def get_leave_type_by_id(
    session: Session,
    leave_type_id: int,
) -> LeaveType | None:
    """Fetch a leave type by primary key."""
    return session.get(LeaveType, leave_type_id)


def get_leave_type_by_code(session: Session, code: str) -> LeaveType | None:
    """Fetch a leave type by unique code."""
    statement = select(LeaveType).where(LeaveType.code == code)
    return session.scalar(statement)


def list_leave_types(session: Session) -> list[LeaveType]:
    """Return all configured leave types ordered by ID."""
    statement = select(LeaveType).order_by(LeaveType.id.asc())
    return list(session.scalars(statement))


def create_leave_type(
    session: Session,
    *,
    code: str,
    name: str,
    yearly_allowance: int,
    active: bool = True,
) -> LeaveType:
    """Create and flush a new leave type."""
    leave_type = LeaveType(
        code=code,
        name=name,
        yearly_allowance=yearly_allowance,
        active=active,
    )
    session.add(leave_type)
    session.flush()
    return leave_type


def list_holidays(session: Session) -> list[Holiday]:
    """Return configured holidays ordered by date."""
    statement = select(Holiday).order_by(Holiday.day.asc())
    return list(session.scalars(statement))


def list_holiday_dates(session: Session) -> list[date]:
    """Return configured holiday dates ordered ascending."""
    statement = select(Holiday.day).order_by(Holiday.day.asc())
    return list(session.scalars(statement))


def get_holiday(session: Session, day: date) -> Holiday | None:
    """Fetch a holiday by calendar date."""
    return session.get(Holiday, day)


def create_holiday(
    session: Session,
    *,
    day: date,
    label: str,
) -> Holiday:
    """Create and flush a holiday entry."""
    holiday = Holiday(day=day, label=label)
    session.add(holiday)
    session.flush()
    return holiday


def delete_holiday(session: Session, holiday: Holiday) -> None:
    """Remove a holiday entry and flush."""
    session.delete(holiday)
    session.flush()


def get_leave_request_by_id(
    session: Session,
    request_id: int,
) -> LeaveRequest | None:
    """Fetch a leave request without locking."""
    return session.get(LeaveRequest, request_id)


def get_for_decision(
    session: Session,
    request_id: int,
) -> LeaveRequest | None:
    """Lock a leave request row FOR UPDATE and refresh state after waiting."""
    query = (
        select(LeaveRequest)
        .where(LeaveRequest.id == request_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return session.scalar(query)


def transition_pending_request(
    session: Session,
    *,
    request_id: int,
    new_status: str,
    acted_by: int,
    acted_at: datetime,
) -> LeaveRequest | None:
    """Atomically transition a PENDING request to a terminal status."""
    statement = (
        update(LeaveRequest)
        .where(
            LeaveRequest.id == request_id,
            LeaveRequest.status == "PENDING",
        )
        .values(
            status=new_status,
            acted_by=acted_by,
            acted_at=acted_at,
        )
        .returning(LeaveRequest)
        .execution_options(populate_existing=True)
    )
    return session.scalar(statement)


def find_overlapping_active_request(
    session: Session,
    *,
    employee_id: int,
    start_date: date,
    end_date: date,
    exclude_request_id: int | None = None,
) -> LeaveRequest | None:
    """Find any PENDING or APPROVED request for the employee intersecting the range."""
    statement = select(LeaveRequest).where(
        LeaveRequest.employee_id == employee_id,
        LeaveRequest.status.in_(("PENDING", "APPROVED")),
        LeaveRequest.start_date <= end_date,
        LeaveRequest.end_date >= start_date,
    )
    if exclude_request_id is not None:
        statement = statement.where(LeaveRequest.id != exclude_request_id)
    return session.scalar(statement.limit(1))


def create_leave_request(
    session: Session,
    *,
    employee_id: int,
    leave_type_id: int,
    start_date: date,
    end_date: date,
    reason: str | None,
) -> LeaveRequest:
    """Create and flush a new PENDING leave request."""
    leave_request = LeaveRequest(
        employee_id=employee_id,
        leave_type_id=leave_type_id,
        start_date=start_date,
        end_date=end_date,
        reason=reason,
        status="PENDING",
    )
    session.add(leave_request)
    session.flush()
    return leave_request


def list_workdays_for_requests(
    session: Session,
    request_ids: Sequence[int],
) -> dict[int, list[date]]:
    """Fetch sorted materialized work dates grouped by request ID."""
    if not request_ids:
        return {}
    statement = (
        select(RequestWorkday.request_id, RequestWorkday.work_date)
        .where(RequestWorkday.request_id.in_(request_ids))
        .order_by(RequestWorkday.request_id.asc(), RequestWorkday.work_date.asc())
    )
    grouped: dict[int, list[date]] = {req_id: [] for req_id in request_ids}
    for req_id, work_date in session.execute(statement):
        grouped.setdefault(req_id, []).append(work_date)
    return grouped


def list_scoped_leave_requests(
    session: Session,
    *,
    actor: Employee,
    status_filter: str | None = None,
    employee_id_filter: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[LeaveRequest], int]:
    """Return paginated leave requests and total count within the actor's scope."""
    conditions = []
    needs_owner_join = actor.role == "manager"

    if actor.role == "manager":
        conditions.append(
            or_(
                LeaveRequest.employee_id == actor.id,
                Employee.manager_id == actor.id,
            )
        )
    elif actor.role != "hr":
        conditions.append(LeaveRequest.employee_id == actor.id)

    if status_filter is not None:
        conditions.append(LeaveRequest.status == status_filter)
    if employee_id_filter is not None:
        conditions.append(LeaveRequest.employee_id == employee_id_filter)
    if date_from is not None:
        conditions.append(LeaveRequest.end_date >= date_from)
    if date_to is not None:
        conditions.append(LeaveRequest.start_date <= date_to)

    count_stmt = select(func.count(LeaveRequest.id)).select_from(LeaveRequest)
    items_stmt = select(LeaveRequest)
    if needs_owner_join:
        count_stmt = count_stmt.join(
            Employee, Employee.id == LeaveRequest.employee_id
        )
        items_stmt = items_stmt.join(
            Employee, Employee.id == LeaveRequest.employee_id
        )

    if conditions:
        count_stmt = count_stmt.where(*conditions)
        items_stmt = items_stmt.where(*conditions)

    total = int(session.execute(count_stmt).scalar_one())

    offset = (page - 1) * page_size
    items_stmt = (
        items_stmt.order_by(
            LeaveRequest.created_at.desc(),
            LeaveRequest.id.desc(),
        )
        .limit(page_size)
        .offset(offset)
    )
    items = list(session.scalars(items_stmt))
    return items, total


def list_workdays_for_request(
    session: Session,
    request_id: int,
) -> list[date]:
    """Return sorted materialized work dates for a leave request."""
    statement = (
        select(RequestWorkday.work_date)
        .where(RequestWorkday.request_id == request_id)
        .order_by(RequestWorkday.work_date.asc())
    )
    return list(session.scalars(statement))


def replace_request_workdays(
    session: Session,
    request_id: int,
    workdays: Sequence[date],
) -> None:
    """Replace the materialized workday snapshot for a leave request."""
    session.execute(
        delete(RequestWorkday).where(RequestWorkday.request_id == request_id)
    )
    session.flush()
    session.add_all(
        [
            RequestWorkday(request_id=request_id, work_date=work_date)
            for work_date in workdays
        ]
    )
    session.flush()


def seed_leave_type_if_absent(
    session: Session,
    *,
    code: str,
    name: str,
    yearly_allowance: int,
    active: bool = True,
) -> LeaveType:
    """Insert a leave type by unique code if absent, then return the row."""
    statement = (
        insert(LeaveType)
        .values(
            code=code,
            name=name,
            yearly_allowance=yearly_allowance,
            active=active,
        )
        .on_conflict_do_nothing(index_elements=[LeaveType.code])
    )
    session.execute(statement)
    leave_type = get_leave_type_by_code(session, code)
    if leave_type is None:
        raise RuntimeError(f"Failed to load leave type '{code}' after insert")
    return leave_type


def seed_holiday_if_absent(
    session: Session,
    *,
    day: date,
    label: str,
) -> bool:
    """Insert a holiday if the date does not already exist."""
    statement = (
        insert(Holiday)
        .values(day=day, label=label)
        .on_conflict_do_nothing(index_elements=[Holiday.day])
        .returning(Holiday.day)
    )
    return session.execute(statement).scalar_one_or_none() is not None
