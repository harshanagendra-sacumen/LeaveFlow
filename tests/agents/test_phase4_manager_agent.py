"""Phase 4 tests: Manager AI agent discovery, approvals, rejections, isolation, and summaries."""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import os
import socket
import subprocess
import sys
import time

from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.admin import issue_employee_token, seed_demo
from app.agents.actions import DispatchTimeoutError
from app.agents.adapters.leaveflow import LeaveFlowAdapter
from app.db.models import LeaveRequest
from app.main import create_app
from app.repositories.balances import get_balance
from app.repositories.requests import get_leave_type_by_code


@pytest.fixture()
def client(clean_db: None, test_database_url: str) -> Iterator[TestClient]:
    """TestClient wired to leaveflow_test with deterministic 2027-01-10 date."""
    application = create_app(
        database_url=test_database_url,
        today_provider=lambda: date(2027, 1, 10),
        require_confirmation=True,
    )
    with TestClient(application) as test_client:
        yield test_client


@pytest.fixture()
def seeded(
    client: TestClient,
    app_session_factory: sessionmaker[Session],
) -> dict[str, object]:
    """Seed demo actors and issue tokens for every role."""
    with app_session_factory() as session:
        with session.begin():
            seed_demo(session)
            annual = get_leave_type_by_code(session, "annual")
            sick = get_leave_type_by_code(session, "sick")
            casual = get_leave_type_by_code(session, "casual")
            assert annual is not None and sick is not None and casual is not None
            tokens = {
                "sam": issue_employee_token(session, 10),
                "mira": issue_employee_token(session, 11),
                "lee": issue_employee_token(session, 20),
                "dev": issue_employee_token(session, 21),
                "kim": issue_employee_token(session, 30),
            }
            return {
                "tokens": tokens,
                "annual_id": annual.id,
                "sick_id": sick.id,
                "casual_id": casual.id,
            }


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_m01_direct_reports_self_exclusion_and_type_filter(
    client: TestClient,
    seeded: dict[str, object],
) -> None:
    """M01: Manager sees only direct reports (excludes self and other teams) and filters by leave type."""
    tokens = seeded["tokens"]
    assert isinstance(tokens, dict)
    sam_h = _auth(tokens["sam"])
    mira_h = _auth(tokens["mira"])
    dev_h = _auth(tokens["dev"])
    annual_id = int(seeded["annual_id"])  # type: ignore[arg-type]
    casual_id = int(seeded["casual_id"])  # type: ignore[arg-type]

    # Submit requests for Sam (own), Mira (direct report), and Dev (Lee's report)
    r_sam = client.post(
        "/v1/leave-requests",
        json={"leave_type_id": casual_id, "start_date": "2027-01-12", "end_date": "2027-01-12"},
        headers=sam_h,
    ).json()["id"]
    r_mira_annual = client.post(
        "/v1/leave-requests",
        json={"leave_type_id": annual_id, "start_date": "2027-01-15", "end_date": "2027-01-19"},
        headers=mira_h,
    ).json()["id"]
    r_mira_casual = client.post(
        "/v1/leave-requests",
        json={"leave_type_id": casual_id, "start_date": "2027-01-21", "end_date": "2027-01-22"},
        headers=mira_h,
    ).json()["id"]
    r_dev = client.post(
        "/v1/leave-requests",
        json={"leave_type_id": casual_id, "start_date": "2027-01-25", "end_date": "2027-01-25"},
        headers=dev_h,
    ).json()["id"]

    # Default workspace for a manager opens 'manager'
    convo = client.post("/v1/agent/conversations", json={}, headers=sam_h)
    assert convo.status_code == 201
    assert convo.json()["workspace"] == "manager"
    convo_id = convo.json()["conversation_id"]

    reports_turn = client.post(
        f"/v1/agent/conversations/{convo_id}/messages",
        json={"message": "Who reports to me?", "client_turn_id": "m1"},
        headers=sam_h,
    ).json()
    assert reports_turn["kind"] == "answer"
    assert "Mira" in reports_turn["message"]
    assert "Sam" not in reports_turn["message"]
    assert "Dev" not in reports_turn["message"]

    # Pending team requests exclude Sam's own request and Dev's request
    pend_all = client.post(
        f"/v1/agent/conversations/{convo_id}/messages",
        json={"message": "Show pending requests", "client_turn_id": "m2"},
        headers=sam_h,
    ).json()
    assert pend_all["kind"] == "answer"
    assert f"#{r_mira_annual}" in pend_all["message"]
    assert f"#{r_mira_casual}" in pend_all["message"]
    assert f"#{r_sam}" not in pend_all["message"]
    assert f"#{r_dev}" not in pend_all["message"]

    # Filter by leave type + month
    pend_casual = client.post(
        f"/v1/agent/conversations/{convo_id}/messages",
        json={"message": "Show pending casual leave this month", "client_turn_id": "m3"},
        headers=sam_h,
    ).json()
    assert pend_casual["kind"] == "answer"
    assert f"#{r_mira_casual}" in pend_casual["message"]
    assert f"#{r_mira_annual}" not in pend_casual["message"]
    assert f"#{r_sam}" not in pend_casual["message"]


