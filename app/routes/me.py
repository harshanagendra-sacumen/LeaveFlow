"""Current actor identity route."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.auth import get_bearer_token
from app.db.session import get_session
from app.hr_service import get_me, get_own_reporting_manager
from app.schemas import EmployeeResponse, ErrorResponse

router = APIRouter(
    prefix="/v1",
    tags=["me"],
    responses={401: {"model": ErrorResponse}},
)


@router.get("/me", response_model=EmployeeResponse, summary="Get current authenticated actor")
def read_me(
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> EmployeeResponse:
    """Resolve the caller's opaque bearer token to an active employee."""
    return get_me(session, token)


@router.get(
    "/me/manager",
    response_model=EmployeeResponse | None,
    summary="Get current authenticated actor's reporting manager",
)
def read_my_manager(
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> EmployeeResponse | None:
    """Return the caller's assigned direct manager, or null when unassigned."""
    return get_own_reporting_manager(session, token)
