"""Leave request submission, queries, editing, decision, and cancellation routes."""

from collections.abc import Callable
from datetime import date

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.auth import get_bearer_token
from app.calendar_rules import current_org_date
from app.db.session import get_session
from app.leave_service import (
    decide_leave_request,
    edit_leave_request,
    get_leave_request_detail,
    list_leave_requests_for_actor,
    submit_leave_request,
)
from app.schemas import (
    ErrorResponse,
    LeaveRequestCreateRequest,
    LeaveRequestListResponse,
    LeaveRequestResponse,
    LeaveRequestUpdateRequest,
    LeaveStatusLiteral,
)

router = APIRouter(
    prefix="/v1/leave-requests",
    tags=["leave-requests"],
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)


def _get_today_provider(request: Request) -> Callable[[], date]:
    return getattr(request.app.state, "today_provider", current_org_date)


@router.get(
    "",
    response_model=LeaveRequestListResponse,
    summary="List filtered leave requests within caller scope",
)
def list_leave_requests_endpoint(
    status_filter: LeaveStatusLiteral | None = Query(default=None, alias="status"),
    employee_id: int | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> LeaveRequestListResponse:
    """List scoped leave requests matching optional status, employee, and date bounds."""
    return list_leave_requests_for_actor(
        session,
        token,
        status_filter=status_filter,
        employee_id_filter=employee_id,
        date_from=date_from,
        date_to=date_to,
        page=page,
        page_size=page_size,
    )


@router.post(
    "",
    response_model=LeaveRequestResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Submit a leave request",
)
def submit_leave_request_endpoint(
    payload: LeaveRequestCreateRequest,
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> LeaveRequestResponse:
    """Create a validated PENDING leave request and save chargeable workdays."""
    return submit_leave_request(session, token, payload)


@router.get(
    "/{request_id}",
    response_model=LeaveRequestResponse,
    summary="Get leave request detail",
)
def get_leave_request_endpoint(
    request_id: int,
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> LeaveRequestResponse:
    """Return one leave request if visible to the caller, else 404."""
    return get_leave_request_detail(session, token, request_id)


@router.patch(
    "/{request_id}",
    response_model=LeaveRequestResponse,
    summary="Edit a pending leave request",
)
def edit_leave_request_endpoint(
    request_id: int,
    payload: LeaveRequestUpdateRequest,
    request: Request,
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> LeaveRequestResponse:
    """Update a pending leave request before its original start date."""
    return edit_leave_request(
        session,
        token,
        request_id,
        payload,
        today_provider=_get_today_provider(request),
    )


@router.post(
    "/{request_id}/approve",
    response_model=LeaveRequestResponse,
    summary="Approve a pending leave request",
)
def approve_leave_request_endpoint(
    request_id: int,
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> LeaveRequestResponse:
    """Approve a pending request as the current direct manager and debit balances."""
    return decide_leave_request(session, token, request_id, "approve")


@router.post(
    "/{request_id}/reject",
    response_model=LeaveRequestResponse,
    summary="Reject a pending leave request",
)
def reject_leave_request_endpoint(
    request_id: int,
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> LeaveRequestResponse:
    """Reject a pending request as the current direct manager without debiting."""
    return decide_leave_request(session, token, request_id, "reject")


@router.post(
    "/{request_id}/cancel",
    response_model=LeaveRequestResponse,
    summary="Cancel a pending leave request",
)
def cancel_leave_request_endpoint(
    request_id: int,
    request: Request,
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> LeaveRequestResponse:
    """Cancel a pending request as the owner before the local start date."""
    return decide_leave_request(
        session,
        token,
        request_id,
        "cancel",
        today_provider=_get_today_provider(request),
    )


@router.delete(
    "/{request_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Cancel a pending leave request via DELETE",
)
def delete_leave_request_endpoint(
    request_id: int,
    request: Request,
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> Response:
    """Cancel a pending request using the same guarded cancellation logic."""
    decide_leave_request(
        session,
        token,
        request_id,
        "cancel",
        today_provider=_get_today_provider(request),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
