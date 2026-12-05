"""Phase 5 tests: HR AI agent auth/reauth, directory, reports, admin writes, and conditional decisions."""

from collections.abc import Iterator
from datetime import date

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.admin import issue_employee_token, seed_demo
from app.agents.providers.scripted import ScriptedAgentProvider
from app.main import create_app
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
    """Seed demo users and leave types and issue bearer tokens."""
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


def test_h01_hr_auth_reauthentication_and_revoked_role(
    clean_db: None,
    test_database_url: str,
    app_session_factory: sessionmaker[Session],
) -> None:
    """H01: Unauthenticated or revoked HR cannot open, resume, or invoke model calls with HR records."""
    with app_session_factory() as session:
        with session.begin():
            seed_demo(session)
            tokens = {
                "kim": issue_employee_token(session, 30),
                "mira": issue_employee_token(session, 11),
                "sam": issue_employee_token(session, 10),
            }
            # Seed a second HR user so we can test deactivating/revoking Kim via valid HR
            hr2 = client_emp_id = 30
            del client_emp_id

    kim_h = _auth(tokens["kim"])
    mira_h = _auth(tokens["mira"])
    sam_h = _auth(tokens["sam"])

    class _SpyProvider(ScriptedAgentProvider):
        def __init__(self) -> None:
            self.calls = 0

        def propose(self, **kwargs):  # type: ignore[no-untyped-def]
            self.calls += 1
            return super().propose(**kwargs)

    spy = _SpyProvider()
    application = create_app(
        database_url=test_database_url,
        today_provider=lambda: date(2027, 1, 10),
        agent_provider=spy,
        require_confirmation=True,
    )
    with TestClient(application) as client:
        # Unauthenticated requests fail 401 with zero provider calls
        assert client.post("/v1/agent/conversations", json={"workspace": "hr"}).status_code == 401
        assert spy.calls == 0

        # Non-HR roles get 403 opening HR workspace
        assert client.post("/v1/agent/conversations", json={"workspace": "hr"}, headers=mira_h).status_code == 403
        assert client.post("/v1/agent/conversations", json={"workspace": "hr"}, headers=sam_h).status_code == 403
        assert spy.calls == 0

        # Valid HR opens conversation (defaults to 'hr') and proposes holiday creation
        convo = client.post("/v1/agent/conversations", json={}, headers=kim_h)
        assert convo.status_code == 201
        assert convo.json()["workspace"] == "hr"
        convo_id = convo.json()["conversation_id"]

        prep = client.post(
            f"/v1/agent/conversations/{convo_id}/messages",
            json={"message": "Add holiday 2027-03-19 Spring Founders Holiday", "client_turn_id": "hr1"},
            headers=kim_h,
        ).json()
        assert prep["kind"] == "needs_confirmation"
        action_id = prep["action"]["action_id"]
        calls_before_revoke = spy.calls

        # Revoke Kim's HR role in DB (demote to employee)
        # Create second HR user directly via API while Kim still has HR role? Better: demote via Kim first or DB:
        # Create admin2 first? Actually we already demoted after opening -> update via owner/SQL or create admin2 first.
        admin2 = client.post(
            "/v1/employees",
            json={"name": "HR2", "email": "hr2@leaveflow.example", "role": "hr"},
            headers=kim_h,
        )
        assert admin2.status_code == 201
        with app_session_factory() as session:
            with session.begin():
                hr2_token = issue_employee_token(session, int(admin2.json()["id"]))
        hr2_h = _auth(hr2_token)

        # Demote Kim to employee
        assert client.patch("/v1/employees/30", json={"role": "employee"}, headers=hr2_h).status_code == 200

        # Next turn in Kim's HR conversation is denied without calling the model provider
        denied_turn = client.post(
            f"/v1/agent/conversations/{convo_id}/messages",
            json={"message": "List all managers", "client_turn_id": "hr2"},
            headers=kim_h,
        )
        assert denied_turn.status_code == 200
        assert denied_turn.json()["kind"] == "denied"
        assert spy.calls == calls_before_revoke

        # Confirming the previously created HR action also fails (expired/role changed)
        rc = client.post(f"/v1/agent/actions/{action_id}/confirm", json={}, headers=kim_h)
        assert rc.status_code == 403
        assert rc.json()["code"] == "ROLE_CHANGED"

        # Deactivate Kim -> 401 on any agent route
        assert client.delete("/v1/employees/30", headers=hr2_h).status_code == 204
        assert client.get(f"/v1/agent/conversations/{convo_id}", headers=kim_h).status_code == 401


