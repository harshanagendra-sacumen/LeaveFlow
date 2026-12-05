"""Leave type administration and lookup routes."""

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.auth import get_bearer_token
from app.db.session import get_session
from app.hr_service import (
    create_leave_type_record,
    get_leave_type_record,
    list_all_leave_types,
    retire_leave_type_record,
    update_leave_type_record,
)
from app.schemas import (
    ErrorResponse,
    LeaveTypeCreateRequest,
    LeaveTypeResponse,
    LeaveTypeUpdateRequest,
)

router = APIRouter(
    prefix="/v1/leave-types",
    tags=["leave-types"],
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)


@router.get("", response_model=list[LeaveTypeResponse], summary="List leave types")
def list_leave_types_endpoint(
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> list[LeaveTypeResponse]:
    """List all configured leave types."""
    return list_all_leave_types(session, token)


@router.post(
    "",
    response_model=LeaveTypeResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a leave type (HR)",
)
def create_leave_type_endpoint(
    payload: LeaveTypeCreateRequest,
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> LeaveTypeResponse:
    """Create a new leave type."""
    return create_leave_type_record(session, token, payload)


@router.get(
    "/{leave_type_id}",
    response_model=LeaveTypeResponse,
    summary="Get a leave type",
)
def get_leave_type_endpoint(
    leave_type_id: int,
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> LeaveTypeResponse:
    """Return one leave type by ID."""
    return get_leave_type_record(session, token, leave_type_id)


@router.patch(
    "/{leave_type_id}",
    response_model=LeaveTypeResponse,
    summary="Update a leave type (HR)",
)
def update_leave_type_endpoint(
    leave_type_id: int,
    payload: LeaveTypeUpdateRequest,
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> LeaveTypeResponse:
    """Update a leave type."""
    return update_leave_type_record(session, token, leave_type_id, payload)


@router.delete(
    "/{leave_type_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Retire a leave type (HR)",
)
def retire_leave_type_endpoint(
    leave_type_id: int,
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> Response:
    """Retire a leave type while preserving historical references."""
    retire_leave_type_record(session, token, leave_type_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