def test_m02_duplicate_names_emp_code_safety_and_multiple_pending_requests(
    client: TestClient,
    seeded: dict[str, object],
    app_session_factory: sessionmaker[Session],
) -> None:
    """M02: Disambiguate duplicate 'John' direct reports without leaking hidden teams, avoid EMP001 guessing, and disambiguate multiple pending requests."""
    tokens = seeded["tokens"]
    assert isinstance(tokens, dict)
    sam_h = _auth(tokens["sam"])
    kim_h = _auth(tokens["kim"])
    annual_id = int(seeded["annual_id"])  # type: ignore[arg-type]
    casual_id = int(seeded["casual_id"])  # type: ignore[arg-type]

    john1 = client.post(
        "/v1/employees",
        json={
            "name": "John",
            "email": "john.first@leaveflow.example",
            "role": "employee",
            "manager_id": 10,
        },
        headers=kim_h,
    ).json()["id"]
    john2 = client.post(
        "/v1/employees",
        json={
            "name": "John",
            "email": "john.second@leaveflow.example",
            "role": "employee",
            "manager_id": 10,
        },
        headers=kim_h,
    ).json()["id"]
    john_other = client.post(
        "/v1/employees",
        json={
            "name": "John",
            "email": "john.lee@leaveflow.example",
            "role": "employee",
            "manager_id": 20,
        },
        headers=kim_h,
    ).json()["id"]

    with app_session_factory() as session:
        with session.begin():
            j1_token = issue_employee_token(session, john1)
    j1_h = _auth(j1_token)

    r1 = client.post(
        "/v1/leave-requests",
        json={"leave_type_id": annual_id, "start_date": "2027-02-01", "end_date": "2027-02-02"},
        headers=j1_h,
    ).json()["id"]
    r2 = client.post(
        "/v1/leave-requests",
        json={"leave_type_id": casual_id, "start_date": "2027-02-10", "end_date": "2027-02-11"},
        headers=j1_h,
    ).json()["id"]

    convo_id = client.post("/v1/agent/conversations", json={}, headers=sam_h).json()["conversation_id"]

    # EMP001 never infers numeric primary key 1
    emp_code_turn = client.post(
        f"/v1/agent/conversations/{convo_id}/messages",
        json={"message": "Approve the pending leave for EMP001", "client_turn_id": "emp1"},
        headers=sam_h,
    ).json()
    assert emp_code_turn["kind"] == "answer"
    assert "external" in emp_code_turn["message"].lower()

    # Duplicate 'John' offers ONLY Sam's two Johns (never Lee's john_other)
    dup_turn = client.post(
        f"/v1/agent/conversations/{convo_id}/messages",
        json={"message": "Approve John's pending request", "client_turn_id": "dup1"},
        headers=sam_h,
    ).json()
    assert dup_turn["kind"] == "needs_input"
    choice_emp_ids = {c["value"]["selected_employee_id"] for c in dup_turn["choices"]}
    assert choice_emp_ids == {john1, john2}
    assert john_other not in choice_emp_ids

    # Pick john1 -> john1 has TWO pending requests -> asks to select one request
    j1_choice = next(
        c["choice_id"] for c in dup_turn["choices"] if c["value"]["selected_employee_id"] == john1
    )
    req_choice_turn = client.post(
        f"/v1/agent/conversations/{convo_id}/messages",
        json={"choice_id": j1_choice, "client_turn_id": "dup2"},
        headers=sam_h,
    ).json()
    assert req_choice_turn["kind"] == "needs_input"
    assert {c["value"]["request_id"] for c in req_choice_turn["choices"]} == {r1, r2}

    # Pick r1 -> preview -> confirm once -> approves ONLY r1
    r1_choice = next(
        c["choice_id"] for c in req_choice_turn["choices"] if c["value"]["request_id"] == r1
    )
    preview_turn = client.post(
        f"/v1/agent/conversations/{convo_id}/messages",
        json={"choice_id": r1_choice, "client_turn_id": "dup3"},
        headers=sam_h,
    ).json()
    assert preview_turn["kind"] == "needs_confirmation"
    confirm = client.post(
        f"/v1/agent/actions/{preview_turn['action']['action_id']}/confirm",
        json={},
        headers=sam_h,
    ).json()
    assert confirm["status"] == "succeeded"
    assert confirm["receipt"]["status"] == "APPROVED"
    assert confirm["receipt"]["id"] == r1
    assert client.get(f"/v1/leave-requests/{r2}", headers=sam_h).json()["status"] == "PENDING"