def test_h02_h03_directory_capabilities_and_conditional_decisions(
    client: TestClient,
    seeded: dict[str, object],
    app_session_factory: sessionmaker[Session],
) -> None:
    """H02/H03: Directory filters & unsupported fields disclosed honestly; HR approves ONLY when direct manager."""
    tokens = seeded["tokens"]
    assert isinstance(tokens, dict)
    kim_h = _auth(tokens["kim"])
    mira_h = _auth(tokens["mira"])
    annual_id = int(seeded["annual_id"])  # type: ignore[arg-type]

    # Create a direct report for Kim (30) named Ana
    ana_id = client.post(
        "/v1/employees",
        json={"name": "Ana", "email": "ana@leaveflow.example", "role": "employee", "manager_id": 30},
        headers=kim_h,
    ).json()["id"]
    with app_session_factory() as session:
        with session.begin():
            ana_token = issue_employee_token(session, int(ana_id))
    ana_h = _auth(ana_token)

    r_mira = client.post(
        "/v1/leave-requests",
        json={"leave_type_id": annual_id, "start_date": "2027-01-15", "end_date": "2027-01-19"},
        headers=mira_h,
    ).json()["id"]
    r_ana = client.post(
        "/v1/leave-requests",
        json={"leave_type_id": annual_id, "start_date": "2027-02-01", "end_date": "2027-02-02"},
        headers=ana_h,
    ).json()["id"]

    convo_id = client.post("/v1/agent/conversations", json={}, headers=kim_h).json()["conversation_id"]

    # H02: List all managers
    mgrs = client.post(
        f"/v1/agent/conversations/{convo_id}/messages",
        json={"message": "List all managers", "client_turn_id": "d1"},
        headers=kim_h,
    ).json()
    assert mgrs["kind"] == "answer"
    assert "Sam" in mgrs["message"] and "Lee" in mgrs["message"]

    # H02: EMP001 unsupported external_code
    emp_code = client.post(
        f"/v1/agent/conversations/{convo_id}/messages",
        json={"message": "Find EMP001 and show their balances for 2027", "client_turn_id": "d2"},
        headers=kim_h,
    ).json()
    assert emp_code["kind"] == "answer"
    assert "external_code" in emp_code["message"]

    # H02: Department query discloses limitation while still filtering by manager Sam
    dept = client.post(
        f"/v1/agent/conversations/{convo_id}/messages",
        json={"message": "Show Engineering employees reporting to Sam", "client_turn_id": "d3"},
        headers=kim_h,
    ).json()
    assert dept["kind"] == "answer"
    assert "department" in dept["message"].lower()
    assert "Mira" in dept["message"]

    # H03: Baseline HR denied when trying to approve Mira's request (manager is Sam, not Kim)
    deny_mira = client.post(
        f"/v1/agent/conversations/{convo_id}/messages",
        json={"message": f"Approve request #{r_mira}", "client_turn_id": "dec1"},
        headers=kim_h,
    ).json()
    assert deny_mira["kind"] == "denied"
    assert deny_mira["action"] is None
    assert client.get(f"/v1/leave-requests/{r_mira}", headers=kim_h).json()["status"] == "PENDING"

    # H03: HR CAN approve Ana's request because Kim (30) IS Ana's direct manager
    app_ana = client.post(
        f"/v1/agent/conversations/{convo_id}/messages",
        json={"message": f"Approve request #{r_ana}", "client_turn_id": "dec2"},
        headers=kim_h,
    ).json()
    assert app_ana["kind"] == "needs_confirmation"
    c_ana = client.post(
        f"/v1/agent/actions/{app_ana['action']['action_id']}/confirm",
        json={},
        headers=kim_h,
    ).json()
    assert c_ana["status"] == "succeeded"
    assert c_ana["receipt"]["status"] == "APPROVED"
    assert c_ana["receipt"]["acted_by"] == 30


