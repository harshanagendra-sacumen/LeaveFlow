"""Phase 6 tests: scoped list queries, filters, pagination, detail, and balances."""

from collections.abc import Iterator
from datetime import UTC, date, datetime
import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.admin import issue_employee_token, seed_demo
from app.db.models import LeaveRequest
from app.main import create_app
from app.repositories.requests import get_leave_type_by_code


@pytest.fixture()
def client(clean_db: None, test_database_url: str) -> Iterator[TestClient]:
    """TestClient wired to leaveflow_test with deterministic 2027 date."""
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
    """Seed demo actors and issue tokens for every role."""
    with app_session_factory() as session:
        with session.begin():
            seed_demo(session)
            annual = get_leave_type_by_code(session, "annual")
            sick = get_leave_type_by_code(session, "sick")
            assert annual is not None and sick is not None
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
            }


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_scoped_list_totals_and_detail_visibility(
    client: TestClient,
    seeded: dict[str, object],
) -> None:
    """Employees see self, managers see self+reports, HR sees all; totals match scope."""
    tokens = seeded["tokens"]
    assert isinstance(tokens, dict)
    annual_id = seeded["annual_id"]
    assert isinstance(annual_id, int)

    mira_h = _auth(tokens["mira"])
    sam_h = _auth(tokens["sam"])
    lee_h = _auth(tokens["lee"])
    dev_h = _auth(tokens["dev"])
    kim_h = _auth(tokens["kim"])

    r_mira = client.post(
        "/v1/leave-requests",
        json={"leave_type_id": annual_id, "start_date": "2027-01-15", "end_date": "2027-01-19"},
        headers=mira_h,
    ).json()["id"]
    r_sam = client.post(
        "/v1/leave-requests",
        json={"leave_type_id": annual_id, "start_date": "2027-02-01", "end_date": "2027-02-02"},
        headers=sam_h,
    ).json()["id"]
    r_dev = client.post(
        "/v1/leave-requests",
        json={"leave_type_id": annual_id, "start_date": "2027-03-01", "end_date": "2027-03-02"},
        headers=dev_h,
    ).json()["id"]
    r_kim = client.post(
        "/v1/leave-requests",
        json={"leave_type_id": annual_id, "start_date": "2027-04-01", "end_date": "2027-04-02"},
        headers=kim_h,
    ).json()["id"]

    # Mira (employee): sees only Mira
    mira_list = client.get("/v1/leave-requests", headers=mira_h).json()
    assert mira_list["total"] == 1
    assert [item["id"] for item in mira_list["items"]] == [r_mira]
    assert client.get(f"/v1/leave-requests/{r_mira}", headers=mira_h).status_code == 200
    assert client.get(f"/v1/leave-requests/{r_sam}", headers=mira_h).status_code == 404
    assert client.get(f"/v1/leave-requests/{r_dev}", headers=mira_h).status_code == 404
    # Filtering for out-of-scope employee returns empty items and 0 total
    mira_filtered = client.get(
        "/v1/leave-requests?employee_id=21",
        headers=mira_h,
    ).json()
    assert mira_filtered["total"] == 0 and mira_filtered["items"] == []

    # Sam (manager): sees Sam + Mira
    sam_list = client.get("/v1/leave-requests", headers=sam_h).json()
    assert sam_list["total"] == 2
    assert {item["id"] for item in sam_list["items"]} == {r_mira, r_sam}
    assert client.get(f"/v1/leave-requests/{r_mira}", headers=sam_h).status_code == 200
    assert client.get(f"/v1/leave-requests/{r_dev}", headers=sam_h).status_code == 404
    sam_filtered_out = client.get(
        "/v1/leave-requests?employee_id=21",
        headers=sam_h,
    ).json()
    assert sam_filtered_out["total"] == 0 and sam_filtered_out["items"] == []

    # Lee (unrelated manager): sees only Dev
    lee_list = client.get("/v1/leave-requests", headers=lee_h).json()
    assert lee_list["total"] == 1
    assert [item["id"] for item in lee_list["items"]] == [r_dev]
    assert client.get(f"/v1/leave-requests/{r_mira}", headers=lee_h).status_code == 404

    # Kim (HR): sees all 4
    kim_list = client.get("/v1/leave-requests", headers=kim_h).json()
    assert kim_list["total"] == 4
    assert {item["id"] for item in kim_list["items"]} == {r_mira, r_sam, r_dev, r_kim}
    assert client.get(f"/v1/leave-requests/{r_dev}", headers=kim_h).status_code == 200
    assert client.get("/v1/leave-requests/99999", headers=kim_h).status_code == 404


