"""Phase 2 PostgreSQL integration tests: migrations, grants, seed, constraints."""

from datetime import UTC, date, datetime
import os
from pathlib import Path
import subprocess
import sys

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import Session, sessionmaker

from app.admin import seed_demo
from app.db.models import Balance, Employee, Holiday, LeaveRequest, LeaveType
from app.main import create_app
from app.repositories.balances import get_balance, try_debit
from app.repositories.employees import get_employee_by_id
from app.repositories.requests import get_leave_type_by_code


def _sqlstate(exc: IntegrityError) -> str | None:
    return getattr(exc.orig, "sqlstate", None)


def _constraint_name(exc: IntegrityError) -> str | None:
    diag = getattr(exc.orig, "diag", None)
    return getattr(diag, "constraint_name", None)


def test_application_role_permissions_and_readiness(
    app_engine: Engine,
    test_database_url: str,
) -> None:
    """lf_api can probe readiness/alembic_version but cannot create tables."""
    with app_engine.connect() as conn:
        user, db_name = conn.execute(
            text("SELECT current_user, current_database()")
        ).one()
        assert (user, db_name) == ("lf_api", "leaveflow_test")
        ext_name = conn.execute(
            text("SELECT extname FROM pg_extension WHERE extname = 'btree_gist'")
        ).scalar_one()
        assert ext_name == "btree_gist"

    with pytest.raises(ProgrammingError):
        with app_engine.begin() as conn:
            conn.execute(text("CREATE TABLE public.unauthorized_tbl (id int)"))

    with TestClient(create_app(database_url=test_database_url)) as client:
        response = client.get("/health/ready")
    alembic_cfg = Config(str(Path(__file__).resolve().parent.parent / "alembic.ini"))
    expected_head = ScriptDirectory.from_config(alembic_cfg).get_current_head()
    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "alembic_version": expected_head,
    }


def test_seed_demo_and_repeat_seed_and_remigration_preserve_state(
    clean_db: None,
    app_session_factory: sessionmaker[Session],
    test_migration_url: str,
) -> None:
    """Repeat seeding and repeat alembic upgrade head preserve existing balances/decisions."""
    with app_session_factory() as session:
        with session.begin():
            first_summary = seed_demo(session)
        assert first_summary == {
            "employees_inserted": 5,
            "holidays_inserted": 1,
            "balances_inserted": 1,
        }

    with app_session_factory() as session:
        with session.begin():
            mira = get_employee_by_id(session, 11)
            sam = get_employee_by_id(session, 10)
            lee = get_employee_by_id(session, 20)
            dev = get_employee_by_id(session, 21)
            kim = get_employee_by_id(session, 30)
            assert mira is not None and mira.name == "Mira" and mira.manager_id == 10
            assert sam is not None and sam.name == "Sam" and sam.role == "manager"
            assert lee is not None and lee.name == "Lee" and lee.role == "manager"
            assert dev is not None and dev.name == "Dev" and dev.manager_id == 20
            assert kim is not None and kim.name == "Kim" and kim.role == "hr"

            annual = get_leave_type_by_code(session, "annual")
            sick = get_leave_type_by_code(session, "sick")
            casual = get_leave_type_by_code(session, "casual")
            assert annual is not None and annual.yearly_allowance == 5
            assert sick is not None
            assert casual is not None

            holiday = session.get(Holiday, date(2027, 1, 18))
            assert holiday is not None

            balance = get_balance(session, 11, annual.id, 2027)
            assert balance is not None
            assert balance.allowance == 5
            assert balance.remaining == 5

            # Record a real approved decision and debit Mira's remaining balance to 3.
            new_remaining = try_debit(session, 11, annual.id, 2027, 2)
            assert new_remaining == 3
            approved_req = LeaveRequest(
                employee_id=11,
                leave_type_id=annual.id,
                start_date=date(2027, 1, 15),
                end_date=date(2027, 1, 19),
                status="APPROVED",
                acted_by=10,
                acted_at=datetime(2027, 1, 10, 9, 0, tzinfo=UTC),
            )
            session.add(approved_req)
            session.flush()
            req_id = approved_req.id

    # Repeat seed-demo must be a no-op for existing balances and decisions.
    with app_session_factory() as session:
        with session.begin():
            second_summary = seed_demo(session)
        assert second_summary == {
            "employees_inserted": 0,
            "holidays_inserted": 0,
            "balances_inserted": 0,
        }

    # Repeat Alembic upgrade head against the test DB must preserve data.
    env = os.environ.copy()
    env["MIGRATION_DATABASE_URL"] = test_migration_url
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr

    with app_session_factory() as session:
        balance_after = get_balance(session, 11, annual.id, 2027)
        req_after = session.get(LeaveRequest, req_id)
        assert balance_after is not None and balance_after.remaining == 3
        assert req_after is not None and req_after.status == "APPROVED"


