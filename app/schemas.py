"""Pydantic request and response schemas for LeaveFlow."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

RoleLiteral = Literal["employee", "manager", "hr"]
LeaveStatusLiteral = Literal["PENDING", "APPROVED", "REJECTED", "CANCELLED"]


def _require_non_empty(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must not be blank")
    return cleaned


def _normalize_email(value: str) -> str:
    cleaned = value.strip().lower()
    local, sep, domain = cleaned.partition("@")
    if not sep or not local or "." not in domain or domain.startswith(".") or domain.endswith("."):
        raise ValueError("email must be a valid email address")
    if any(ch.isspace() for ch in cleaned):
        raise ValueError("email must not contain whitespace")
    return cleaned


def _normalize_code(value: str) -> str:
    cleaned = value.strip().lower()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        raise ValueError("code must be a non-empty identifier without whitespace")
    return cleaned


class LivenessResponse(BaseModel):
    """Response payload for the database-independent liveness probe."""

    status: Literal["live"] = "live"


class ReadinessResponse(BaseModel):
    """Response payload for database and Alembic schema readiness."""

    status: Literal["ready"] = "ready"
    alembic_version: str


class ErrorResponse(BaseModel):
    """Structured API error payload."""

    code: str
    message: str


class EmployeeResponse(BaseModel):
    """Public representation of an employee record."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    email: str
    role: RoleLiteral
    manager_id: int | None
    active: bool


class EmployeeCreateRequest(BaseModel):
    """HR request payload to create an employee."""

    name: str
    email: str
    role: RoleLiteral
    manager_id: int | None = None
    active: bool = True

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return _require_non_empty(value, "name")

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        return _normalize_email(value)


class EmployeeUpdateRequest(BaseModel):
    """HR request payload to update an employee."""

    name: str | None = None
    email: str | None = None
    role: RoleLiteral | None = None
    manager_id: int | None = None
    active: bool | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("name must not be null")
        return _require_non_empty(value, "name")

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("email must not be null")
        return _normalize_email(value)

    @field_validator("role")
    @classmethod
    def validate_role(cls, value: RoleLiteral | None) -> RoleLiteral:
        if value is None:
            raise ValueError("role must not be null")
        return value

    @field_validator("active")
    @classmethod
    def validate_active(cls, value: bool | None) -> bool:
        if value is None:
            raise ValueError("active must not be null")
        return value


class LeaveTypeResponse(BaseModel):
    """Public representation of a leave type."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str
    yearly_allowance: int
    active: bool


class LeaveTypeCreateRequest(BaseModel):
    """HR request payload to create a leave type."""

    code: str
    name: str
    yearly_allowance: int = Field(ge=0)
    active: bool = True

    @field_validator("code")
    @classmethod
    def validate_code(cls, value: str) -> str:
        return _normalize_code(value)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return _require_non_empty(value, "name")


class LeaveTypeUpdateRequest(BaseModel):
    """HR request payload to update a leave type."""

    code: str | None = None
    name: str | None = None
    yearly_allowance: int | None = Field(default=None, ge=0)
    active: bool | None = None

    @field_validator("code")
    @classmethod
    def validate_code(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("code must not be null")
        return _normalize_code(value)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("name must not be null")
        return _require_non_empty(value, "name")

    @field_validator("yearly_allowance")
    @classmethod
    def validate_allowance(cls, value: int | None) -> int:
        if value is None:
            raise ValueError("yearly_allowance must not be null")
        return value

    @field_validator("active")
    @classmethod
    def validate_active(cls, value: bool | None) -> bool:
        if value is None:
            raise ValueError("active must not be null")
        return value


class HolidayResponse(BaseModel):
    """Public representation of an organization holiday."""

    model_config = ConfigDict(from_attributes=True)

    day: date
    label: str


class HolidayCreateRequest(BaseModel):
    """HR request payload to add a holiday."""

    day: date
    label: str

    @field_validator("label")
    @classmethod
    def validate_label(cls, value: str) -> str:
        return _require_non_empty(value, "label")


class HolidayUpdateRequest(BaseModel):
    """HR request payload to update a holiday label."""

    label: str

    @field_validator("label")
    @classmethod
    def validate_label(cls, value: str) -> str:
        return _require_non_empty(value, "label")


def _normalize_optional_reason(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


class LeaveRequestCreateRequest(BaseModel):
    """Employee request payload to submit a leave request."""

    leave_type_id: int
    start_date: date
    end_date: date
    reason: str | None = None

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str | None) -> str | None:
        return _normalize_optional_reason(value)


class LeaveRequestUpdateRequest(BaseModel):
    """Owner request payload to edit a pending leave request."""

    leave_type_id: int | None = None
    start_date: date | None = None
    end_date: date | None = None
    reason: str | None = None

    @field_validator("leave_type_id")
    @classmethod
    def validate_leave_type_id(cls, value: int | None) -> int:
        if value is None:
            raise ValueError("leave_type_id must not be null")
        return value

    @field_validator("start_date")
    @classmethod
    def validate_start_date(cls, value: date | None) -> date:
        if value is None:
            raise ValueError("start_date must not be null")
        return value

    @field_validator("end_date")
    @classmethod
    def validate_end_date(cls, value: date | None) -> date:
        if value is None:
            raise ValueError("end_date must not be null")
        return value

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str | None) -> str | None:
        return _normalize_optional_reason(value)


class LeaveRequestResponse(BaseModel):
    """Public representation of a leave request and its chargeable workdays."""

    id: int
    employee_id: int
    leave_type_id: int
    start_date: date
    end_date: date
    reason: str | None
    status: LeaveStatusLiteral
    created_at: datetime
    acted_by: int | None
    acted_at: datetime | None
    chargeable_days: int
    work_dates: list[date]


class LeaveRequestListResponse(BaseModel):
    """Paginated leave request collection scoped to the authenticated actor."""

    items: list[LeaveRequestResponse]
    total: int
    page: int
    page_size: int
    pages: int


class BalanceItemResponse(BaseModel):
    """Allowance and remaining days for one leave type in a calendar year."""

    leave_type_id: int
    leave_type_code: str
    leave_type_name: str
    year: int
    allowance: int
    remaining: int
    active: bool


class EmployeeBalancesResponse(BaseModel):
    """Yearly leave balances for an employee within the caller's scope."""

    employee_id: int
    year: int
    items: list[BalanceItemResponse]