def test_list_filters_date_bounds_and_stable_pagination(
    client: TestClient,
    seeded: dict[str, object],
    app_session_factory: sessionmaker[Session],
) -> None:
    """Status, employee_id, intersecting date bounds, and created_at+id tie-breaker."""
    tokens = seeded["tokens"]
    assert isinstance(tokens, dict)
    annual_id = seeded["annual_id"]
    assert isinstance(annual_id, int)

    mira_h = _auth(tokens["mira"])
    sam_h = _auth(tokens["sam"])
    kim_h = _auth(tokens["kim"])

    # Submit 3 requests for Mira and 1 for Dev, then approve one of Mira's.
    r1 = client.post(
        "/v1/leave-requests",
        json={"leave_type_id": annual_id, "start_date": "2027-01-15", "end_date": "2027-01-19"},
        headers=mira_h,
    ).json()["id"]
    r2 = client.post(
        "/v1/leave-requests",
        json={"leave_type_id": annual_id, "start_date": "2027-02-10", "end_date": "2027-02-12"},
        headers=mira_h,
    ).json()["id"]
    r3 = client.post(
        "/v1/leave-requests",
        json={"leave_type_id": annual_id, "start_date": "2027-03-01", "end_date": "2027-03-02"},
        headers=mira_h,
    ).json()["id"]
    assert client.post(f"/v1/leave-requests/{r1}/approve", headers=sam_h).status_code == 200

    # Force identical created_at across r1, r2, r3 to verify deterministic id DESC tie-breaker.
    fixed_ts = datetime(2027, 1, 5, 12, 0, tzinfo=UTC)
    with app_session_factory() as session:
        with session.begin():
            for rid in (r1, r2, r3):
                row = session.get(LeaveRequest, rid)
                assert row is not None
                row.created_at = fixed_ts

    # Pagination: page_size=2 -> page 1 = [r3, r2], page 2 = [r1]
    page1 = client.get("/v1/leave-requests?page=1&page_size=2", headers=kim_h).json()
    page2 = client.get("/v1/leave-requests?page=2&page_size=2", headers=kim_h).json()
    assert page1["total"] == 3 and page1["pages"] == 2
    assert [item["id"] for item in page1["items"]] == [r3, r2]
    assert [item["id"] for item in page2["items"]] == [r1]

    # Status filter
    approved = client.get("/v1/leave-requests?status=APPROVED", headers=kim_h).json()
    assert approved["total"] == 1 and [i["id"] for i in approved["items"]] == [r1]

    # Intersecting date bounds:
    # r1 is 2027-01-15..2027-01-19, r2 is 2027-02-10..2027-02-12, r3 is 2027-03-01..2027-03-02.
    # date_from=2027-01-19 only matches r1, r2, r3 (r1 ends on 2027-01-19).
    from_only = client.get("/v1/leave-requests?date_from=2027-01-19", headers=kim_h).json()
    assert {i["id"] for i in from_only["items"]} == {r1, r2, r3}

    # date_to=2027-02-10 only matches r1 and r2 (r2 starts on 2027-02-10).
    to_only = client.get("/v1/leave-requests?date_to=2027-02-10", headers=kim_h).json()
    assert {i["id"] for i in to_only["items"]} == {r1, r2}

    # Both bounds intersecting r2 only: 2027-02-11..2027-02-11.
    both_bounds = client.get(
        "/v1/leave-requests?date_from=2027-02-11&date_to=2027-02-11",
        headers=kim_h,
    ).json()
    assert both_bounds["total"] == 1
    assert [i["id"] for i in both_bounds["items"]] == [r2]

    # Reversed bounds -> 422 INVALID_DATE_RANGE
    bad_bounds = client.get(
        "/v1/leave-requests?date_from=2027-03-01&date_to=2027-02-01",
        headers=kim_h,
    )
    assert bad_bounds.status_code == 422
    assert bad_bounds.json()["code"] == "INVALID_DATE_RANGE"


