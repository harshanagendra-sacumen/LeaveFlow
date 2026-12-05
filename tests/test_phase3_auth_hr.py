"""Phase 3 PostgreSQL API tests: token auth, /v1/me, scoped reads, HR CRUD."""

from collections.abc import Iterator
from datetime import UTC, date, datetime
import hashlib

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.admin import issue_employee_token, main as admin_main, seed_demo
from app.db.models import ApiToken, Balance, Employee, LeaveRequest, LeaveType
from app.main import create_app
from app.repositories.requests import get_leave_type_by_code


@pytest.fixture()
def client(clean_db: None, test_database_url: str) -> Iterator[TestClient]:
    """TestClient wired to the isolated lf_api test database."""
    application = create_app(database_url=test_database_url)
    with TestClient(application) as test_client:
        yield test_client


@pytest.fixture()
def seeded_tokens(
    client: TestClient,
    app_session_factory: sessionmaker[Session],
) -> dict[str, str]:
    """Seed demo actors and issue opaque bearer tokens for Sam, Mira, Lee, Dev, Kim."""
    with app_session_factory() as session:
        with session.begin():
            seed_demo(session)
            tokens = {
                "sam": issue_employee_token(session, 10),
                "mira": issue_employee_token(session, 11),
                "lee": issue_employee_token(session, 20),
                "dev": issue_employee_token(session, 21),
                "kim": issue_employee_token(session, 30),
            }
    return tokens


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_token_storage_is_digested_and_me_resolves_identities(
    client: TestClient,
    seeded_tokens: dict[str, str],
    app_session_factory: sessionmaker[Session],
) -> None:
    """api_tokens stores only SHA-256 digests and /v1/me returns DB actor identity."""
    mira_token = seeded_tokens["mira"]
    with app_session_factory() as session:
        with session.begin():
            stored = session.get(
                ApiToken,
                hashlib.sha256(mira_token.encode("utf-8")).digest(),
            )
            assert stored is not None
            assert stored.employee_id == 11
            assert stored.token_hash != mira_token.encode("utf-8")

    me_mira = client.get("/v1/me", headers=_auth_header(mira_token))
    assert me_mira.status_code == 200
    assert me_mira.json() == {
        "id": 11,
        "name": "Mira",
        "email": "mira@leaveflow.example",
        "role": "employee",
        "manager_id": 10,
        "active": True,
    }

    me_sam = client.get("/v1/me", headers=_auth_header(seeded_tokens["sam"]))
    assert me_sam.status_code == 200
    assert me_sam.json()["role"] == "manager"

    me_kim = client.get("/v1/me", headers=_auth_header(seeded_tokens["kim"]))
    assert me_kim.status_code == 200
    assert me_kim.json()["role"] == "hr"

    mgr_mira = client.get("/v1/me/manager", headers=_auth_header(mira_token))
    assert mgr_mira.status_code == 200
    assert mgr_mira.json()["id"] == 10
    assert mgr_mira.json()["name"] == "Sam"

    mgr_sam = client.get("/v1/me/manager", headers=_auth_header(seeded_tokens["sam"]))
    assert mgr_sam.status_code == 200
    assert mgr_sam.json() is None


def test_missing_invalid_and_inactive_identities_return_401(
    client: TestClient,
    seeded_tokens: dict[str, str],
) -> None:
    """Missing, invalid, and deactivated credentials all fail with 401."""
    assert client.get("/v1/me").status_code == 401
    assert client.get("/v1/me", headers={"Authorization": "Basic abc"}).status_code == 401
    assert client.get("/v1/me", headers=_auth_header("not-a-valid-token")).status_code == 401

    # Deactivate Dev via HR and verify Dev's previously issued token stops working.
    deactivate = client.delete(
        "/v1/employees/21",
        headers=_auth_header(seeded_tokens["kim"]),
    )
    assert deactivate.status_code == 204

    dev_me = client.get("/v1/me", headers=_auth_header(seeded_tokens["dev"]))
    assert dev_me.status_code == 401

    # CLI issue-token rejects missing or inactive employees.
    assert admin_main(["issue-token", "--employee-id", "99999"]) == 1
    assert admin_main(["issue-token", "--employee-id", "21"]) == 1


