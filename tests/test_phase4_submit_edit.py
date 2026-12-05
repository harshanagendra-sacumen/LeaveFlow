"""Phase 4 tests: working-date rules, leave submission, edits, and concurrency."""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
import threading

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from app.admin import issue_employee_token, seed_demo
from app.calendar_rules import (
    compute_workdays,
    current_org_date,
    group_workdays_by_year,
)
from app.db.models import LeaveRequest, RequestWorkday
from app.db.session import build_engine, build_session_factory
from app.errors import LeaveFlowError
import app.leave_service as leave_service
from app.main import create_app
from app.repositories.balances import get_balance
from app.repositories.requests import (
    get_leave_type_by_code,
    list_workdays_for_request,
)
from app.schemas import LeaveRequestCreateRequest


@pytest.fixture()
def client(clean_db: None, test_database_url: str) -> Iterator[TestClient]:
    """TestClient wired to leaveflow_test with deterministic pre-cutoff today."""
    application = create_app(
        database_url=test_database_url,
        today_provider=lambda: date(2027, 1, 10),
    )
    with TestClient(application) as test_client:
        yield test_client


@pytest.fixture()
def seeded(
    client: TestClient,
    app_session_factory: sessionmaker[Session],
) -> dict[str, object]:
    """Seed demo data and return tokens and annual/sick type IDs."""
    with app_session_factory() as session:
        with session.begin():
            seed_demo(session)
            annual = get_leave_type_by_code(session, "annual")
            sick = get_leave_type_by_code(session, "sick")
            assert annual is not None and sick is not None
            tokens = {
                "mira": issue_employee_token(session, 11),
                "sam": issue_employee_token(session, 10),
                "kim": issue_employee_token(session, 30),
                "dev": issue_employee_token(session, 21),
            }
            return {
                "tokens": tokens,
                "annual_id": annual.id,
                "sick_id": sick.id,
            }


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_pure_calendar_rules_and_timezone_boundaries() -> None:
    """Mira's 15-19 Jan 2027 example, boundaries, year grouping, and IST cutoff."""
    # Friday 15th, Sat 16th, Sun 17th, Mon 18th (holiday), Tue 19th -> Fri + Tue only.
    days = compute_workdays(
        date(2027, 1, 15),
        date(2027, 1, 19),
        holidays=[date(2027, 1, 18)],
    )
    assert days == [date(2027, 1, 15), date(2027, 1, 19)]
    assert group_workdays_by_year(days) == {2027: 2}

    # Same-day weekday succeeds.
    assert compute_workdays(date(2027, 1, 15), date(2027, 1, 15)) == [date(2027, 1, 15)]

    # Reversed dates and zero-chargeable-day intervals fail with 422.
    with pytest.raises(LeaveFlowError) as rev_err:
        compute_workdays(date(2027, 1, 19), date(2027, 1, 15))
    assert rev_err.value.status_code == 422
    assert rev_err.value.code == "INVALID_DATE_RANGE"

    with pytest.raises(LeaveFlowError) as zero_err:
        compute_workdays(
            date(2027, 1, 16),
            date(2027, 1, 18),
            holidays=[date(2027, 1, 18)],
        )
    assert zero_err.value.status_code == 422
    assert zero_err.value.code == "ZERO_CHARGEABLE_DAYS"

    # Cross-year grouping: Thu 30 Dec 2027, Fri 31 Dec 2027, Sat/Sun, Mon 3 Jan 2028.
    cross_year = compute_workdays(date(2027, 12, 30), date(2028, 1, 3))
    assert group_workdays_by_year(cross_year) == {2027: 2, 2028: 1}

    # Asia/Kolkata is UTC+05:30 -> 18:29:59Z is Jan 14, 18:30:00Z is Jan 15.
    assert (
        current_org_date(
            datetime(2027, 1, 14, 18, 29, 59, tzinfo=UTC),
            timezone_name="Asia/Kolkata",
        )
        == date(2027, 1, 14)
    )
    assert (
        current_org_date(
            datetime(2027, 1, 14, 18, 30, 0, tzinfo=UTC),
            timezone_name="Asia/Kolkata",
        )
        == date(2027, 1, 15)
    )


