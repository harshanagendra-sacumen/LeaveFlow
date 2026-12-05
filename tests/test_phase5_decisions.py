"""Phase 5 tests: workflow decisions, DELETE cancellation, and HTTP/DB races."""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import os
import socket
import subprocess
import sys
import threading
import time

from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.admin import issue_employee_token, seed_demo
from app.db.models import LeaveRequest
from app.main import create_app
from app.repositories.balances import get_balance
from app.repositories.requests import get_leave_type_by_code


@pytest.fixture()
def client(clean_db: None, test_database_url: str) -> Iterator[TestClient]:
    """TestClient wired to leaveflow_test with pre-start local date."""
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
    """Seed demo data and issue tokens for all demo roles."""
    with app_session_factory() as session:
        with session.begin():
            seed_demo(session)
            annual = get_leave_type_by_code(session, "annual")
            assert annual is not None
            tokens = {
                "sam": issue_employee_token(session, 10),
                "mira": issue_employee_token(session, 11),
                "lee": issue_employee_token(session, 20),
                "dev": issue_employee_token(session, 21),
                "kim": issue_employee_token(session, 30),
            }
            return {"tokens": tokens, "annual_id": annual.id}


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture()
def live_server_url(clean_db: None, test_database_url: str) -> Iterator[str]:
    """Start a real Uvicorn process against leaveflow_test for multi-client HTTP races."""
    port = _free_port()
    env = os.environ.copy()
    env["DATABASE_URL"] = test_database_url
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            try:
                resp = httpx.get(f"{base_url}/health/ready", timeout=1.0)
                if resp.status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.1)
        else:
            raise RuntimeError("Uvicorn test server failed to become ready")
        yield base_url
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def test_authorization_approval_debit_and_terminal_transitions(
    client: TestClient,
    seeded: dict[str, object],
    app_session_factory: sessionmaker[Session],
) -> None:
    """Only direct manager approves/rejects; terminal states reject all transitions."""
    tokens = seeded["tokens"]
    assert isinstance(tokens, dict)
    annual_id = seeded["annual_id"]
    assert isinstance(annual_id, int)

    mira_h = _auth(tokens["mira"])
    sam_h = _auth(tokens["sam"])
    lee_h = _auth(tokens["lee"])
    kim_h = _auth(tokens["kim"])

    # Mira submits 15-19 Jan 2027 (2 chargeable days).
    req_resp = client.post(
        "/v1/leave-requests",
        json={
            "leave_type_id": annual_id,
            "start_date": "2027-01-15",
            "end_date": "2027-01-19",
        },
        headers=mira_h,
    )
    assert req_resp.status_code == 201
    req_id = req_resp.json()["id"]

    # Unauthorized actors receive 403 without changing status or balance.
    for headers in (mira_h, lee_h, kim_h):
        assert (
            client.post(f"/v1/leave-requests/{req_id}/approve", headers=headers).status_code
            == 403
        )
        assert (
            client.post(f"/v1/leave-requests/{req_id}/reject", headers=headers).status_code
            == 403
        )
    for headers in (sam_h, kim_h, lee_h):
        assert (
            client.post(f"/v1/leave-requests/{req_id}/cancel", headers=headers).status_code
            == 403
        )
        assert (
            client.delete(f"/v1/leave-requests/{req_id}", headers=headers).status_code
            == 403
        )

    # Direct manager Sam approves -> 200 APPROVED, balance 5 -> 3.
    approve = client.post(f"/v1/leave-requests/{req_id}/approve", headers=sam_h)
    assert approve.status_code == 200
    body = approve.json()
    assert body["status"] == "APPROVED"
    assert body["acted_by"] == 10
    assert body["acted_at"] is not None
    assert body["chargeable_days"] == 2

    with app_session_factory() as session:
        with session.begin():
            bal = get_balance(session, 11, annual_id, 2027)
            assert bal is not None and bal.remaining == 3

    # Every transition out of APPROVED fails with 409.
    assert client.post(f"/v1/leave-requests/{req_id}/approve", headers=sam_h).status_code == 409
    assert client.post(f"/v1/leave-requests/{req_id}/reject", headers=sam_h).status_code == 409
    assert client.post(f"/v1/leave-requests/{req_id}/cancel", headers=mira_h).status_code == 409
    assert client.delete(f"/v1/leave-requests/{req_id}", headers=mira_h).status_code == 409