def test_h04_admin_writes_balances_statuses_and_partial_org_report(
    clean_db: None,
    test_database_url: str,
    app_session_factory: sessionmaker[Session],
) -> None:
    """H04: HR admin writes (holiday/retire), org balances, rejected/cancelled queries, accurate report totals, and partial scan disclosure."""
    with app_session_factory() as session:
        with session.begin():
            seed_demo(session)
            annual = get_leave_type_by_code(session, "annual")
            casual = get_leave_type_by_code(session, "casual")
            assert annual is not None and casual is not None
            annual_id = annual.id
            casual_id = casual.id
            tokens = {
                "kim": issue_employee_token(session, 30),
                "sam": issue_employee_token(session, 10),
                "lee": issue_employee_token(session, 20),
                "mira": issue_employee_token(session, 11),
                "dev": issue_employee_token(session, 21),
            }

    kim_h = _auth(tokens["kim"])
    sam_h = _auth(tokens["sam"])
    lee_h = _auth(tokens["lee"])
    mira_h = _auth(tokens["mira"])
    dev_h = _auth(tokens["dev"])

    application = create_app(
        database_url=test_database_url,
        today_provider=lambda: date(2027, 1, 15),
        require_confirmation=True,
    )
    with TestClient(application) as client:
        convo_id = client.post("/v1/agent/conversations", json={}, headers=kim_h).json()["conversation_id"]

        # HR admin write 1: Add holiday via confirmation
        h_prev = client.post(
            f"/v1/agent/conversations/{convo_id}/messages",
            json={"message": "Add holiday 2027-03-19 Spring Founders Holiday", "client_turn_id": "hw1"},
            headers=kim_h,
        ).json()
        assert h_prev["kind"] == "needs_confirmation"
        h_conf = client.post(
            f"/v1/agent/actions/{h_prev['action']['action_id']}/confirm",
            json={},
            headers=kim_h,
        ).json()
        assert h_conf["status"] == "succeeded"
        assert any(h["day"] == "2027-03-19" for h in client.get("/v1/holidays", headers=kim_h).json())

        # HR admin write 2: Retire sick leave via confirmation
        lt_prev = client.post(
            f"/v1/agent/conversations/{convo_id}/messages",
            json={"message": "Retire sick leave", "client_turn_id": "ltw1"},
            headers=kim_h,
        ).json()
        assert lt_prev["kind"] == "needs_confirmation"
        assert client.post(
            f"/v1/agent/actions/{lt_prev['action']['action_id']}/confirm",
            json={},
            headers=kim_h,
        ).json()["receipt"]["active"] is False

        # Seed requests covering APPROVED, REJECTED, CANCELLED, and PENDING in January 2027
        # 1. Mira approved on 2027-01-15..2027-01-19 (workdays: Jan 15, 19 = 2 days; also on approved leave 'today' 2027-01-15)
        r1 = client.post(
            "/v1/leave-requests",
            json={"leave_type_id": annual_id, "start_date": "2027-01-15", "end_date": "2027-01-19"},
            headers=mira_h,
        ).json()["id"]
        assert client.post(f"/v1/leave-requests/{r1}/approve", headers=sam_h).status_code == 200

        # 2. Mira rejected on 2027-01-21..2027-01-22
        r2 = client.post(
            "/v1/leave-requests",
            json={"leave_type_id": casual_id, "start_date": "2027-01-21", "end_date": "2027-01-22"},
            headers=mira_h,
        ).json()["id"]
        assert client.post(f"/v1/leave-requests/{r2}/reject", headers=sam_h).status_code == 200

        # 3. Dev cancelled on 2027-01-25..2027-01-25
        r3 = client.post(
            "/v1/leave-requests",
            json={"leave_type_id": annual_id, "start_date": "2027-01-25", "end_date": "2027-01-25"},
            headers=dev_h,
        ).json()["id"]
        assert client.post(f"/v1/leave-requests/{r3}/cancel", headers=dev_h).status_code == 200

        # 4. Dev approved cross-month 2027-01-29..2027-02-02 (Jan: 29 = 1d; Feb: 1, 2 = 2d)
        r4 = client.post(
            "/v1/leave-requests",
            json={"leave_type_id": annual_id, "start_date": "2027-01-29", "end_date": "2027-02-02"},
            headers=dev_h,
        ).json()["id"]
        assert client.post(f"/v1/leave-requests/{r4}/approve", headers=lee_h).status_code == 200

        # Query rejected, cancelled, and today's absences
        rej_q = client.post(
            f"/v1/agent/conversations/{convo_id}/messages",
            json={"message": "Show rejected leave this month", "client_turn_id": "q1"},
            headers=kim_h,
        ).json()
        assert rej_q["kind"] == "answer" and f"#{r2}" in rej_q["message"]

        can_q = client.post(
            f"/v1/agent/conversations/{convo_id}/messages",
            json={"message": "Show cancelled requests", "client_turn_id": "q2"},
            headers=kim_h,
        ).json()
        assert can_q["kind"] == "answer" and f"#{r3}" in can_q["message"]

        today_q = client.post(
            f"/v1/agent/conversations/{convo_id}/messages",
            json={"message": "List everyone on approved leave today", "client_turn_id": "q3"},
            headers=kim_h,
        ).json()
        assert today_q["kind"] == "answer" and "Mira" in today_q["message"]

        # List org balances for 2027 (5 employees -> full non-partial coverage)
        bals = client.post(
            f"/v1/agent/conversations/{convo_id}/messages",
            json={"message": "List org balances for 2027", "client_turn_id": "q4"},
            headers=kim_h,
        ).json()
        assert bals["kind"] == "answer"
        assert "Mira (#11): annual: 3 of 5 remaining" in bals["message"]
        assert "Dev (#21): annual: 2 of 5 remaining" in bals["message"]

        # Complete January 2027 org report: 4 distinct requests; Approved workdays in Jan = 2 (r1) + 1 (r4) = 3!
        rep_full = client.post(
            f"/v1/agent/conversations/{convo_id}/messages",
            json={"message": "Generate a January 2027 leave report by status and type", "client_turn_id": "rep_full"},
            headers=kim_h,
        ).json()
        assert rep_full["kind"] == "answer"
        assert "PARTIAL REPORT" not in rep_full["message"]
        assert "4 distinct request(s)" in rep_full["message"]
        assert "Approved: 2, Rejected: 1, Cancelled: 1" in rep_full["message"]
        assert "Approved chargeable working days in window: 3" in rep_full["message"]

        # Force partial report by limiting scan to 1 page of 2 items across 4 requests -> MUST disclose PARTIAL REPORT
        application.state.agent_max_scan_pages = 1
        application.state.agent_scan_page_size = 2
        rep_partial = client.post(
            f"/v1/agent/conversations/{convo_id}/messages",
            json={"message": "Generate a January 2027 leave report by status and type", "client_turn_id": "rep_partial"},
            headers=kim_h,
        ).json()
        assert rep_partial["kind"] == "answer"
        assert "PARTIAL REPORT" in rep_partial["message"]
        assert "2 distinct request(s)" in rep_partial["message"]