def test_role_self_manager_email_and_allowance_constraints(
    clean_db: None,
    app_session_factory: sessionmaker[Session],
) -> None:
    """PostgreSQL CHECK and UNIQUE constraints reject invalid employees and types."""
    with app_session_factory() as session:
        with session.begin():
            seed_demo(session)

    # Invalid role
    with app_session_factory() as session:
        with pytest.raises(IntegrityError):
            with session.begin():
                session.add(
                    Employee(
                        name="BadRole",
                        email="badrole@leaveflow.example",
                        role="admin",
                    )
                )

    # Self-manager
    with app_session_factory() as session:
        with pytest.raises(IntegrityError):
            with session.begin():
                session.add(
                    Employee(
                        id=99,
                        name="SelfMgr",
                        email="selfmgr@leaveflow.example",
                        role="manager",
                        manager_id=99,
                    )
                )

    # Non-normalized email
    with app_session_factory() as session:
        with pytest.raises(IntegrityError):
            with session.begin():
                session.add(
                    Employee(
                        name="UpperEmail",
                        email="Upper@leaveflow.example",
                        role="employee",
                    )
                )

    # Negative leave-type allowance
    with app_session_factory() as session:
        with pytest.raises(IntegrityError):
            with session.begin():
                session.add(
                    LeaveType(
                        code="neg",
                        name="Negative",
                        yearly_allowance=-1,
                    )
                )


def test_request_status_dates_balance_and_fk_constraints(
    clean_db: None,
    app_session_factory: sessionmaker[Session],
) -> None:
    """Leave request dates, actor/time, FK, and balance bounds are enforced by DB."""
    with app_session_factory() as session:
        with session.begin():
            seed_demo(session)
        annual = get_leave_type_by_code(session, "annual")
        assert annual is not None

    # Reversed dates
    with app_session_factory() as session:
        with pytest.raises(IntegrityError):
            with session.begin():
                session.add(
                    LeaveRequest(
                        employee_id=11,
                        leave_type_id=annual.id,
                        start_date=date(2027, 2, 10),
                        end_date=date(2027, 2, 8),
                    )
                )

    # APPROVED without acted_by/acted_at
    with app_session_factory() as session:
        with pytest.raises(IntegrityError):
            with session.begin():
                session.add(
                    LeaveRequest(
                        employee_id=11,
                        leave_type_id=annual.id,
                        start_date=date(2027, 2, 10),
                        end_date=date(2027, 2, 11),
                        status="APPROVED",
                    )
                )

    # PENDING with acted_by set
    with app_session_factory() as session:
        with pytest.raises(IntegrityError):
            with session.begin():
                session.add(
                    LeaveRequest(
                        employee_id=11,
                        leave_type_id=annual.id,
                        start_date=date(2027, 2, 10),
                        end_date=date(2027, 2, 11),
                        status="PENDING",
                        acted_by=10,
                        acted_at=datetime(2027, 2, 1, 9, 0, tzinfo=UTC),
                    )
                )

    # Foreign key violation
    with app_session_factory() as session:
        with pytest.raises(IntegrityError):
            with session.begin():
                session.add(
                    LeaveRequest(
                        employee_id=9999,
                        leave_type_id=annual.id,
                        start_date=date(2027, 2, 10),
                        end_date=date(2027, 2, 11),
                    )
                )

    # Balance bounds and guarded try_debit
    with app_session_factory() as session:
        with pytest.raises(IntegrityError):
            with session.begin():
                session.add(
                    Balance(
                        employee_id=21,
                        leave_type_id=annual.id,
                        year=2027,
                        allowance=5,
                        remaining=6,
                    )
                )

    with app_session_factory() as session:
        with session.begin():
            assert try_debit(session, 11, annual.id, 2027, 6) is None
            bal = get_balance(session, 11, annual.id, 2027)
            assert bal is not None and bal.remaining == 5


def test_partial_exclusion_constraint_inclusive_and_terminal_release(
    clean_db: None,
    app_session_factory: sessionmaker[Session],
) -> None:
    """ex_leave_requests_active_dates blocks inclusive active overlaps across types."""
    with app_session_factory() as session:
        with session.begin():
            seed_demo(session)
            annual = get_leave_type_by_code(session, "annual")
            sick = get_leave_type_by_code(session, "sick")
            assert annual is not None and sick is not None
            req = LeaveRequest(
                employee_id=11,
                leave_type_id=annual.id,
                start_date=date(2027, 3, 1),
                end_date=date(2027, 3, 5),
                status="PENDING",
            )
            session.add(req)
            session.flush()
            req_id = req.id

    # Endpoint-touching overlap on a DIFFERENT leave type fails with 23P01.
    with app_session_factory() as session:
        with pytest.raises(IntegrityError) as exc_info:
            with session.begin():
                session.add(
                    LeaveRequest(
                        employee_id=11,
                        leave_type_id=sick.id,
                        start_date=date(2027, 3, 5),
                        end_date=date(2027, 3, 7),
                        status="PENDING",
                    )
                )
        assert _sqlstate(exc_info.value) == "23P01"
        assert _constraint_name(exc_info.value) == "ex_leave_requests_active_dates"

    # Another employee on the same dates succeeds.
    with app_session_factory() as session:
        with session.begin():
            session.add(
                LeaveRequest(
                    employee_id=21,
                    leave_type_id=annual.id,
                    start_date=date(2027, 3, 1),
                    end_date=date(2027, 3, 5),
                    status="PENDING",
                )
            )

    # Rejecting the original request releases the interval for Mira.
    with app_session_factory() as session:
        with session.begin():
            existing = session.get(LeaveRequest, req_id)
            assert existing is not None
            existing.status = "REJECTED"
            existing.acted_by = 10
            existing.acted_at = datetime(2027, 2, 20, 10, 0, tzinfo=UTC)

        with session.begin():
            replacement = LeaveRequest(
                employee_id=11,
                leave_type_id=sick.id,
                start_date=date(2027, 3, 1),
                end_date=date(2027, 3, 5),
                status="PENDING",
            )
            session.add(replacement)
            session.flush()
            assert replacement.status == "PENDING"
