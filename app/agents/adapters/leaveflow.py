"""Typed LeaveFlow domain adapter executing operations under the caller's token."""

from collections.abc import Callable
from datetime import date

from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.auth import authenticate_actor
from app.calendar_rules import compute_workdays, current_org_date, group_workdays_by_year
from app.errors import LeaveFlowError
from app.repositories.employees import get_employee_by_id
from app.hr_service import (
    create_employee_record,
    create_holiday_record,
    create_leave_type_record,
    deactivate_employee_record,
    delete_holiday_record,
    get_employee_yearly_balances,
    get_me,
    get_visible_employee,
    list_all_holidays,
    list_all_leave_types,
    list_visible_employees,
    retire_leave_type_record,
    update_employee_record,
    update_holiday_record,
    update_leave_type_record,
)
from app.leave_service import (
    decide_leave_request,
    edit_leave_request,
    get_leave_request_detail,
    list_leave_requests_for_actor,
    submit_leave_request,
)
from app.schemas import (
    EmployeeBalancesResponse,
    EmployeeCreateRequest,
    EmployeeResponse,
    EmployeeUpdateRequest,
    HolidayCreateRequest,
    HolidayResponse,
    HolidayUpdateRequest,
    LeaveRequestCreateRequest,
    LeaveRequestListResponse,
    LeaveRequestResponse,
    LeaveRequestUpdateRequest,
    LeaveStatusLiteral,
    LeaveTypeCreateRequest,
    LeaveTypeResponse,
    LeaveTypeUpdateRequest,
)

MAX_SCAN_PAGES = 20
SCAN_PAGE_SIZE = 100