def test_submit_mira_example_validation_overlaps_and_insufficient_balance(
    client: TestClient,
    seeded: dict[str, object],
    app_session_factory: sessionmaker[Session],
) -> None:
    """Mira's 15-19 Jan 2027 request saves 2 workdays, stays PENDING, and deducts 0."""
    tokens = seeded["tokens"]
    assert isinstance(tokens, dict)
    mira_headers = _auth(tokens["mira"])
    annual_id = seeded["annual_id"]
    sick_id = seeded["sick_id"]
    assert isinstance(annual_id, int) and isinstance(sick_id, int)

    # 1. Valid submission for Mira: 15-19 Jan 2027 -> 2 workdays, 5 remaining.
    resp = client.post(
        "/v1/leave-requests",
        json={
            "leave_type_id": annual_id,
            "start_date": "2027-01-15",
            "end_date": "2027-01-19",
            "reason": "Family trip",
        },
        headers=mira_headers,
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["status"] == "PENDING"
    assert body["chargeable_days"] == 2
    assert body["work_dates"] == ["2027-01-15", "2027-01-19"]
    req_id = body["id"]

    with app_session_factory() as session:
        with session.begin():
            req = session.get(LeaveRequest, req_id)
            assert req is not None and req.status == "PENDING"
            assert list_workdays_for_request(session, req_id) == [
                date(2027, 1, 15),
                date(2027, 1, 19),
            ]
            bal = get_balance(session, 11, annual_id, 2027)
            assert bal is not None and bal.remaining == 5

    # 2. Reversed dates and zero-day interval -> 422.
    assert (
        client.post(
            "/v1/leave-requests",
            json={
                "leave_type_id": annual_id,
                "start_date": "2027-02-05",
                "end_date": "2027-02-01",
            },
            headers=mira_headers,
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/v1/leave-requests",
            json={
                "leave_type_id": annual_id,
                "start_date": "2027-01-16",
                "end_date": "2027-01-18",
            },
            headers=mira_headers,
        ).status_code
        == 422
    )

    # 3. Endpoint-touching overlap across DIFFERENT leave types -> 409 OVERLAPPING_LEAVE.
    overlap_resp = client.post(
        "/v1/leave-requests",
        json={
            "leave_type_id": sick_id,
            "start_date": "2027-01-19",
            "end_date": "2027-01-20",
        },
        headers=mira_headers,
    )
    assert overlap_resp.status_code == 409
    assert overlap_resp.json()["code"] == "OVERLAPPING_LEAVE"

    # 4. Excessive request (6 working days against 5 remaining) -> 409 INSUFFICIENT_BALANCE.
    #    Mon Feb 1 .. Mon Feb 8 = 6 weekdays.
    excess_resp = client.post(
        "/v1/leave-requests",
        json={
            "leave_type_id": annual_id,
            "start_date": "2027-02-01",
            "end_date": "2027-02-08",
        },
        headers=mira_headers,
    )
    assert excess_resp.status_code == 409
    assert excess_resp.json()["code"] == "INSUFFICIENT_BALANCE"

    with app_session_factory() as session:
        with session.begin():
            all_reqs = list(
                session.scalars(
                    select(LeaveRequest).where(LeaveRequest.employee_id == 11)
                )
            )
            assert [r.id for r in all_reqs] == [req_id]
            bal = get_balance(session, 11, annual_id, 2027)
            assert bal is not None and bal.remaining == 5


def test_edit_pending_request_reason_dates_and_invalid_edit_preservation(
    client: TestClient,
    seeded: dict[str, object],
    app_session_factory: sessionmaker[Session],
    test_database_url: str,
) -> None:
    """Reason-only edits preserve workdays; date edits refresh; failed edits roll back."""
    tokens = seeded["tokens"]
    assert isinstance(tokens, dict)
    mira_headers = _auth(tokens["mira"])
    sam_headers = _auth(tokens["sam"])
    kim_headers = _auth(tokens["kim"])
    annual_id = seeded["annual_id"]
    sick_id = seeded["sick_id"]
    assert isinstance(annual_id, int) and isinstance(sick_id, int)

    # Create two pending requests for Mira:
    # A: 15-19 Jan 2027 (2 days)
    # B: 10-11 Feb 2027 (2 days)
    req_a = client.post(
        "/v1/leave-requests",
        json={
            "leave_type_id": annual_id,
            "start_date": "2027-01-15",
            "end_date": "2027-01-19",
            "reason": "Initial reason",
        },
        headers=mira_headers,
    ).json()
    req_b = client.post(
        "/v1/leave-requests",
        json={
            "leave_type_id": sick_id,
            "start_date": "2027-02-10",
            "end_date": "2027-02-11",
        },
        headers=mira_headers,
    ).json()
    req_a_id = req_a["id"]
    req_b_id = req_b["id"]

    # Add a holiday on 2027-01-19 AFTER submission, then perform a reason-only edit.
    # Saved workdays on req_a MUST be preserved (still includes 2027-01-19).
    assert (
        client.post(
            "/v1/holidays",
            json={"day": "2027-01-19", "label": "Special Holiday"},
            headers=kim_headers,
        ).status_code
        == 201
    )
    reason_edit = client.patch(
        f"/v1/leave-requests/{req_a_id}",
        json={"reason": "Updated reason only"},
        headers=mira_headers,
    )
    assert reason_edit.status_code == 200
    assert reason_edit.json()["reason"] == "Updated reason only"
    assert reason_edit.json()["work_dates"] == ["2027-01-15", "2027-01-19"]

    # Non-owner edit -> 403.
    assert (
        client.patch(
            f"/v1/leave-requests/{req_a_id}",
            json={"reason": "Manager hijack"},
            headers=sam_headers,
        ).status_code
        == 403
    )

    # Invalid edit that overlaps req_b -> 409, original row and workdays preserved.
    bad_overlap = client.patch(
        f"/v1/leave-requests/{req_a_id}",
        json={"start_date": "2027-02-09", "end_date": "2027-02-10"},
        headers=mira_headers,
    )
    assert bad_overlap.status_code == 409
    assert bad_overlap.json()["code"] == "OVERLAPPING_LEAVE"

    # Invalid edit exceeding remaining balance (6 days) -> 409, original preserved.
    bad_balance = client.patch(
        f"/v1/leave-requests/{req_a_id}",
        json={"start_date": "2027-03-01", "end_date": "2027-03-08"},
        headers=mira_headers,
    )
    assert bad_balance.status_code == 409
    assert bad_balance.json()["code"] == "INSUFFICIENT_BALANCE"

    with app_session_factory() as session:
        with session.begin():
            persisted = session.get(LeaveRequest, req_a_id)
            assert persisted is not None
            assert persisted.start_date == date(2027, 1, 15)
            assert persisted.end_date == date(2027, 1, 19)
            assert persisted.reason == "Updated reason only"
            assert list_workdays_for_request(session, req_a_id) == [
                date(2027, 1, 15),
                date(2027, 1, 19),
            ]

    # Permitted date edit on req_b (overlaps its own prior dates, extends by 1 day).
    good_edit = client.patch(
        f"/v1/leave-requests/{req_b_id}",
        json={"start_date": "2027-02-10", "end_date": "2027-02-12"},
        headers=mira_headers,
    )
    assert good_edit.status_code == 200
    assert good_edit.json()["chargeable_days"] == 3
    assert good_edit.json()["work_dates"] == [
        "2027-02-10",
        "2027-02-11",
        "2027-02-12",
    ]

    # Edit on or after original start_date (cutoff = 2027-01-15 in APP_TIMEZONE) -> 409.
    cutoff_app = create_app(
        database_url=test_database_url,
        today_provider=lambda: date(2027, 1, 15),
    )
    with TestClient(cutoff_app) as cutoff_client:
        late_edit = cutoff_client.patch(
            f"/v1/leave-requests/{req_a_id}",
            json={"reason": "Too late"},
            headers=mira_headers,
        )
        assert late_edit.status_code == 409
        assert late_edit.json()["code"] == "EDIT_WINDOW_CLOSED"


def test_concurrent_overlapping_inserts_via_separate_connections(
    clean_db: None,
    test_database_url: str,
    app_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two concurrent submissions passing pre-check serialize on ex_leave_requests_active_dates."""
    with app_session_factory() as session:
        with session.begin():
            seed_demo(session)
            annual = get_leave_type_by_code(session, "annual")
            sick = get_leave_type_by_code(session, "sick")
            assert annual is not None and sick is not None
            mira_token = issue_employee_token(session, 11)
            annual_id = annual.id
            sick_id = sick.id

    barrier = threading.Barrier(2, timeout=10)
    orig_find = leave_service.find_overlapping_active_request

    def synchronized_find(
        session: Session,
        *,
        employee_id: int,
        start_date: date,
        end_date: date,
        exclude_request_id: int | None = None,
    ) -> LeaveRequest | None:
        result = orig_find(
            session,
            employee_id=employee_id,
            start_date=start_date,
            end_date=end_date,
            exclude_request_id=exclude_request_id,
        )
        barrier.wait()
        return result

    monkeypatch.setattr(
        leave_service,
        "find_overlapping_active_request",
        synchronized_find,
    )

    def worker(leave_type_id: int, start: date, end: date) -> int:
        engine = build_engine(test_database_url)
        factory = build_session_factory(engine)
        try:
            with factory() as session:
                try:
                    leave_service.submit_leave_request(
                        session,
                        mira_token,
                        LeaveRequestCreateRequest(
                            leave_type_id=leave_type_id,
                            start_date=start,
                            end_date=end,
                        ),
                    )
                    return 201
                except LeaveFlowError as exc:
                    return exc.status_code
        finally:
            engine.dispose()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(worker, annual_id, date(2027, 4, 1), date(2027, 4, 2))
        f2 = pool.submit(worker, sick_id, date(2027, 4, 2), date(2027, 4, 5))
        statuses = sorted([f1.result(), f2.result()])

    assert statuses == [201, 409]

    with app_session_factory() as session:
        with session.begin():
            rows = list(
                session.scalars(
                    select(LeaveRequest).where(LeaveRequest.employee_id == 11)
                )
            )
            assert len(rows) == 1
            assert rows[0].status == "PENDING"
            bal = get_balance(session, 11, annual_id, 2027)
            assert bal is not None and bal.remaining == 5


def test_deadlock_retry_reruns_transaction_and_resolves_against_committed_winner(
    clean_db: None,
    app_session_factory: sessionmaker[Session],
) -> None:
    """A 40P01 deadlock rolls back and retries cleanly against committed state."""

    class _FakeDeadlock(Exception):
        sqlstate = "40P01"

    with app_session_factory() as session:
        with session.begin():
            seed_demo(session)
            annual = get_leave_type_by_code(session, "annual")
            assert annual is not None
            annual_id = annual.id

    attempts = 0

    def flaky_op() -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise DBAPIError("UPDATE", {}, _FakeDeadlock())
        return "committed"

    with app_session_factory() as session:
        result = leave_service._run_write_transaction(session, flaky_op)
        assert result == "committed"
        assert attempts == 2

    def always_deadlocks() -> str:
        raise DBAPIError("UPDATE", {}, _FakeDeadlock())

    with app_session_factory() as session:
        with pytest.raises(LeaveFlowError) as exhausted:
            leave_service._run_write_transaction(
                session,
                always_deadlocks,
                max_deadlock_attempts=2,
            )
        assert exhausted.value.status_code == 503
        assert exhausted.value.code == "TRANSIENT_CONFLICT"

        # Balance remains untouched.
        with session.begin():
            bal = get_balance(session, 11, annual_id, 2027)
            assert bal is not None and bal.remaining == 5


def test_cross_year_balance_buckets_and_retired_leave_type(
    client: TestClient,
    seeded: dict[str, object],
    app_session_factory: sessionmaker[Session],
) -> None:
    """Cross-year requests check each year's balance separately; retired types fail."""
    tokens = seeded["tokens"]
    assert isinstance(tokens, dict)
    mira_headers = _auth(tokens["mira"])
    kim_headers = _auth(tokens["kim"])
    annual_id = seeded["annual_id"]
    sick_id = seeded["sick_id"]
    assert isinstance(annual_id, int) and isinstance(sick_id, int)

    # Cross-year request: 2027-12-30..2028-01-03 -> 2 days in 2027, 1 day in 2028.
    cross = client.post(
        "/v1/leave-requests",
        json={
            "leave_type_id": annual_id,
            "start_date": "2027-12-30",
            "end_date": "2028-01-03",
        },
        headers=mira_headers,
    )
    assert cross.status_code == 201
    assert cross.json()["chargeable_days"] == 3
    assert cross.json()["work_dates"] == [
        "2027-12-30",
        "2027-12-31",
        "2028-01-03",
    ]

    with app_session_factory() as session:
        with session.begin():
            b27 = get_balance(session, 11, annual_id, 2027)
            b28 = get_balance(session, 11, annual_id, 2028)
            assert b27 is not None and b27.remaining == 5
            assert b28 is not None and b28.remaining == 5

    # Retire sick leave type and verify new submission is rejected with 422.
    assert (
        client.delete(f"/v1/leave-types/{sick_id}", headers=kim_headers).status_code
        == 204
    )
    retired_submit = client.post(
        "/v1/leave-requests",
        json={
            "leave_type_id": sick_id,
            "start_date": "2027-05-03",
            "end_date": "2027-05-03",
        },
        headers=mira_headers,
    )
    assert retired_submit.status_code == 422
    assert retired_submit.json()["code"] == "RETIRED_LEAVE_TYPE"