def test_employee_reads_are_scoped_to_caller_role(
    client: TestClient,
    seeded_tokens: dict[str, str],
) -> None:
    """Employees see self, managers see self + direct reports, HR sees all."""
    mira_list = client.get("/v1/employees", headers=_auth_header(seeded_tokens["mira"]))
    assert mira_list.status_code == 200
    assert [row["id"] for row in mira_list.json()] == [11]
    assert client.get("/v1/employees/11", headers=_auth_header(seeded_tokens["mira"])).status_code == 200
    assert client.get("/v1/employees/10", headers=_auth_header(seeded_tokens["mira"])).status_code == 404
    assert client.get("/v1/employees/21", headers=_auth_header(seeded_tokens["mira"])).status_code == 404

    sam_list = client.get("/v1/employees", headers=_auth_header(seeded_tokens["sam"]))
    assert sam_list.status_code == 200
    assert [row["id"] for row in sam_list.json()] == [10, 11]
    assert client.get("/v1/employees/11", headers=_auth_header(seeded_tokens["sam"])).status_code == 200
    assert client.get("/v1/employees/21", headers=_auth_header(seeded_tokens["sam"])).status_code == 404

    lee_list = client.get("/v1/employees", headers=_auth_header(seeded_tokens["lee"]))
    assert lee_list.status_code == 200
    assert [row["id"] for row in lee_list.json()] == [20, 21]
    assert client.get("/v1/employees/11", headers=_auth_header(seeded_tokens["lee"])).status_code == 404

    kim_list = client.get("/v1/employees", headers=_auth_header(seeded_tokens["kim"]))
    assert kim_list.status_code == 200
    assert [row["id"] for row in kim_list.json()] == [10, 11, 20, 21, 30]


def test_non_hr_users_receive_403_for_admin_writes(
    client: TestClient,
    seeded_tokens: dict[str, str],
    app_session_factory: sessionmaker[Session],
) -> None:
    """Ordinary employees and managers are forbidden from HR mutations."""
    with app_session_factory() as session:
        with session.begin():
            annual = get_leave_type_by_code(session, "annual")
            assert annual is not None
            annual_id = annual.id

    for role_key in ("mira", "sam", "lee"):
        headers = _auth_header(seeded_tokens[role_key])
        assert client.post(
            "/v1/employees",
            json={
                "name": "Blocked",
                "email": "blocked@leaveflow.example",
                "role": "employee",
            },
            headers=headers,
        ).status_code == 403
        assert client.patch(
            "/v1/employees/11",
            json={"name": "Blocked"},
            headers=headers,
        ).status_code == 403
        assert client.delete("/v1/employees/11", headers=headers).status_code == 403
        assert client.post(
            "/v1/leave-types",
            json={"code": "comp", "name": "Comp Off", "yearly_allowance": 2},
            headers=headers,
        ).status_code == 403
        assert client.patch(
            f"/v1/leave-types/{annual_id}",
            json={"yearly_allowance": 10},
            headers=headers,
        ).status_code == 403
        assert client.delete(f"/v1/leave-types/{annual_id}", headers=headers).status_code == 403
        assert client.post(
            "/v1/holidays",
            json={"day": "2027-05-01", "label": "May Day"},
            headers=headers,
        ).status_code == 403
        assert client.patch(
            "/v1/holidays/2027-01-18",
            json={"label": "Renamed"},
            headers=headers,
        ).status_code == 403
        assert client.delete("/v1/holidays/2027-01-18", headers=headers).status_code == 403


def test_hr_employee_crud_manager_validation_and_deactivation_history(
    client: TestClient,
    seeded_tokens: dict[str, str],
    app_session_factory: sessionmaker[Session],
) -> None:
    """HR manages employees, rejects invalid reporting lines, and preserves history."""
    hr_headers = _auth_header(seeded_tokens["kim"])

    # Create a new employee (generated ID >= 1000) and duplicate email check.
    created = client.post(
        "/v1/employees",
        json={
            "name": "Nora",
            "email": "  NORA@LeaveFlow.Example ",
            "role": "manager",
            "manager_id": 30,
        },
        headers=hr_headers,
    )
    assert created.status_code == 201
    nora_id = created.json()["id"]
    assert nora_id >= 1000
    assert created.json()["email"] == "nora@leaveflow.example"

    dup_email = client.post(
        "/v1/employees",
        json={
            "name": "Dup",
            "email": "nora@leaveflow.example",
            "role": "employee",
        },
        headers=hr_headers,
    )
    assert dup_email.status_code == 409
    assert dup_email.json()["code"] == "DUPLICATE_EMAIL"

    # Reject invalid manager assignments: self, unknown, employee role, inactive, cycle.
    assert client.patch(
        f"/v1/employees/{nora_id}",
        json={"manager_id": nora_id},
        headers=hr_headers,
    ).status_code == 422
    assert client.post(
        "/v1/employees",
        json={"name": "X", "email": "x@leaveflow.example", "role": "employee", "manager_id": 9999},
        headers=hr_headers,
    ).status_code == 422
    assert client.post(
        "/v1/employees",
        json={"name": "Y", "email": "y@leaveflow.example", "role": "employee", "manager_id": 11},
        headers=hr_headers,
    ).status_code == 422

    # Reporting cycle: Kim (30) -> Nora (nora_id) while Nora -> Kim (30).
    cycle = client.patch(
        "/v1/employees/30",
        json={"manager_id": nora_id},
        headers=hr_headers,
    )
    assert cycle.status_code == 422
    assert cycle.json()["code"] == "REPORTING_CYCLE"

    # Inactive manager rejection.
    assert client.delete(f"/v1/employees/{nora_id}", headers=hr_headers).status_code == 204
    assert client.post(
        "/v1/employees",
        json={"name": "Z", "email": "z@leaveflow.example", "role": "employee", "manager_id": nora_id},
        headers=hr_headers,
    ).status_code == 422

    # Historical leave requests and balances remain intact when Mira (11) is deactivated.
    with app_session_factory() as session:
        with session.begin():
            annual = get_leave_type_by_code(session, "annual")
            assert annual is not None
            req = LeaveRequest(
                employee_id=11,
                leave_type_id=annual.id,
                start_date=date(2027, 1, 15),
                end_date=date(2027, 1, 19),
                status="APPROVED",
                acted_by=10,
                acted_at=datetime(2027, 1, 10, 9, 0, tzinfo=UTC),
            )
            session.add(req)
            session.flush()
            req_id = req.id
            annual_id = annual.id

    assert client.delete("/v1/employees/11", headers=hr_headers).status_code == 204
    mira_after = client.get("/v1/employees/11", headers=hr_headers)
    assert mira_after.status_code == 200
    assert mira_after.json()["active"] is False

    with app_session_factory() as session:
        with session.begin():
            assert session.get(Employee, 11) is not None
            assert session.get(LeaveRequest, req_id) is not None
            assert session.get(Balance, (11, annual_id, 2027)) is not None