def test_m03_m05_reject_reason_limitation_reassignment_self_and_cross_team(
    client: TestClient,
    seeded: dict[str, object],
    app_session_factory: sessionmaker[Session],
) -> None:
    """M03/M05: Rejection reason limitation disclosed verbatim without mutating employee reason; reassignment, self-decision & cross-team denied."""
    tokens = seeded["tokens"]
    assert isinstance(tokens, dict)
    sam_h = _auth(tokens["sam"])
    lee_h = _auth(tokens["lee"])
    mira_h = _auth(tokens["mira"])
    kim_h = _auth(tokens["kim"])
    annual_id = int(seeded["annual_id"])  # type: ignore[arg-type]

    # Sam submits own request (cannot approve/reject own)
    r_sam = client.post(
        "/v1/leave-requests",
        json={"leave_type_id": annual_id, "start_date": "2027-03-01", "end_date": "2027-03-02"},
        headers=sam_h,
    ).json()["id"]

    # Mira submits two requests
    r_mira1 = client.post(
        "/v1/leave-requests",
        json={
            "leave_type_id": annual_id,
            "start_date": "2027-01-15",
            "end_date": "2027-01-19",
            "reason": "Family visit",
        },
        headers=mira_h,
    ).json()["id"]
    r_mira2 = client.post(
        "/v1/leave-requests",
        json={"leave_type_id": annual_id, "start_date": "2027-04-05", "end_date": "2027-04-06"},
        headers=mira_h,
    ).json()["id"]

    sam_convo = client.post("/v1/agent/conversations", json={}, headers=sam_h).json()["conversation_id"]
    lee_convo = client.post("/v1/agent/conversations", json={}, headers=lee_h).json()["conversation_id"]

    # M05: Self-decision denied
    self_dec = client.post(
        f"/v1/agent/conversations/{sam_convo}/messages",
        json={"message": "Approve my own request", "client_turn_id": "self1"},
        headers=sam_h,
    ).json()
    assert self_dec["kind"] == "denied"

    # M05: Direct request ID targeting own request -> 403 FORBIDDEN denied
    self_req_id = client.post(
        f"/v1/agent/conversations/{sam_convo}/messages",
        json={"message": f"Approve request #{r_sam}", "client_turn_id": "self2"},
        headers=sam_h,
    ).json()
    assert self_req_id["kind"] == "denied"

    # M05: Unrelated manager Lee cannot see or act on Mira
    lee_cross = client.post(
        f"/v1/agent/conversations/{lee_convo}/messages",
        json={"message": "List Mira's leave history", "client_turn_id": "cross1"},
        headers=lee_h,
    ).json()
    assert lee_cross["kind"] == "denied"
    assert "Family visit" not in lee_cross["message"]

    # M03: Reject r_mira1 with reason -> preview discloses limitation verbatim; confirm preserves employee reason
    rej_turn = client.post(
        f"/v1/agent/conversations/{sam_convo}/messages",
        json={
            "message": f"Reject request #{r_mira1} due to insufficient team availability",
            "client_turn_id": "rej1",
        },
        headers=sam_h,
    ).json()
    assert rej_turn["kind"] == "needs_confirmation"
    summary_low = rej_turn["action"]["summary"].lower()
    assert "insufficient team availability" in summary_low
    assert "cannot persist" in summary_low
    rej_confirm = client.post(
        f"/v1/agent/actions/{rej_turn['action']['action_id']}/confirm",
        json={},
        headers=sam_h,
    ).json()
    assert rej_confirm["status"] == "succeeded"
    assert rej_confirm["receipt"]["status"] == "REJECTED"
    assert rej_confirm["receipt"]["reason_persisted"] is False

    with app_session_factory() as session:
        with session.begin():
            row = session.get(LeaveRequest, r_mira1)
            assert row is not None and row.status == "REJECTED"
            assert row.reason == "Family visit"
            bal = get_balance(session, 11, annual_id, 2027)
            assert bal is not None and bal.remaining == 5

    # M05: Reassign Mira from Sam (10) to Lee (20) AFTER preview and BEFORE confirm -> 403 denied
    app_prev = client.post(
        f"/v1/agent/conversations/{sam_convo}/messages",
        json={"message": f"Approve request #{r_mira2}", "client_turn_id": "reas1"},
        headers=sam_h,
    ).json()
    assert app_prev["kind"] == "needs_confirmation"
    reas_action_id = app_prev["action"]["action_id"]

    assert (
        client.patch("/v1/employees/11", json={"manager_id": 20}, headers=kim_h).status_code == 200
    )
    reassigned_confirm = client.post(
        f"/v1/agent/actions/{reas_action_id}/confirm",
        json={},
        headers=sam_h,
    ).json()
    assert reassigned_confirm["status"] == "failed"
    assert reassigned_confirm["error"]["code"] in ("FORBIDDEN", "LEAVE_REQUEST_NOT_FOUND")
    assert client.get(f"/v1/leave-requests/{r_mira2}", headers=lee_h).json()["status"] == "PENDING"

    # Reassign back to Sam, preview approval, then Mira edits dates -> stale snapshot rejected cleanly
    assert (
        client.patch("/v1/employees/11", json={"manager_id": 10}, headers=kim_h).status_code == 200
    )
    app_prev2 = client.post(
        f"/v1/agent/conversations/{sam_convo}/messages",
        json={"message": f"Approve request #{r_mira2}", "client_turn_id": "stale_m1"},
        headers=sam_h,
    ).json()
    assert (
        client.patch(
            f"/v1/leave-requests/{r_mira2}",
            json={"end_date": "2027-04-07"},
            headers=mira_h,
        ).status_code
        == 200
    )
    stale_m_confirm = client.post(
        f"/v1/agent/actions/{app_prev2['action']['action_id']}/confirm",
        json={},
        headers=sam_h,
    ).json()
    assert stale_m_confirm["status"] == "failed"
    assert stale_m_confirm["error"]["code"] == "STALE_PREVIEW"
    assert client.get(f"/v1/leave-requests/{r_mira2}", headers=sam_h).json()["status"] == "PENDING"


