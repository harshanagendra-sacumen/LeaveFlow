"""Pure calendar rules for chargeable working dates and timezone cutoffs."""

from collections.abc import Iterable, Sequence
from datetime import UTC, date, datetime, timedelta
import os
from zoneinfo import ZoneInfo

from app.errors import LeaveFlowError

DEFAULT_TIMEZONE = "Asia/Kolkata"
WEEKEND_WEEKDAYS = frozenset({5, 6})


def get_org_timezone_name() -> str:
    """Return the configured organization IANA timezone name."""
    return os.environ.get("APP_TIMEZONE", DEFAULT_TIMEZONE).strip() or DEFAULT_TIMEZONE


def current_org_date(
    now: datetime | None = None,
    timezone_name: str | None = None,
) -> date:
    """Resolve the current calendar date in the organization's configured timezone."""
    tz = ZoneInfo(timezone_name or get_org_timezone_name())
    instant = now if now is not None else datetime.now(UTC)
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=UTC)
    return instant.astimezone(tz).date()


def compute_workdays(
    start_date: date,
    end_date: date,
    holidays: Iterable[date] = (),
) -> list[date]:
    """Return sorted inclusive working dates excluding weekends and holidays."""
    if end_date < start_date:
        raise LeaveFlowError(
            422,
            "INVALID_DATE_RANGE",
            "end_date must be on or after start_date",
        )

    holiday_set = frozenset(holidays)
    workdays: list[date] = []
    span_days = (end_date - start_date).days + 1
    for offset in range(span_days):
        candidate = start_date + timedelta(days=offset)
        if candidate.weekday() in WEEKEND_WEEKDAYS or candidate in holiday_set:
            continue
        workdays.append(candidate)

    if not workdays:
        raise LeaveFlowError(
            422,
            "ZERO_CHARGEABLE_DAYS",
            "Leave request must include at least one working day",
        )
    return workdays


def group_workdays_by_year(workdays: Sequence[date]) -> dict[int, int]:
    """Count chargeable working days per calendar year in ascending year order."""
    counts: dict[int, int] = {}
    for work_date in workdays:
        counts[work_date.year] = counts.get(work_date.year, 0) + 1
    return dict(sorted(counts.items()))
