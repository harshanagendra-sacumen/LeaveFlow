"""Organization holiday administration and lookup routes."""

from datetime import date

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.auth import get_bearer_token
from app.db.session import get_session
from app.hr_service import (
    create_holiday_record,
    delete_holiday_record,
    get_holiday_record,
    list_all_holidays,
    update_holiday_record,
)
from app.schemas import (
    ErrorResponse,
    HolidayCreateRequest,
    HolidayResponse,
    HolidayUpdateRequest,
)

router = APIRouter(
    prefix="/v1/holidays",
    tags=["holidays"],
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)


@router.get("", response_model=list[HolidayResponse], summary="List configured holidays")
def list_holidays_endpoint(
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> list[HolidayResponse]:
    """List all configured organization holidays."""
    return list_all_holidays(session, token)


@router.post(
    "",
    response_model=HolidayResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a holiday (HR)",
)
def create_holiday_endpoint(
    payload: HolidayCreateRequest,
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> HolidayResponse:
    """Add an organization holiday."""
    return create_holiday_record(session, token, payload)


@router.get(
    "/{day}",
    response_model=HolidayResponse,
    summary="Get a configured holiday",
)
def get_holiday_endpoint(
    day: date,
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> HolidayResponse:
    """Return one configured holiday by date."""
    return get_holiday_record(session, token, day)


@router.patch(
    "/{day}",
    response_model=HolidayResponse,
    summary="Update a holiday label (HR)",
)
def update_holiday_endpoint(
    day: date,
    payload: HolidayUpdateRequest,
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> HolidayResponse:
    """Update a configured holiday label."""
    return update_holiday_record(session, token, day, payload)


@router.delete(
    "/{day}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a holiday (HR)",
)
def delete_holiday_endpoint(
    day: date,
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_session),
) -> Response:
    """Delete a configured holiday."""
    delete_holiday_record(session, token, day)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
