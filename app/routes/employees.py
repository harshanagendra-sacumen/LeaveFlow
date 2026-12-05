"""Employee directory and yearly balance routes."""

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.auth import get_bearer_token
from app.calendar_rules import current_org_date
from app.db.session import get_session
from app.hr_service import (
    create_employee_record,
    deactivate_employee_record,
    get_employee_yearly_balances,
    get_visible_employee,
    list_visible_employees,
    update_employee_record,
)
from app.schemas import (
    EmployeeBalancesResponse,
    EmployeeCreateRequest,
    EmployeeResponse,
    EmployeeUpdateRequest,
    ErrorResponse,
)

router = APIRouter(
    prefix="/v1/employees",
    tags=["employees"],
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)


@router.get("", response_model=list[EmployeeResponse], summary="List visible employees")
def list_employees_endpoint(
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> list[EmployeeResponse]:
    """List employees within the authenticated caller's scope."""
    return list_visible_employees(session, token)


@router.post(
    "",
    response_model=EmployeeResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an employee (HR)",
)
def create_employee_endpoint(
    payload: EmployeeCreateRequest,
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> EmployeeResponse:
    """Create a new employee record."""
    return create_employee_record(session, token, payload)


@router.get(
    "/{employee_id}",
    response_model=EmployeeResponse,
    summary="Get visible employee details",
)
def get_employee_endpoint(
    employee_id: int,
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> EmployeeResponse:
    """Return one employee if visible to the caller, else 404."""
    return get_visible_employee(session, token, employee_id)


@router.get(
    "/{employee_id}/balances",
    response_model=EmployeeBalancesResponse,
    summary="Get yearly leave balances for an employee",
)
def get_employee_balances_endpoint(
    employee_id: int,
    request: Request,
    year: int | None = Query(default=None, ge=1970, le=2100),
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> EmployeeBalancesResponse:
    """Return yearly allowance and remaining days per leave type within caller scope."""
    today_provider = getattr(request.app.state, "today_provider", current_org_date)
    target_year = year if year is not None else today_provider().year
    return get_employee_yearly_balances(session, token, employee_id, target_year)


@router.patch(
    "/{employee_id}",
    response_model=EmployeeResponse,
    summary="Update an employee (HR)",
)
def update_employee_endpoint(
    employee_id: int,
    payload: EmployeeUpdateRequest,
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> EmployeeResponse:
    """Update an employee's details or reporting line."""
    return update_employee_record(session, token, employee_id, payload)


@router.delete(
    "/{employee_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Deactivate an employee (HR)",
)
def deactivate_employee_endpoint(
    employee_id: int,
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> Response:
    """Deactivate an employee while preserving historical references."""
    deactivate_employee_record(session, token, employee_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
