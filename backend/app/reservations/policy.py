"""L6 reservation calendar rules applied to the provider's current lending policy."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from app.core.time import KST, is_half_hour_step, to_kst
from app.orgs.schemas import LendingPolicy

MINIMUM_PERIOD = timedelta(minutes=30)


def _require_aware(value: datetime, name: str) -> None:
    if value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _operating_hours(policy: LendingPolicy, day: date) -> tuple[datetime, datetime] | None:
    if day.weekday() not in policy.operating_weekdays or day in policy.closure_dates:
        return None
    return (
        datetime.combine(day, policy.opening_time, tzinfo=KST),
        datetime.combine(day, policy.closing_time, tzinfo=KST),
    )


def _validate_pickup(policy: LendingPolicy, start_at: datetime, now: datetime) -> datetime:
    _require_aware(start_at, "start_at")
    _require_aware(now, "now")
    start = to_kst(start_at)
    if not is_half_hour_step(start):
        raise ValueError("Pickup must be on a KST half-hour boundary")
    if not policy.min_lead <= start - to_kst(now) <= policy.advance_limit:
        raise ValueError("Pickup is outside the policy's lead and advance limits")
    hours = _operating_hours(policy, start.date())
    if hours is None or not hours[0] <= start < hours[1]:
        raise ValueError("Pickup must be during operating hours on an open day")
    return start


def _return_window(
    policy: LendingPolicy, start: datetime, return_date: date
) -> tuple[datetime, datetime] | None:
    hours = _operating_hours(policy, return_date)
    if hours is None:
        return None
    return max(hours[0], start + MINIMUM_PERIOD), min(hours[1], start + policy.max_period)


def validate_reservation_period(
    policy: LendingPolicy, *, start_at: datetime, end_at: datetime, now: datetime
) -> None:
    """Raise ValueError unless the period satisfies BR-RES-01 and BR-RES-02."""
    start = _validate_pickup(policy, start_at, now)
    _require_aware(end_at, "end_at")
    end = to_kst(end_at)
    if not is_half_hour_step(end):
        raise ValueError("Return must be on a KST half-hour boundary")
    if not MINIMUM_PERIOD <= end - start <= policy.max_period:
        raise ValueError("Reservation duration is outside the permitted range")
    window = _return_window(policy, start, end.date())
    if window is None or not window[0] <= end <= window[1]:
        raise ValueError("Return must be during operating hours on an open day")


def permissible_end_times(
    policy: LendingPolicy, *, start_at: datetime, return_date: date, now: datetime
) -> list[datetime]:
    """Return the policy-permitted KST end slots for one local calendar date."""
    start = _validate_pickup(policy, start_at, now)
    window = _return_window(policy, start, return_date)
    if window is None:
        return []
    first, last = window
    midnight = datetime.combine(return_date, time.min, tzinfo=KST)
    slots = (midnight + index * MINIMUM_PERIOD for index in range(48))
    return [slot for slot in slots if first <= slot <= last]


@dataclass(frozen=True)
class ReservationDeadlines:
    approval_deadline: datetime
    pickup_deadline: datetime


def reservation_deadlines(
    policy: LendingPolicy, *, created_at: datetime, start_at: datetime, end_at: datetime
) -> ReservationDeadlines:
    """Calculate BR-RES-05 deadlines for a policy-validated reservation period."""
    _require_aware(created_at, "created_at")
    _require_aware(start_at, "start_at")
    _require_aware(end_at, "end_at")
    created, start, end = map(to_kst, (created_at, start_at, end_at))
    closing = datetime.combine(start.date(), policy.closing_time, tzinfo=KST)
    return ReservationDeadlines(
        approval_deadline=min(created + timedelta(hours=24), start),
        pickup_deadline=min(start + timedelta(hours=1), end, closing),
    )
