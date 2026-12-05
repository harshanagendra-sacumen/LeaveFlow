"""Operator CLI commands for LeaveFlow demo seeding and maintenance."""

import argparse
from datetime import date
import os
import sys

from sqlalchemy.orm import Session

from app.auth import generate_token
from app.db.session import build_engine, build_session_factory
from app.repositories.balances import ensure_balance
from app.repositories.employees import (
    get_employee_by_id,
    insert_api_token,
    seed_employee_if_absent,
)
from app.repositories.requests import (
    seed_holiday_if_absent,
    seed_leave_type_if_absent,
)

DEMO_EMPLOYEES = (
    (10, "Sam", "sam@leaveflow.example", "manager", None),
    (20, "Lee", "lee@leaveflow.example", "manager", None),
    (30, "Kim", "kim@leaveflow.example", "hr", None),
    (11, "Mira", "mira@leaveflow.example", "employee", 10),
    (21, "Dev", "dev@leaveflow.example", "employee", 20),
)

DEMO_LEAVE_TYPES = (
    ("annual", "Annual Leave", 5),
    ("sick", "Sick Leave", 5),
    ("casual", "Casual Leave", 5),
)

DEMO_HOLIDAY_DAY = date(2027, 1, 18)
DEMO_HOLIDAY_LABEL = "Founders Day"
DEMO_YEAR = 2027
MIRA_EMPLOYEE_ID = 11
MIRA_ANNUAL_ALLOWANCE = 5


def seed_demo(session: Session) -> dict[str, int]:
    """Idempotently seed demo employees, leave types, holiday, and Mira's balance."""
    employees_inserted = 0
    for employee_id, name, email, role, manager_id in DEMO_EMPLOYEES:
        if seed_employee_if_absent(
            session,
            employee_id=employee_id,
            name=name,
            email=email,
            role=role,
            manager_id=manager_id,
        ):
            employees_inserted += 1

    annual_type_id: int | None = None
    for code, name, allowance in DEMO_LEAVE_TYPES:
        leave_type = seed_leave_type_if_absent(
            session,
            code=code,
            name=name,
            yearly_allowance=allowance,
        )
        if code == "annual":
            annual_type_id = leave_type.id

    if annual_type_id is None:
        raise RuntimeError("Annual leave type was not seeded")

    holidays_inserted = int(
        seed_holiday_if_absent(
            session,
            day=DEMO_HOLIDAY_DAY,
            label=DEMO_HOLIDAY_LABEL,
        )
    )
    balances_inserted = int(
        ensure_balance(
            session,
            employee_id=MIRA_EMPLOYEE_ID,
            leave_type_id=annual_type_id,
            year=DEMO_YEAR,
            allowance=MIRA_ANNUAL_ALLOWANCE,
        )
    )
    return {
        "employees_inserted": employees_inserted,
        "holidays_inserted": holidays_inserted,
        "balances_inserted": balances_inserted,
    }


def issue_employee_token(session: Session, employee_id: int) -> str:
    """Generate and store a hashed opaque bearer token for an active employee."""
    employee = get_employee_by_id(session, employee_id)
    if employee is None:
        raise ValueError(f"Employee {employee_id} does not exist")
    if not employee.active:
        raise ValueError(f"Employee {employee_id} is inactive")
    raw_token, token_hash = generate_token()
    insert_api_token(session, employee_id=employee_id, token_hash=token_hash)
    return raw_token


def _run_seed_demo() -> int:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        print("DATABASE_URL must be set", file=sys.stderr)
        return 1

    engine = build_engine(database_url)
    try:
        session_factory = build_session_factory(engine)
        with session_factory() as session:
            with session.begin():
                summary = seed_demo(session)
        print(
            "Seed complete: "
            f"employees_inserted={summary['employees_inserted']}, "
            f"holidays_inserted={summary['holidays_inserted']}, "
            f"balances_inserted={summary['balances_inserted']}"
        )
        return 0
    finally:
        engine.dispose()


def _run_issue_token(employee_id: int) -> int:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        print("DATABASE_URL must be set", file=sys.stderr)
        return 1

    engine = build_engine(database_url)
    try:
        session_factory = build_session_factory(engine)
        with session_factory() as session:
            with session.begin():
                raw_token = issue_employee_token(session, employee_id)
        print(raw_token)
        return 0
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        engine.dispose()


def main(argv: list[str] | None = None) -> int:
    """Parse CLI arguments and dispatch operator commands."""
    parser = argparse.ArgumentParser(description="LeaveFlow operator CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser(
        "seed-demo",
        help="Seed demo employees, leave types, holiday, and Mira's annual balance",
    )
    issue_parser = subparsers.add_parser(
        "issue-token",
        help="Issue an opaque bearer token for an active employee",
    )
    issue_parser.add_argument(
        "--employee-id",
        type=int,
        required=True,
        help="Target active employee ID",
    )

    args = parser.parse_args(argv)
    if args.command == "seed-demo":
        return _run_seed_demo()
    if args.command == "issue-token":
        return _run_issue_token(args.employee_id)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