def test_reject_cancel_delete_cutoff_and_terminal_states(
    client: TestClient,
    seeded: dict[str, object],
    app_session_factory: sessionmaker[Session],
    test_database_url: str,
) -> None:
    """Reject and cancel/DELETE make no debit, release dates, and honor cutoff."""
    tokens = seeded["tokens"]
    assert isinstance(tokens, dict)
    annual_id = seeded["annual_id"]
    assert isinstance(annual_id, int)

    mira_h = _auth(tokens["mira"])
    sam_h = _auth(tokens["sam"])

    # 1. Reject without debit, then check terminal transitions and date release.
    r1 = client.post(
        "/v1/leave-requests",
        json={
            "leave_type_id": annual_id,
            "start_date": "2027-02-01",
            "end_date": "2027-02-02",
        },
        headers=mira_h,
    ).json()["id"]
    rej = client.post(f"/v1/leave-requests/{r1}/reject", headers=sam_h)
    assert rej.status_code == 200
    assert rej.json()["status"] == "REJECTED"
    assert client.post(f"/v1/leave-requests/{r1}/approve", headers=sam_h).status_code == 409
    assert client.post(f"/v1/leave-requests/{r1}/reject", headers=sam_h).status_code == 409
    assert client.post(f"/v1/leave-requests/{r1}/cancel", headers=mira_h).status_code == 409
    assert client.delete(f"/v1/leave-requests/{r1}", headers=mira_h).status_code == 409

    # 2. Resubmit same dates, cancel via POST .../cancel without debit.
    r2 = client.post(
        "/v1/leave-requests",
        json={
            "leave_type_id": annual_id,
            "start_date": "2027-02-01",
            "end_date": "2027-02-02",
        },
        headers=mira_h,
    ).json()["id"]
    can = client.post(f"/v1/leave-requests/{r2}/cancel", headers=mira_h)
    assert can.status_code == 200
    assert can.json()["status"] == "CANCELLED"
    assert client.post(f"/v1/leave-requests/{r2}/approve", headers=sam_h).status_code == 409
    assert client.post(f"/v1/leave-requests/{r2}/reject", headers=sam_h).status_code == 409
    assert client.post(f"/v1/leave-requests/{r2}/cancel", headers=mira_h).status_code == 409
    assert client.delete(f"/v1/leave-requests/{r2}", headers=mira_h).status_code == 409

    # 3. Resubmit same dates, cancel via DELETE -> 204, row becomes CANCELLED.
    r3 = client.post(
        "/v1/leave-requests",
        json={
            "leave_type_id": annual_id,
            "start_date": "2027-02-01",
            "end_date": "2027-02-02",
        },
        headers=mira_h,
    ).json()["id"]
    deleted = client.delete(f"/v1/leave-requests/{r3}", headers=mira_h)
    assert deleted.status_code == 204
    assert deleted.content == b""

    with app_session_factory() as session:
        with session.begin():
            row = session.get(LeaveRequest, r3)
            assert row is not None and row.status == "CANCELLED"
            assert row.acted_by == 11 and row.acted_at is not None
            bal = get_balance(session, 11, annual_id, 2027)
            assert bal is not None and bal.remaining == 5

    # 4. Cancellation on or after local start_date is refused on both POST /cancel and DELETE.
    r4 = client.post(
        "/v1/leave-requests",
        json={
            "leave_type_id": annual_id,
            "start_date": "2027-01-15",
            "end_date": "2027-01-15",
        },
        headers=mira_h,
    ).json()["id"]
    cutoff_app = create_app(
        database_url=test_database_url,
        today_provider=lambda: date(2027, 1, 15),
    )
    with TestClient(cutoff_app) as cutoff_client:
        c_post = cutoff_client.post(f"/v1/leave-requests/{r4}/cancel", headers=mira_h)
        c_del = cutoff_client.delete(f"/v1/leave-requests/{r4}", headers=mira_h)
        assert c_post.status_code == 409
        assert c_post.json()["code"] == "CANCELLATION_WINDOW_CLOSED"
        assert c_del.status_code == 409
        assert c_del.json()["code"] == "CANCELLATION_WINDOW_CLOSED"


def test_two_independent_http_clients_race_to_approve_same_request(
    live_server_url: str,
    app_session_factory: sessionmaker[Session],
) -> None:
    """Two simultaneous HTTP approvals yield [200, 409], one APPROVED, 3 remaining."""
    with app_session_factory() as session:
        with session.begin():
            seed_demo(session)
            annual = get_leave_type_by_code(session, "annual")
            assert annual is not None
            annual_id = annual.id
            mira_token = issue_employee_token(session, 11)
            sam_token = issue_employee_token(session, 10)

    created = httpx.post(
        f"{live_server_url}/v1/leave-requests",
        json={
            "leave_type_id": annual_id,
            "start_date": "2027-01-15",
            "end_date": "2027-01-19",
        },
        headers=_auth(mira_token),
        timeout=5.0,
    )
    assert created.status_code == 201
    req_id = created.json()["id"]

    barrier = threading.Barrier(2, timeout=10)

    def approve_once() -> int:
        with httpx.Client(timeout=5.0) as http_client:
            barrier.wait()
            resp = http_client.post(
                f"{live_server_url}/v1/leave-requests/{req_id}/approve",
                headers=_auth(sam_token),
            )
            return resp.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(approve_once)
        f2 = pool.submit(approve_once)
        statuses = sorted([f1.result(), f2.result()])

    assert statuses == [200, 409]

    with app_session_factory() as session:
        with session.begin():
            rows = list(
                session.scalars(
                    select(LeaveRequest).where(LeaveRequest.id == req_id)
                )
            )
            assert len(rows) == 1
            assert rows[0].status == "APPROVED"
            bal = get_balance(session, 11, annual_id, 2027)
            assert bal is not None and bal.remaining == 3


