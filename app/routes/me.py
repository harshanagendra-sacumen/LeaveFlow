"""Current actor identity route."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.auth import get_bearer_token
from app.db.session import get_session
from app.hr_service import get_me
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