def test_leave_types_and_holidays_authorized_hr_and_staff_reads(
    client: TestClient,
    seeded_tokens: dict[str, str],
    app_session_factory: sessionmaker[Session],
) -> None:
    """Staff read leave types/holidays; HR manages them and preserves retired types."""
    mira_headers = _auth_header(seeded_tokens["mira"])
    hr_headers = _auth_header(seeded_tokens["kim"])

    # Staff can list and read leave types and holidays.
    types_resp = client.get("/v1/leave-types", headers=mira_headers)
    assert types_resp.status_code == 200
    assert {item["code"] for item in types_resp.json()} == {"annual", "sick", "casual"}

    holidays_resp = client.get("/v1/holidays", headers=mira_headers)
    assert holidays_resp.status_code == 200
    assert holidays_resp.json() == [{"day": "2027-01-18", "label": "Founders Day"}]

    # HR creates, updates, and retires a leave type; row and references remain.
    new_type = client.post(
        "/v1/leave-types",
        json={"code": "  PARENTAL ", "name": "Parental Leave", "yearly_allowance": 30},
        headers=hr_headers,
    )
    assert new_type.status_code == 201
    parental_id = new_type.json()["id"]
    assert new_type.json()["code"] == "parental"

    assert client.post(
        "/v1/leave-types",
        json={"code": "parental", "name": "Dup", "yearly_allowance": 1},
        headers=hr_headers,
    ).status_code == 409

    patched_type = client.patch(
        f"/v1/leave-types/{parental_id}",
        json={"yearly_allowance": 45},
        headers=hr_headers,
    )
    assert patched_type.status_code == 200
    assert patched_type.json()["yearly_allowance"] == 45

    assert client.delete(f"/v1/leave-types/{parental_id}", headers=hr_headers).status_code == 204
    retired_type = client.get(f"/v1/leave-types/{parental_id}", headers=mira_headers)
    assert retired_type.status_code == 200
    assert retired_type.json()["active"] is False

    with app_session_factory() as session:
        with session.begin():
            assert session.get(LeaveType, parental_id) is not None

    # HR adds, updates, and deletes a holiday; staff immediately observes updates.
    added_holiday = client.post(
        "/v1/holidays",
        json={"day": "2027-05-01", "label": "Labor Day"},
        headers=hr_headers,
    )
    assert added_holiday.status_code == 201
    assert client.post(
        "/v1/holidays",
        json={"day": "2027-05-01", "label": "Dup"},
        headers=hr_headers,
    ).status_code == 409

    updated_holiday = client.patch(
        "/v1/holidays/2027-05-01",
        json={"label": "International Workers Day"},
        headers=hr_headers,
    )
    assert updated_holiday.status_code == 200
    assert updated_holiday.json()["label"] == "International Workers Day"
    assert client.get("/v1/holidays/2027-05-01", headers=mira_headers).status_code == 200

    assert client.delete("/v1/holidays/2027-05-01", headers=hr_headers).status_code == 204
    assert client.get("/v1/holidays/2027-05-01", headers=mira_headers).status_code == 404