def test_yearly_balances_scope_and_post_approval_values(
    client: TestClient,
    seeded: dict[str, object],
) -> None:
    """Balances endpoint respects role scope, ?year, approval debits, and defaults."""
    tokens = seeded["tokens"]
    assert isinstance(tokens, dict)
    annual_id = seeded["annual_id"]
    sick_id = seeded["sick_id"]
    assert isinstance(annual_id, int) and isinstance(sick_id, int)

    mira_h = _auth(tokens["mira"])
    sam_h = _auth(tokens["sam"])
    lee_h = _auth(tokens["lee"])
    kim_h = _auth(tokens["kim"])

    # Scope checks
    assert client.get("/v1/employees/11/balances?year=2027", headers=mira_h).status_code == 200
    assert client.get("/v1/employees/10/balances?year=2027", headers=mira_h).status_code == 404
    assert client.get("/v1/employees/21/balances?year=2027", headers=mira_h).status_code == 404
    assert client.get("/v1/employees/11/balances?year=2027", headers=sam_h).status_code == 200
    assert client.get("/v1/employees/21/balances?year=2027", headers=sam_h).status_code == 404
    assert client.get("/v1/employees/11/balances?year=2027", headers=lee_h).status_code == 404
    assert client.get("/v1/employees/11/balances?year=2027", headers=kim_h).status_code == 200
    assert client.get("/v1/employees/99999/balances?year=2027", headers=kim_h).status_code == 404

    # Submit and approve Mira's 15-19 Jan 2027 (2 days) -> annual becomes 5 allowance, 3 remaining.
    r_id = client.post(
        "/v1/leave-requests",
        json={"leave_type_id": annual_id, "start_date": "2027-01-15", "end_date": "2027-01-19"},
        headers=mira_h,
    ).json()["id"]
    assert client.post(f"/v1/leave-requests/{r_id}/approve", headers=sam_h).status_code == 200

    # Retire sick leave (which had no persisted balance row for Mira) -> excluded if no row.
    assert client.delete(f"/v1/leave-types/{sick_id}", headers=kim_h).status_code == 204

    # Default year from today_provider (2027) works when ?year is omitted.
    bal_resp = client.get("/v1/employees/11/balances", headers=mira_h)
    assert bal_resp.status_code == 200
    bal_json = bal_resp.json()
    assert bal_json["employee_id"] == 11
    assert bal_json["year"] == 2027
    by_code = {item["leave_type_code"]: item for item in bal_json["items"]}
    assert by_code["annual"]["allowance"] == 5
    assert by_code["annual"]["remaining"] == 3
    assert by_code["casual"]["allowance"] == 5
    assert by_code["casual"]["remaining"] == 5
    assert "sick" not in by_code


def test_exported_openapi_contract_matches_running_app(client: TestClient) -> None:
    """docs/openapi.json matches the live /openapi.json endpoint."""
    openapi_path = Path(__file__).resolve().parent.parent / "docs" / "openapi.json"
    assert openapi_path.exists()
    exported = json.loads(openapi_path.read_text(encoding="utf-8"))
    live = client.get("/openapi.json")
    assert live.status_code == 200
    assert exported == live.json()
    assert "ErrorResponse" in exported["components"]["schemas"]
    assert "/v1/leave-requests" in exported["paths"]
    assert "/v1/employees/{employee_id}/balances" in exported["paths"]
