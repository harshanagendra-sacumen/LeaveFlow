"""Employee and API token repository queries."""

from collections.abc import Sequence

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.models import ApiToken, Employee


def get_employee_by_id(session: Session, employee_id: int) -> Employee | None:
    """Fetch an employee by primary key."""
    return session.get(Employee, employee_id)


def lock_employees_shared(
    session: Session,
    employee_ids: Sequence[int],
) -> dict[int, Employee]:
    """Acquire FOR SHARE row locks in ascending ID order and return fresh rows."""
    sorted_ids = sorted(set(employee_ids))
    if not sorted_ids:
        return {}
    statement = (
        select(Employee)
        .where(Employee.id.in_(sorted_ids))
        .order_by(Employee.id.asc())
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    )
    rows = list(session.scalars(statement))
    return {row.id: row for row in rows}


def get_employee_by_email(session: Session, email: str) -> Employee | None:
    """Fetch an employee by normalized email address."""
    normalized = email.strip().lower()
    statement = select(Employee).where(Employee.email == normalized)
    return session.scalar(statement)


def list_employees(session: Session) -> list[Employee]:
    """Return all employees ordered by ID."""
    statement = select(Employee).order_by(Employee.id.asc())
    return list(session.scalars(statement))


def list_employees_for_actor(
    session: Session,
    actor: Employee,
) -> list[Employee]:
    """Return employees visible to the authenticated actor."""
    statement = select(Employee)
    if actor.role == "manager":
        statement = statement.where(
            or_(Employee.id == actor.id, Employee.manager_id == actor.id)
        )
    elif actor.role != "hr":
        statement = statement.where(Employee.id == actor.id)
    statement = statement.order_by(Employee.id.asc())
    return list(session.scalars(statement))


def create_employee(
    session: Session,
    *,
    name: str,
    email: str,
    role: str,
    manager_id: int | None,
    active: bool = True,
) -> Employee:
    """Create and flush a new employee record."""
    employee = Employee(
        name=name,
        email=email,
        role=role,
        manager_id=manager_id,
        active=active,
    )
    session.add(employee)
    session.flush()
    return employee


def insert_api_token(
    session: Session,
    *,
    employee_id: int,
    token_hash: bytes,
) -> ApiToken:
    """Persist an opaque token digest for an employee."""
    token_row = ApiToken(token_hash=token_hash, employee_id=employee_id)
    session.add(token_row)
    session.flush()
    return token_row


def get_employee_by_token_hash(
    session: Session,
    token_hash: bytes,
) -> Employee | None:
    """Resolve an active or inactive employee for a stored token digest."""
    statement = (
        select(Employee)
        .join(ApiToken, ApiToken.employee_id == Employee.id)
        .where(ApiToken.token_hash == token_hash)
    )
    return session.scalar(statement)


def seed_employee_if_absent(
    session: Session,
    *,
    employee_id: int,
    name: str,
    email: str,
    role: str,
    manager_id: int | None,
    active: bool = True,
) -> bool:
    """Insert a demo employee if the ID does not already exist."""
    statement = (
        insert(Employee)
        .values(
            id=employee_id,
            name=name,
            email=email.strip().lower(),
            role=role,
            manager_id=manager_id,
            active=active,
        )
        .on_conflict_do_nothing(index_elements=[Employee.id])
        .returning(Employee.id)
    )
    return session.execute(statement).scalar_one_or_none() is not None