def test_competing_requests_for_funds_and_cross_year_rollback(
    live_server_url: str,
    app_session_factory: sessionmaker[Session],
) -> None:
    """Distinct requests serialize on balance debit; cross-year failure rolls back all."""
    with app_session_factory() as session:
        with session.begin():
            seed_demo(session)
            annual = get_leave_type_by_code(session, "annual")
            assert annual is not None
            annual_id = annual.id
            mira_token = issue_employee_token(session, 11)
            sam_token = issue_employee_token(session, 10)

    # Submit two non-overlapping 3-day requests against 5 annual days.
    r_a = httpx.post(
        f"{live_server_url}/v1/leave-requests",
        json={
            "leave_type_id": annual_id,
            "start_date": "2027-03-01",
            "end_date": "2027-03-03",
        },
        headers=_auth(mira_token),
        timeout=5.0,
    )
    r_b = httpx.post(
        f"{live_server_url}/v1/leave-requests",
        json={
            "leave_type_id": annual_id,
            "start_date": "2027-03-10",
            "end_date": "2027-03-12",
        },
        headers=_auth(mira_token),
        timeout=5.0,
    )
    assert r_a.status_code == 201 and r_b.status_code == 201
    req_a_id = r_a.json()["id"]
    req_b_id = r_b.json()["id"]

    barrier = threading.Barrier(2, timeout=10)

    def approve_request(req_id: int) -> int:
        with httpx.Client(timeout=5.0) as http_client:
            barrier.wait()
            return http_client.post(
                f"{live_server_url}/v1/leave-requests/{req_id}/approve",
                headers=_auth(sam_token),
            ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        fa = pool.submit(approve_request, req_a_id)
        fb = pool.submit(approve_request, req_b_id)
        race_statuses = sorted([fa.result(), fb.result()])

    assert race_statuses == [200, 409]

    with app_session_factory() as session:
        with session.begin():
            bal = get_balance(session, 11, annual_id, 2027)
            assert bal is not None and bal.remaining == 2
            statuses = sorted(
                [
                    session.get(LeaveRequest, req_a_id).status,  # type: ignore[union-attr]
                    session.get(LeaveRequest, req_b_id).status,  # type: ignore[union-attr]
                ]
            )
            assert statuses == ["APPROVED", "PENDING"]

    # Cross-year rollback test:
    # 1. Submit cross-year request: 2027-12-30..2028-01-03 (2 days in 2027, 1 day in 2028).
    r_cross = httpx.post(
        f"{live_server_url}/v1/leave-requests",
        json={
            "leave_type_id": annual_id,
            "start_date": "2027-12-30",
            "end_date": "2028-01-03",
        },
        headers=_auth(mira_token),
        timeout=5.0,
    )
    assert r_cross.status_code == 201
    cross_id = r_cross.json()["id"]

    # 2. Submit and approve a 5-day 2028 request so 2028 remaining drops to 0.
    r_2028 = httpx.post(
        f"{live_server_url}/v1/leave-requests",
        json={
            "leave_type_id": annual_id,
            "start_date": "2028-02-07",
            "end_date": "2028-02-11",
        },
        headers=_auth(mira_token),
        timeout=5.0,
    )
    assert r_2028.status_code == 201
    assert (
        httpx.post(
            f"{live_server_url}/v1/leave-requests/{r_2028.json()['id']}/approve",
            headers=_auth(sam_token),
            timeout=5.0,
        ).status_code
        == 200
    )

    # 3. Approving cross-year request debits 2027 (2->0) then fails on 2028 (0<1),
    #    and MUST roll back 2027 to 2 as well.
    cross_approve = httpx.post(
        f"{live_server_url}/v1/leave-requests/{cross_id}/approve",
        headers=_auth(sam_token),
        timeout=5.0,
    )
    assert cross_approve.status_code == 409
    assert cross_approve.json()["code"] == "INSUFFICIENT_BALANCE"

    with app_session_factory() as session:
        with session.begin():
            b27 = get_balance(session, 11, annual_id, 2027)
            b28 = get_balance(session, 11, annual_id, 2028)
            cross_row = session.get(LeaveRequest, cross_id)
            assert b27 is not None and b27.remaining == 2
            assert b28 is not None and b28.remaining == 0
            assert cross_row is not None and cross_row.status == "PENDING"
            assert cross_row.acted_by is None and cross_row.acted_at is None
