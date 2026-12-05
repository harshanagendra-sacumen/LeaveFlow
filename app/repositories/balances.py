"""Annual balance repository queries and guarded debits."""

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.models import Balance


def get_balance(
    session: Session,
    employee_id: int,
    leave_type_id: int,
    year: int,
) -> Balance | None:
    """Fetch one balance row by composite primary key."""
    return session.get(Balance, (employee_id, leave_type_id, year))


def list_balances_for_employee_year(
    session: Session,
    employee_id: int,
    year: int,
) -> list[Balance]:
    """List all balances for an employee in a given year."""
    statement = (
        select(Balance)
        .where(Balance.employee_id == employee_id, Balance.year == year)
        .order_by(Balance.leave_type_id.asc())
    )
    return list(session.scalars(statement))


def ensure_balance(
    session: Session,
    *,
    employee_id: int,
    leave_type_id: int,
    year: int,
    allowance: int,
) -> bool:
    """Initialize an annual balance if absent, preserving existing balances."""
    statement = (
        insert(Balance)
        .values(
            employee_id=employee_id,
            leave_type_id=leave_type_id,
            year=year,
            allowance=allowance,
            remaining=allowance,
        )
        .on_conflict_do_nothing(
            index_elements=[
                Balance.employee_id,
                Balance.leave_type_id,
                Balance.year,
            ]
        )
        .returning(Balance.employee_id)
    )
    return session.execute(statement).scalar_one_or_none() is not None


def try_debit(
    session: Session,
    employee_id: int,
    type_id: int,
    year: int,
    days: int,
) -> int | None:
    """Atomically debit remaining days if sufficient balance exists."""
    if days <= 0:
        raise ValueError("A leave debit requires a positive number of days")
    statement = (
        update(Balance)
        .where(
            Balance.employee_id == employee_id,
            Balance.leave_type_id == type_id,
            Balance.year == year,
            Balance.remaining >= days,
        )
        .values(remaining=Balance.remaining - days)
        .returning(Balance.remaining)
    )
    return session.execute(statement).scalar_one_or_none()