class LeaveFlowAdapter:
    """In-process adapter invoking existing LeaveFlow services as the authenticated actor."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        raw_token: str,
        today_provider: Callable[[], date] = current_org_date,
        max_scan_pages: int = MAX_SCAN_PAGES,
        scan_page_size: int = SCAN_PAGE_SIZE,
    ) -> None:
        self._session_factory = session_factory
        self._raw_token = raw_token
        self._today_provider = today_provider
        self._max_scan_pages = max_scan_pages
        self._scan_page_size = scan_page_size

    def current_date(self) -> date:
        """Return the organization's current local calendar date."""
        return self._today_provider()

    def get_me(self) -> EmployeeResponse:
        """Resolve the current authenticated employee profile."""
        with self._session_factory() as session:
            return get_me(session, self._raw_token)

    def get_own_reporting_info(self) -> dict[str, Any]:
        """Return only the authenticated actor's profile and their assigned direct manager."""
        with self._session_factory() as session:
            actor = authenticate_actor(session, self._raw_token)
            manager_info: dict[str, Any] | None = None
            if actor.manager_id is not None:
                mgr = get_employee_by_id(session, actor.manager_id)
                if mgr is not None:
                    manager_info = {
                        "id": mgr.id,
                        "name": mgr.name,
                        "email": mgr.email,
                        "role": mgr.role,
                        "active": mgr.active,
                    }
            return {
                "employee": {
                    "id": actor.id,
                    "name": actor.name,
                    "email": actor.email,
                    "role": actor.role,
                    "manager_id": actor.manager_id,
                },
                "manager": manager_info,
            }

    def list_employees(self) -> list[EmployeeResponse]:
        """List employees visible within the caller's role scope."""
        with self._session_factory() as session:
            return list_visible_employees(session, self._raw_token)

    def get_employee(self, employee_id: int) -> EmployeeResponse:
        """Fetch one visible employee record by ID."""
        with self._session_factory() as session:
            return get_visible_employee(session, self._raw_token, employee_id)

    def list_leave_types(self) -> list[LeaveTypeResponse]:
        """List all configured leave types (active and retired)."""
        with self._session_factory() as session:
            return list_all_leave_types(session, self._raw_token)

    def list_holidays(self) -> list[HolidayResponse]:
        """List all configured organization holidays."""
        with self._session_factory() as session:
            return list_all_holidays(session, self._raw_token)

    def get_employee_balances(
        self,
        employee_id: int,
        year: int | None = None,
    ) -> EmployeeBalancesResponse:
        """Fetch yearly leave allowances and remaining days within caller scope."""
        target_year = year if year is not None else self._today_provider().year
        with self._session_factory() as session:
            return get_employee_yearly_balances(
                session,
                self._raw_token,
                employee_id,
                target_year,
            )

    def list_leave_requests(
        self,
        *,
        status_filter: LeaveStatusLiteral | None = None,
        employee_id_filter: int | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> LeaveRequestListResponse:
        """List one page of leave requests scoped to the authenticated actor."""
        with self._session_factory() as session:
            return list_leave_requests_for_actor(
                session,
                self._raw_token,
                status_filter=status_filter,
                employee_id_filter=employee_id_filter,
                date_from=date_from,
                date_to=date_to,
                page=page,
                page_size=page_size,
            )

    def scan_leave_requests(
        self,
        *,
        status_filter: LeaveStatusLiteral | None = None,
        employee_id_filter: int | None = None,
        leave_type_id: int | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        max_pages: int | None = None,
        page_size: int | None = None,
    ) -> tuple[list[LeaveRequestResponse], bool]:
        """Collect bounded pages of scoped requests, optionally filtering by leave_type_id."""
        effective_max_pages = max_pages if max_pages is not None else self._max_scan_pages
        effective_page_size = page_size if page_size is not None else self._scan_page_size
        collected: list[LeaveRequestResponse] = []
        partial = False
        page = 1
        while True:
            page_resp = self.list_leave_requests(
                status_filter=status_filter,
                employee_id_filter=employee_id_filter,
                date_from=date_from,
                date_to=date_to,
                page=page,
                page_size=effective_page_size,
            )
            for item in page_resp.items:
                if leave_type_id is not None and item.leave_type_id != leave_type_id:
                    continue
                collected.append(item)
            if page >= page_resp.pages or page_resp.pages == 0:
                break
            if page >= effective_max_pages:
                partial = True
                break
            page += 1
        return collected, partial

    def get_leave_request(self, request_id: int) -> LeaveRequestResponse:
        """Fetch one leave request detail within caller scope."""
        with self._session_factory() as session:
            return get_leave_request_detail(session, self._raw_token, request_id)

    def compute_workdays_preview(self, start_date: date, end_date: date) -> list[date]:
        """Compute chargeable working days using LeaveFlow calendar rules and holidays."""
        holidays = self.list_holidays()
        return compute_workdays(
            start_date,
            end_date,
            [item.day for item in holidays],
        )

    def check_overlap_and_balance(
        self,
        *,
        employee_id: int,
        leave_type: LeaveTypeResponse,
        start_date: date,
        end_date: date,
        workdays: list[date],
        exclude_request_id: int | None = None,
        check_overlap: bool = True,
    ) -> None:
        """Pre-check active overlaps and annual remaining balance without mutating DB."""
        if check_overlap:
            active_requests, _ = self.scan_leave_requests(employee_id_filter=employee_id)
            for req in active_requests:
                if req.status not in ("PENDING", "APPROVED"):
                    continue
                if exclude_request_id is not None and req.id == exclude_request_id:
                    continue
                if req.start_date <= end_date and req.end_date >= start_date:
                    raise LeaveFlowError(
                        409,
                        "OVERLAPPING_LEAVE",
                        "Requested dates overlap an existing pending or approved leave request",
                    )

        for year, needed_days in group_workdays_by_year(workdays).items():
            balances = self.get_employee_balances(employee_id, year)
            matched = next(
                (b for b in balances.items if b.leave_type_id == leave_type.id),
                None,
            )
            available = matched.remaining if matched is not None else leave_type.yearly_allowance
            if available < needed_days:
                raise LeaveFlowError(
                    409,
                    "INSUFFICIENT_BALANCE",
                    f"Insufficient {leave_type.code} balance for {year}: "
                    f"requested {needed_days}, available {available}",
                )

    def submit_leave_request(
        self,
        payload: LeaveRequestCreateRequest,
    ) -> LeaveRequestResponse:
        """Execute leave submission as the authenticated actor."""
        with self._session_factory() as session:
            return submit_leave_request(session, self._raw_token, payload)

    def edit_leave_request(
        self,
        request_id: int,
        payload: LeaveRequestUpdateRequest,
    ) -> LeaveRequestResponse:
        """Execute pending leave edit as the authenticated owner."""
        with self._session_factory() as session:
            return edit_leave_request(
                session,
                self._raw_token,
                request_id,
                payload,
                today_provider=self._today_provider,
            )

    def cancel_leave_request(self, request_id: int) -> LeaveRequestResponse:
        """Execute pending leave cancellation via POST /cancel semantics."""
        with self._session_factory() as session:
            return decide_leave_request(
                session,
                self._raw_token,
                request_id,
                "cancel",
                today_provider=self._today_provider,
            )

    def approve_leave_request(self, request_id: int) -> LeaveRequestResponse:
        """Execute direct-manager approval inside one transaction."""
        with self._session_factory() as session:
            return decide_leave_request(
                session,
                self._raw_token,
                request_id,
                "approve",
                today_provider=self._today_provider,
            )

    def reject_leave_request(self, request_id: int) -> LeaveRequestResponse:
        """Execute direct-manager rejection inside one transaction."""
        with self._session_factory() as session:
            return decide_leave_request(
                session,
                self._raw_token,
                request_id,
                "reject",
                today_provider=self._today_provider,
            )

    def create_employee(self, payload: EmployeeCreateRequest) -> EmployeeResponse:
        """Create an employee record (HR only)."""
        with self._session_factory() as session:
            return create_employee_record(session, self._raw_token, payload)

    def update_employee(
        self, employee_id: int, payload: EmployeeUpdateRequest
    ) -> EmployeeResponse:
        """Update an employee record (HR only)."""
        with self._session_factory() as session:
            return update_employee_record(session, self._raw_token, employee_id, payload)

    def deactivate_employee(self, employee_id: int) -> None:
        """Deactivate an employee record (HR only)."""
        with self._session_factory() as session:
            deactivate_employee_record(session, self._raw_token, employee_id)

    def create_leave_type(self, payload: LeaveTypeCreateRequest) -> LeaveTypeResponse:
        """Create a leave type record (HR only)."""
        with self._session_factory() as session:
            return create_leave_type_record(session, self._raw_token, payload)

    def update_leave_type(
        self, leave_type_id: int, payload: LeaveTypeUpdateRequest
    ) -> LeaveTypeResponse:
        """Update a leave type record (HR only)."""
        with self._session_factory() as session:
            return update_leave_type_record(
                session, self._raw_token, leave_type_id, payload
            )

    def retire_leave_type(self, leave_type_id: int) -> None:
        """Retire a leave type record (HR only)."""
        with self._session_factory() as session:
            retire_leave_type_record(session, self._raw_token, leave_type_id)

    def create_holiday(self, payload: HolidayCreateRequest) -> HolidayResponse:
        """Create an organization holiday (HR only)."""
        with self._session_factory() as session:
            return create_holiday_record(session, self._raw_token, payload)

    def update_holiday(
        self, day: date, payload: HolidayUpdateRequest
    ) -> HolidayResponse:
        """Update an organization holiday label (HR only)."""
        with self._session_factory() as session:
            return update_holiday_record(session, self._raw_token, day, payload)

    def delete_holiday(self, day: date) -> None:
        """Delete an organization holiday (HR only)."""
        with self._session_factory() as session:
            delete_holiday_record(session, self._raw_token, day)
