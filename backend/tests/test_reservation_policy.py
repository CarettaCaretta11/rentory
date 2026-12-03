"""L6 period, end-slot, and deadline rules with a provider policy fixture."""

from datetime import UTC, datetime, time, timedelta

import pytest

from app.core.time import KST
from app.orgs.schemas import LendingPolicy
from app.reservations.policy import (
    permissible_end_times,
    reservation_deadlines,
    validate_reservation_period,
)

MONDAY = datetime(2026, 11, 30, 12, tzinfo=KST)
HALF_HOUR = timedelta(minutes=30)
HOUR = timedelta(hours=1)


@pytest.fixture
def policy():
    return LendingPolicy(
        provider_id=1,
        version=7,
        max_period_minutes=72 * 60,
        min_lead_minutes=60,
        advance_limit_minutes=7 * 24 * 60,
        operating_weekdays=(0, 1, 2, 3, 4),
        opening_time=time(12),
        closing_time=time(18),
        closure_dates=((MONDAY + timedelta(days=1)).date(),),
    )


@pytest.mark.parametrize(
    ("offset", "message"),
    [
        (timedelta(minutes=1), "half-hour"),
        (timedelta(seconds=1), "half-hour"),
        (timedelta(microseconds=1), "half-hour"),
    ],
)
def test_both_endpoints_must_land_on_kst_slots(policy, offset, message):
    now = MONDAY - 2 * HOUR
    for start, end in (
        (MONDAY + offset, MONDAY + HOUR),
        (MONDAY, MONDAY + HOUR + offset),
    ):
        with pytest.raises(ValueError, match=message):
            validate_reservation_period(
                policy, start_at=start.astimezone(UTC), end_at=end.astimezone(UTC), now=now
            )
    validate_reservation_period(
        policy, start_at=MONDAY.astimezone(UTC), end_at=MONDAY + HALF_HOUR, now=now
    )


@pytest.mark.parametrize("endpoint", ["start_at", "end_at", "now"])
def test_naive_timestamp_is_rejected(policy, endpoint):
    values = dict(start_at=MONDAY, end_at=MONDAY + HOUR, now=MONDAY - HOUR)
    values[endpoint] = values[endpoint].replace(tzinfo=None)
    with pytest.raises(ValueError, match=f"{endpoint} must be timezone-aware"):
        validate_reservation_period(policy, **values)


def test_lead_and_advance_boundaries_are_inclusive_and_unrounded(policy):
    start, end = MONDAY, MONDAY + HALF_HOUR
    for now in (start - policy.min_lead, start - policy.advance_limit):
        validate_reservation_period(policy, start_at=start, end_at=end, now=now)
    for now in (
        start - policy.min_lead + timedelta(microseconds=1),
        start - policy.advance_limit - timedelta(microseconds=1),
    ):
        with pytest.raises(ValueError, match="lead and advance"):
            validate_reservation_period(policy, start_at=start, end_at=end, now=now)


def test_duration_bounds_and_interior_closure(policy):
    for duration in (HALF_HOUR, policy.max_period):
        validate_reservation_period(
            policy, start_at=MONDAY, end_at=MONDAY + duration, now=MONDAY - HOUR
        )
    for duration in (-HALF_HOUR, timedelta(), policy.max_period + HALF_HOUR):
        with pytest.raises(ValueError, match="duration"):
            validate_reservation_period(
                policy, start_at=MONDAY, end_at=MONDAY + duration, now=MONDAY - HOUR
            )


def test_open_and_close_boundaries(policy):
    now = MONDAY - 2 * HOUR
    for end, start in (
        (MONDAY + 6 * HOUR, MONDAY),
        (MONDAY + timedelta(days=2), MONDAY + 5 * HOUR + HALF_HOUR),
    ):
        validate_reservation_period(policy, start_at=start, end_at=end, now=now)
    for start in (MONDAY - HALF_HOUR, MONDAY + 6 * HOUR):
        with pytest.raises(ValueError, match="Pickup.*operating"):
            validate_reservation_period(
                policy, start_at=start, end_at=MONDAY + timedelta(days=2), now=now
            )
    for end in (MONDAY + timedelta(days=2) - HALF_HOUR, MONDAY + 6 * HOUR + HALF_HOUR):
        with pytest.raises(ValueError, match="Return.*operating"):
            validate_reservation_period(policy, start_at=MONDAY, end_at=end, now=now)


def test_closed_endpoints_and_weekend_interior(policy):
    tuesday = MONDAY + timedelta(days=1)
    for closed in (tuesday, MONDAY + timedelta(days=5)):
        with pytest.raises(ValueError, match="Pickup.*open day"):
            validate_reservation_period(
                policy, start_at=closed, end_at=closed + HOUR, now=closed - HOUR
            )
    for open_start, closed_end in (
        (MONDAY, tuesday),
        (MONDAY + timedelta(days=4), MONDAY + timedelta(days=5)),
    ):
        with pytest.raises(ValueError, match="Return.*open day"):
            validate_reservation_period(
                policy, start_at=open_start, end_at=closed_end, now=open_start - HOUR
            )
    friday = MONDAY - timedelta(days=3)
    validate_reservation_period(policy, start_at=friday, end_at=MONDAY, now=friday - HOUR)


def test_permissible_end_slots_intersect_policy_calendar_and_duration(policy):
    now = MONDAY - policy.advance_limit
    for offset, expected in (
        (0, [MONDAY + i * HALF_HOUR for i in range(1, 13)]),
        (1, []),
        (2, [MONDAY + timedelta(days=2) + i * HALF_HOUR for i in range(13)]),
        (3, [MONDAY + timedelta(days=3)]),
        (4, []),
        (5, []),
    ):
        day = (MONDAY + timedelta(days=offset)).date()
        slots = permissible_end_times(
            policy, start_at=MONDAY.astimezone(UTC), return_date=day, now=now
        )
        assert slots == expected
        assert all(slot.tzinfo is KST for slot in slots)
        for end in slots:
            validate_reservation_period(policy, start_at=MONDAY, end_at=end, now=now)


def test_permissible_end_times_reject_invalid_pickup(policy):
    with pytest.raises(ValueError, match="Pickup.*operating"):
        permissible_end_times(
            policy,
            start_at=MONDAY + 6 * HOUR,
            return_date=MONDAY.date(),
            now=MONDAY,
        )


@pytest.mark.parametrize(
    ("created", "start", "end", "approval", "pickup"),
    [
        (MONDAY - 2 * HOUR, MONDAY, MONDAY + HALF_HOUR, MONDAY, MONDAY + HALF_HOUR),
        (
            MONDAY - timedelta(days=2),
            MONDAY,
            MONDAY + 2 * HOUR,
            MONDAY - timedelta(days=1),
            MONDAY + HOUR,
        ),
        (
            MONDAY - timedelta(days=1),
            MONDAY + 5 * HOUR + HALF_HOUR,
            MONDAY + timedelta(days=2),
            MONDAY,
            MONDAY + 6 * HOUR,
        ),
        (MONDAY - timedelta(days=1), MONDAY, MONDAY + HOUR, MONDAY, MONDAY + HOUR),
    ],
)
def test_reservation_deadline_minima(policy, created, start, end, approval, pickup):
    deadlines = reservation_deadlines(
        policy, created_at=created.astimezone(UTC), start_at=start.astimezone(UTC), end_at=end
    )
    assert deadlines.approval_deadline == approval
    assert deadlines.pickup_deadline == pickup