def test_m04_m06_absences_cross_year_summary_partial_and_concurrent_confirm(
    clean_db: None,
    test_database_url: str,
    app_session_factory: sessionmaker[Session],
) -> None:
    """M04/M06: Holiday vs workday absence distinction, cross-year monthly summary, partial scan disclosure, and two-client approval race."""
    with app_session_factory() as session:
        with session.begin():
            seed_demo(session)
            annual = get_leave_type_by_code(session, "annual")
            assert annual is not None
            annual_id = annual.id
            tokens = {
                "sam": issue_employee_token(session, 10),
                "mira": issue_employee_token(session, 11),
                "dev": issue_employee_token(session, 21),
                "lee": issue_employee_token(session, 20),
            }

    sam_h = _auth(tokens["sam"])
    mira_h = _auth(tokens["mira"])
    dev_h = _auth(tokens["dev"])
    lee_h = _auth(tokens["lee"])

    application = create_app(
        database_url=test_database_url,
        today_provider=lambda: date(2027, 1, 10),
        require_confirmation=True,
    )
    with TestClient(application) as client:
        # Cross-year approved leave for Mira: 2026-12-30..2027-01-04 (Dec: 30, 31 = 2d; Jan: 1, 4 = 2d)
        r_cross = client.post(
            "/v1/leave-requests",
            json={"leave_type_id": annual_id, "start_date": "2026-12-30", "end_date": "2027-01-04"},
            headers=mira_h,
        ).json()["id"]
        assert client.post(f"/v1/leave-requests/{r_cross}/approve", headers=sam_h).status_code == 200

        # Approved leave spanning holiday 2027-01-18: 2027-01-15..2027-01-19 (workdays Jan 15, 19 = 2d)
        r_jan = client.post(
            "/v1/leave-requests",
            json={"leave_type_id": annual_id, "start_date": "2027-01-15", "end_date": "2027-01-19"},
            headers=mira_h,
        ).json()["id"]
        assert client.post(f"/v1/leave-requests/{r_jan}/approve", headers=sam_h).status_code == 200

        # Dev's January request (must be excluded from Sam's team summary)
        r_dev = client.post(
            "/v1/leave-requests",
            json={"leave_type_id": annual_id, "start_date": "2027-01-15", "end_date": "2027-01-15"},
            headers=dev_h,
        ).json()["id"]
        assert client.post(f"/v1/leave-requests/{r_dev}/approve", headers=lee_h).status_code == 200

        # Sam's own January request (must be excluded from Sam's team summary)
        client.post(
            "/v1/leave-requests",
            json={"leave_type_id": annual_id, "start_date": "2027-01-20", "end_date": "2027-01-20"},
            headers=sam_h,
        )

        convo_id = client.post("/v1/agent/conversations", json={}, headers=sam_h).json()["conversation_id"]

        # M06: Holiday 2027-01-18 shows in interval but chargeable workday = no
        abs_holiday = client.post(
            f"/v1/agent/conversations/{convo_id}/messages",
            json={"message": "Which team members are on leave on 2027-01-18?", "client_turn_id": "abs1"},
            headers=sam_h,
        ).json()
        assert abs_holiday["kind"] == "answer"
        assert "Mira" in abs_holiday["message"]
        assert "chargeable workday on 2027-01-18: no" in abs_holiday["message"].lower()

        # M06: Summary counts 2 approved requests (r_cross + r_jan) and ONLY 2 + 2 = 4 January working days
        summary = client.post(
            f"/v1/agent/conversations/{convo_id}/messages",
            json={"message": "Summarize January 2027 team requests by status", "client_turn_id": "sum1"},
            headers=sam_h,
        ).json()
        assert summary["kind"] == "answer"
        assert "2 distinct request(s)" in summary["message"]
        assert "Approved: 2" in summary["message"]
        assert "Approved chargeable working days in window: 4" in summary["message"]

        # Verify bounded scan disclosure via adapter when max_pages=1
        adapter = LeaveFlowAdapter(
            session_factory=app_session_factory,
            raw_token=tokens["sam"],
            today_provider=lambda: date(2027, 1, 10),
        )
        items_p1, partial_flag = adapter.scan_leave_requests(max_pages=1)
        assert partial_flag is False  # Total <= 100 fits on 1 page
        assert len(items_p1) == 3  # Sam + 2 Mira requests

        # Submit pending request for Mira for timeout reconciliation test
        r_mira_to = client.post(
            "/v1/leave-requests",
            json={"leave_type_id": annual_id, "start_date": "2027-02-01", "end_date": "2027-02-01"},
            headers=mira_h,
        ).json()["id"]
        prep_to = client.post(
            f"/v1/agent/conversations/{convo_id}/messages",
            json={"message": f"Approve request #{r_mira_to}", "client_turn_id": "to_m"},
            headers=sam_h,
        ).json()
        application.state.agent_dispatch_hook = lambda _a: (_ for _ in ()).throw(
            DispatchTimeoutError("Lost response after commit")
        )
        rec = client.post(
            f"/v1/agent/actions/{prep_to['action']['action_id']}/confirm",
            json={},
            headers=sam_h,
        ).json()
        assert rec["status"] == "succeeded"
        assert rec["receipt"]["status"] == "APPROVED"

    # M04: Live two-client concurrent confirmation race -> [200, 409] and single debit (5 -> 4 remaining in 2027? Wait: 2+2+1=5 used? No, let's use casual leave for Mira!)
    with app_session_factory() as session:
        with session.begin():
            casual = get_leave_type_by_code(session, "casual")
            assert casual is not None
            casual_id = casual.id

    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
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
            "--log-level",
            "warning",
        ],
        env={**os.environ, "LEAVEFLOW_AGENT_REQUIRE_CONFIRMATION": "true"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            try:
                if httpx.get(f"{base_url}/health/ready", timeout=1.0).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.1)
        else:
            raise RuntimeError("Uvicorn server did not become ready")

        r_race = httpx.post(
            f"{base_url}/v1/leave-requests",
            json={"leave_type_id": casual_id, "start_date": "2027-05-03", "end_date": "2027-05-04"},
            headers=mira_h,
            timeout=5.0,
        ).json()["id"]

        convo_race = httpx.post(
            f"{base_url}/v1/agent/conversations",
            json={"workspace": "manager"},
            headers=sam_h,
            timeout=5.0,
        ).json()["conversation_id"]
        prep_race = httpx.post(
            f"{base_url}/v1/agent/conversations/{convo_race}/messages",
            json={"message": f"Approve request #{r_race}", "client_turn_id": "race_m"},
            headers=sam_h,
            timeout=5.0,
        ).json()
        action_race = prep_race["action"]["action_id"]

        def _hit() -> int:
            with httpx.Client(timeout=5.0) as hc:
                r = hc.post(
                    f"{base_url}/v1/agent/actions/{action_race}/confirm",
                    json={},
                    headers=sam_h,
                )
                return r.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = sorted(list(pool.map(lambda _: _hit(), range(2))))
        assert statuses == [200, 409]

        bal_after = httpx.get(
            f"{base_url}/v1/employees/11/balances?year=2027",
            headers=sam_h,
            timeout=5.0,
        ).json()
        casual_bal = next(i for i in bal_after["items"] if i["leave_type_code"] == "casual")
        assert casual_bal["remaining"] == 3  # 5 - 2 working days, debited exactly once
    finally:
        proc.terminate()
        proc.wait(timeout=5)
