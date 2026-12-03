"""Database-backed availability tests for L4."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import event

from app.catalog.models import Asset, AssetOperatingStatus, Category, ItemType, LendingTarget
from app.loans.state import AssetProgress, TransactionStatus
from app.orgs.models import Organization, OrgKind, OrgStatus
from app.reservations import service
from app.reservations.models import Reservation, ReservationAsset

NOW = datetime(2026, 11, 25, 12, tzinfo=UTC)
START = datetime(2026, 12, 1, 9, tzinfo=UTC)
END = START + timedelta(hours=2)


@pytest.fixture
def availability_data(db, make_user, monkeypatch):
    clock = {"now": NOW}
    monkeypatch.setattr(service, "utcnow", lambda: clock["now"])
    provider = Organization(
        kind=OrgKind.PROVIDER,
        name="Availability Provider",
        status=OrgStatus.ACTIVE,
        is_public=True,
    )
    borrower = Organization(
        kind=OrgKind.GROUP,
        name="Availability Borrower",
        status=OrgStatus.ACTIVE,
    )
    db.add_all([provider, borrower])
    db.flush()
    applicant = make_user()
    category = Category(provider_id=provider.id, name="Availability Equipment")
    db.add(category)
    db.flush()
    item_type = ItemType(
        provider_id=provider.id,
        category_id=category.id,
        name="Availability Tent",
        description="A tent used for availability tests.",
        lending_target=LendingTarget.BOTH,
    )
    db.add(item_type)
    db.flush()
    data = {
        "provider": provider,
        "borrower": borrower,
        "applicant": applicant,
        "item_type": item_type,
    }
    data["asset_number"] = 0
    data["reservation_number"] = 0
    data["set_now"] = lambda value: clock.update(now=value)

    def add_asset(item_type=None, status=AssetOperatingStatus.NORMAL):
        data["asset_number"] += 1
        asset = Asset(
            provider_id=data["provider"].id,
            item_type_id=(item_type or data["item_type"]).id,
            asset_number=f"UNIT-{data['asset_number']:03}",
            operating_status=status,
        )
        db.add(asset)
        db.flush()
        return asset

    def add_reservation(
        *,
        status=TransactionStatus.PENDING_APPROVAL,
        approval_deadline=NOW + timedelta(days=2),
        pickup_deadline=NOW + timedelta(days=2),
        end_at=END,
        picked_up_at=None,
    ):
        data["reservation_number"] += 1
        reservation_start = START if end_at > START else end_at - timedelta(hours=2)
        row = Reservation(
            number=f"R-2026-{data['reservation_number']:04}",
            provider_id=data["provider"].id,
            provider_name_snapshot="Clubs Union",
            borrower_org_id=data["borrower"].id,
            applicant_id=data["applicant"].id,
            person_in_charge_id=data["applicant"].id,
            item_type_id=data["item_type"].id,
            quantity=1,
            start_at=reservation_start,
            end_at=end_at,
            purpose="Availability test",
            status=status,
            approval_deadline=approval_deadline,
            pickup_deadline=pickup_deadline,
            policy_version=1,
            policy_snapshot={},
            item_name_snapshot="Tent",
            counter_snapshot={},
            idempotency_key=uuid4().hex,
            picked_up_at=picked_up_at,
        )
        db.add(row)
        db.flush()
        return row

    def assign(
        asset,
        *,
        reservation=None,
        blocked_from=START,
        blocked_until=END + timedelta(minutes=60),
        released_at=None,
        asset_state=None,
        collected_at=None,
        inspected_at=None,
    ):
        reservation = reservation or add_reservation()
        assignment = ReservationAsset(
            reservation_id=reservation.id,
            asset_id=asset.id,
            blocked_from=blocked_from,
            blocked_until=blocked_until,
            released_at=released_at,
            asset_state=asset_state,
            collected_at=collected_at,
            inspected_at=inspected_at,
        )
        db.add(assignment)
        db.flush()
        return reservation, assignment

    data.update(asset=add_asset, reservation=add_reservation, assign=assign)
    return data


def _count(db, item_type, start=START, end=None, exclude_reservation_id=None):
    end = end or start + timedelta(hours=2)
    return service.check_availability(
        db,
        item_type_id=item_type.id,
        start=start,
        end=end,
        exclude_reservation_id=exclude_reservation_id,
    )


def test_eligible_ids_keep_item_groups_and_respect_locked_candidates(availability_data, db):
    data = availability_data
    item = data["item_type"]
    other = ItemType(
        provider_id=item.provider_id,
        category_id=item.category_id,
        name="Other item",
        description="Other item type",
        lending_target=LendingTarget.BOTH,
    )
    db.add(other)
    db.flush()
    free, restricted_out, booked = [data["asset"]() for _ in range(3)]
    repair = data["asset"](status=AssetOperatingStatus.UNDER_REPAIR)
    other_free = data["asset"](item_type=other)
    data["assign"](booked)
    period = dict(item_type_ids=[item.id, other.id, -1, item.id], start=START, end=END)

    assert service.eligible_asset_ids_by_item_type(db, **period) == {
        item.id: {free.id, restricted_out.id},
        other.id: {other_free.id},
        -1: set(),
    }
    assert service.eligible_asset_ids_by_item_type(
        db, **period, candidate_asset_ids={free.id, booked.id, repair.id}
    ) == {item.id: {free.id}, other.id: set(), -1: set()}
    assert service.eligible_asset_ids_by_item_type(db, **period, candidate_asset_ids=set()) == {
        item.id: set(),
        other.id: set(),
        -1: set(),
    }


def test_eligible_ids_distinguish_logical_expiration_exclusion_and_inspection(
    availability_data, db
):
    data = availability_data
    expired, held, inspecting, overdue, ready, not_ready = [data["asset"]() for _ in range(6)]
    data["assign"](expired, reservation=data["reservation"](approval_deadline=NOW))
    active, _ = data["assign"](held)
    data["assign"](inspecting, released_at=NOW, asset_state=AssetProgress.AWAITING_INSPECTION)
    data["assign"](
        overdue,
        reservation=data["reservation"](status=TransactionStatus.ON_LOAN, end_at=NOW),
        asset_state=AssetProgress.AWAITING_ONLINE_CONFIRMATION,
        blocked_from=NOW - timedelta(hours=2),
        blocked_until=NOW + timedelta(hours=1),
    )
    for asset, inspection_delay in ((ready, timedelta()), (not_ready, timedelta(microseconds=1))):
        data["assign"](
            asset,
            released_at=NOW,
            asset_state=AssetProgress.INSPECTED_NORMAL,
            blocked_from=START - timedelta(hours=3),
            blocked_until=START,
            collected_at=START - timedelta(hours=1),
            inspected_at=START + inspection_delay,
        )
    item_id = data["item_type"].id
    period = dict(item_type_ids=[item_id], start=START, end=END)
    assert service.eligible_asset_ids_by_item_type(db, **period, at=NOW) == {
        item_id: {expired.id, overdue.id, ready.id}
    }
    assert service.eligible_asset_ids_by_item_type(
        db,
        **period,
        at=NOW + timedelta(microseconds=1),
        exclude_reservation_id=active.id,
    ) == {item_id: {expired.id, held.id, ready.id}}


def test_batch_uses_three_queries_with_multiple_item_types(availability_data, db):
    data = availability_data
    item = data["item_type"]
    other = ItemType(
        provider_id=item.provider_id,
        category_id=item.category_id,
        name="Other item",
        description="Other item type",
        lending_target=LendingTarget.BOTH,
    )
    db.add(other)
    db.flush()
    data["asset"]()
    data["asset"](item_type=other)
    item_ids = [item.id, other.id]
    statements = []

    def track_statement(_conn, _cursor, statement, _params, _context, _executemany):
        statements.append(statement)

    connection = db.connection()
    event.listen(connection, "before_cursor_execute", track_statement)
    try:
        assert service.availability_by_item_type(
            db, item_type_ids=item_ids, start=START, end=END
        ) == dict.fromkeys(item_ids, 1)
    finally:
        event.remove(connection, "before_cursor_execute", track_statement)
    assert len(statements) == 3


def test_no_assets_and_unknown_item_type_return_zero(availability_data, db):
    item_type = availability_data["item_type"]
    assert _count(db, item_type) == 0
    assert service.check_availability(db, item_type_id=-1, start=START, end=END) == 0


def test_batch_counts_each_item_and_supports_reservation_exclusion(availability_data, db):
    data = availability_data
    first = data["item_type"]
    second = ItemType(
        provider_id=first.provider_id,
        category_id=first.category_id,
        name="Availability Chair",
        description="A chair used for availability tests.",
        lending_target=LendingTarget.BOTH,
    )
    db.add(second)
    db.flush()
    reservation, _ = data["assign"](data["asset"]())
    data["asset"](item_type=second)
    data["asset"](item_type=second, status=AssetOperatingStatus.RETIRED)

    args = {"item_type_ids": [first.id, second.id, -1], "start": START, "end": END}
    assert service.availability_by_item_type(db, **args) == {first.id: 0, second.id: 1, -1: 0}
    assert service.availability_by_item_type(db, **args, exclude_reservation_id=reservation.id) == {
        first.id: 1,
        second.id: 1,
        -1: 0,
    }


def test_counts_only_normal_assets_of_requested_item_type(availability_data, db):
    data = availability_data
    data["asset"]()
    data["asset"]()
    other_category = Category(provider_id=data["provider"].id, name="Other")
    db.add(other_category)
    db.flush()
    other_type = ItemType(
        provider_id=data["provider"].id,
        category_id=other_category.id,
        name="Other item",
        description="Another item type.",
        lending_target=LendingTarget.BOTH,
    )
    db.add(other_type)
    db.flush()
    data["asset"](item_type=other_type)
    for status in (
        AssetOperatingStatus.UNDER_REPAIR,
        AssetOperatingStatus.LOST,
        AssetOperatingStatus.RETIRED,
    ):
        data["asset"](status=status)

    assert _count(db, data["item_type"]) == 2


@pytest.mark.parametrize(
    ("from_offset", "until_offset"),
    [
        (-timedelta(minutes=30), timedelta(hours=1)),  # overlaps from the left
        (timedelta(hours=1), timedelta(hours=3)),  # overlaps from the right
        (timedelta(hours=1), timedelta(hours=2)),  # inside requested interval
        (-timedelta(hours=1), timedelta(hours=4)),  # contains requested interval
        (timedelta(0), timedelta(hours=4)),  # begins at requested start
    ],
)
def test_any_partial_or_full_overlap_blocks_the_asset(
    availability_data, db, from_offset, until_offset
):
    data = availability_data
    asset = data["asset"]()
    data["assign"](
        asset,
        blocked_from=START + from_offset,
        blocked_until=START + until_offset,
    )

    assert _count(db, data["item_type"]) == 0


def test_no_overlap_and_exact_endpoint_touch_are_available(availability_data, db):
    data = availability_data
    first = data["asset"]()
    second = data["asset"]()
    data["assign"](first, blocked_from=START - timedelta(hours=2), blocked_until=START)
    data["assign"](
        second, blocked_from=END + timedelta(hours=1), blocked_until=END + timedelta(hours=2)
    )

    assert _count(db, data["item_type"]) == 2


def test_requested_buffer_causes_conflict_and_touching_buffer_endpoint_does_not(
    availability_data, db
):
    data = availability_data
    conflict = data["asset"]()
    touching = data["asset"]()
    data["assign"](
        conflict,
        blocked_from=END,
        blocked_until=END + timedelta(minutes=30),
    )
    data["assign"](
        touching,
        blocked_from=END + timedelta(minutes=60),
        blocked_until=END + timedelta(hours=2),
    )

    assert _count(db, data["item_type"]) == 1


def test_stored_assignment_buffer_is_not_added_twice(availability_data, db):
    data = availability_data
    asset = data["asset"]()
    data["assign"](
        asset,
        blocked_from=START - timedelta(hours=2),
        blocked_until=START,
    )

    assert _count(db, data["item_type"]) == 1


def test_released_assignment_does_not_conflict(availability_data, db):
    data = availability_data
    asset = data["asset"]()
    data["assign"](asset, released_at=NOW)

    assert _count(db, data["item_type"]) == 1


def test_pending_approval_and_future_reservation_assignments_conflict(availability_data, db):
    data = availability_data
    asset = data["asset"]()
    future = data["reservation"](status=TransactionStatus.PENDING_APPROVAL)
    data["assign"](asset, reservation=future)

    assert _count(db, data["item_type"]) == 0


def test_each_asset_is_counted_once_with_multiple_conflicts(availability_data, db):
    data = availability_data
    asset = data["asset"]()
    for _ in range(3):
        data["assign"](asset)

    assert _count(db, data["item_type"]) == 0


def test_two_left_at_each_point_but_none_free_for_whole_interval(availability_data, db):
    data = availability_data
    assets = [data["asset"]() for _ in range(4)]
    first_half = (START, START + timedelta(hours=1))
    second_half = (START + timedelta(hours=1), END + timedelta(minutes=60))
    for asset in assets[:2]:
        data["assign"](asset, blocked_from=first_half[0], blocked_until=first_half[1])
    for asset in assets[2:]:
        data["assign"](asset, blocked_from=second_half[0], blocked_until=second_half[1])

    assert _count(db, data["item_type"]) == 0


@pytest.mark.parametrize(
    ("status", "deadline_field", "deadline_delta", "expected"),
    [
        (TransactionStatus.PENDING_APPROVAL, "approval_deadline", timedelta(seconds=1), 0),
        (TransactionStatus.PENDING_APPROVAL, "approval_deadline", timedelta(0), 1),
        (TransactionStatus.PENDING_APPROVAL, "approval_deadline", -timedelta(seconds=1), 1),
        (TransactionStatus.CONFIRMED, "pickup_deadline", timedelta(seconds=1), 0),
        (TransactionStatus.CONFIRMED, "pickup_deadline", timedelta(0), 1),
        (TransactionStatus.CONFIRMED, "pickup_deadline", -timedelta(seconds=1), 1),
    ],
)
def test_unpicked_reservation_expiration_boundaries(
    availability_data, db, status, deadline_field, deadline_delta, expected
):
    data = availability_data
    asset = data["asset"]()
    reservation = data["reservation"](
        status=status,
        **{deadline_field: NOW + deadline_delta},
    )
    data["assign"](asset, reservation=reservation)

    assert _count(db, data["item_type"]) == expected


@pytest.mark.parametrize(
    "status",
    [TransactionStatus.REJECTED, TransactionStatus.CANCELLED, TransactionStatus.EXPIRED],
)
def test_terminal_reservations_do_not_block_even_before_release(availability_data, db, status):
    data = availability_data
    asset = data["asset"]()
    data["assign"](asset, reservation=data["reservation"](status=status))

    assert _count(db, data["item_type"]) == 1


def test_logical_expiration_does_not_mutate_reservation_or_assignment(availability_data, db):
    data = availability_data
    asset = data["asset"]()
    reservation = data["reservation"](
        status=TransactionStatus.PENDING_APPROVAL,
        approval_deadline=NOW,
    )
    _, assignment = data["assign"](asset, reservation=reservation)

    assert _count(db, data["item_type"]) == 1
    assert reservation.status == TransactionStatus.PENDING_APPROVAL
    assert assignment.released_at is None


@pytest.mark.parametrize(
    "asset_state",
    [AssetProgress.ON_LOAN, AssetProgress.AWAITING_ONLINE_CONFIRMATION],
)
def test_overdue_uncollected_assets_are_blocked(availability_data, db, asset_state):
    data = availability_data
    asset = data["asset"]()
    reservation = data["reservation"](end_at=NOW - timedelta(seconds=1))
    data["assign"](asset, reservation=reservation, asset_state=asset_state)

    assert _count(db, data["item_type"]) == 0


def test_online_confirmation_only_blocks_when_overdue(availability_data, db):
    data = availability_data
    asset = data["asset"]()
    reservation = data["reservation"](end_at=END)
    blocked_until = reservation.end_at + service.RELENDING_BUFFER
    data["assign"](
        asset,
        reservation=reservation,
        blocked_from=START,
        blocked_until=blocked_until,
        asset_state=AssetProgress.AWAITING_ONLINE_CONFIRMATION,
    )

    assert _count(db, data["item_type"], start=blocked_until - timedelta(microseconds=1)) == 0
    assert _count(db, data["item_type"], start=blocked_until) == 1

    data["set_now"](END + timedelta(microseconds=1))
    assert _count(db, data["item_type"], start=blocked_until) == 0


def test_awaiting_inspection_after_collection_is_unavailable(availability_data, db):
    data = availability_data
    asset = data["asset"]()
    data["assign"](
        asset,
        released_at=NOW,
        asset_state=AssetProgress.AWAITING_INSPECTION,
        blocked_from=START - timedelta(days=2),
        blocked_until=START - timedelta(days=1),
    )

    assert _count(db, data["item_type"], start=START + timedelta(days=1)) == 0


@pytest.mark.parametrize(
    ("offset", "expected"),
    [(timedelta(minutes=59), 0), (timedelta(minutes=60), 1)],
)
def test_on_loan_asset_can_be_reused_after_scheduled_return_and_buffer(
    availability_data, db, offset, expected
):
    data = availability_data
    asset = data["asset"]()
    data["assign"](
        asset,
        reservation=data["reservation"](status=TransactionStatus.ON_LOAN),
        blocked_from=START,
        blocked_until=END + timedelta(minutes=60),
        asset_state=AssetProgress.ON_LOAN,
    )

    assert _count(db, data["item_type"], start=END + offset) == expected


def test_effective_extended_deadline_and_assignment_block_are_respected(availability_data, db):
    data = availability_data
    asset = data["asset"]()
    extended_end = END + timedelta(days=3)
    reservation = data["reservation"](
        status=TransactionStatus.ON_LOAN,
        end_at=extended_end,
    )
    data["assign"](
        asset,
        reservation=reservation,
        blocked_from=START,
        blocked_until=extended_end + timedelta(minutes=60),
        asset_state=AssetProgress.ON_LOAN,
    )

    assert _count(db, data["item_type"], start=END + timedelta(days=1)) == 0


def test_extension_excludes_own_on_loan_assignment_but_not_other_conflicts(availability_data, db):
    data = availability_data
    asset = data["asset"]()
    own = data["reservation"](
        status=TransactionStatus.ON_LOAN,
        end_at=END,
        picked_up_at=NOW,
    )
    data["assign"](
        asset,
        reservation=own,
        blocked_from=START,
        blocked_until=END + service.RELENDING_BUFFER,
        asset_state=AssetProgress.ON_LOAN,
    )

    assert _count(db, data["item_type"], exclude_reservation_id=own.id) == 1

    other = data["reservation"](status=TransactionStatus.CONFIRMED)
    data["assign"](
        asset,
        reservation=other,
        blocked_from=START,
        blocked_until=END + service.RELENDING_BUFFER,
    )
    assert _count(db, data["item_type"], exclude_reservation_id=own.id) == 0


def test_extension_deadline_controls_overdue_check(availability_data, db):
    data = availability_data
    asset = data["asset"]()
    extended_end = END + timedelta(days=3)
    reservation = data["reservation"](
        status=TransactionStatus.ON_LOAN,
        end_at=extended_end,
    )
    data["assign"](
        asset,
        reservation=reservation,
        blocked_from=START,
        blocked_until=extended_end + timedelta(minutes=60),
        asset_state=AssetProgress.ON_LOAN,
    )
    future_start = extended_end + timedelta(hours=2)

    data["set_now"](END + timedelta(seconds=1))
    assert _count(db, data["item_type"], start=future_start) == 1

    data["set_now"](extended_end + timedelta(microseconds=1))
    assert _count(db, data["item_type"], start=future_start) == 0


def test_handed_over_loan_is_not_expired_at_pickup_deadline(availability_data, db):
    data = availability_data
    asset = data["asset"]()
    reservation = data["reservation"](
        status=TransactionStatus.EXPIRED,
        pickup_deadline=NOW - timedelta(seconds=1),
        picked_up_at=NOW - timedelta(days=1),
    )
    data["assign"](asset, reservation=reservation, asset_state=AssetProgress.ON_LOAN)

    assert _count(db, data["item_type"]) == 0


@pytest.mark.parametrize(
    ("inspection_offset", "start_offset", "expected"),
    [
        (timedelta(minutes=90), timedelta(minutes=119), 0),
        (timedelta(minutes=90), timedelta(minutes=120), 1),
        (timedelta(hours=3), timedelta(minutes=179), 0),
        (timedelta(hours=3), timedelta(minutes=180), 1),
    ],
)
def test_early_return_readiness_uses_collection_and_inspection(
    availability_data, db, inspection_offset, start_offset, expected
):
    data = availability_data
    asset = data["asset"]()
    collected_at = START + timedelta(hours=1)
    inspected_at = START + inspection_offset
    readiness = max(collected_at + timedelta(minutes=60), inspected_at)
    data["assign"](
        asset,
        reservation=data["reservation"](status=TransactionStatus.RETURNED),
        blocked_from=START,
        blocked_until=readiness,
        released_at=inspected_at,
        asset_state=AssetProgress.INSPECTED_NORMAL,
        collected_at=collected_at,
        inspected_at=inspected_at,
    )

    assert _count(db, data["item_type"], start=START + start_offset) == expected


@pytest.mark.parametrize(
    ("inspection_offset", "start_offset", "stored_until", "expected"),
    [
        # Stored interval is longer than the actual early-return readiness.
        (timedelta(minutes=90), timedelta(hours=2), END + service.RELENDING_BUFFER, 1),
        # Stored interval is shorter than the inspection-completion readiness.
        (
            timedelta(hours=3),
            timedelta(hours=2, minutes=59),
            START + timedelta(hours=2, minutes=30),
            0,
        ),
    ],
)
def test_released_early_return_uses_timestamp_readiness_over_stored_blocked_until(
    availability_data, db, inspection_offset, start_offset, stored_until, expected
):
    data = availability_data
    asset = data["asset"]()
    collected_at = START + timedelta(hours=1)
    inspected_at = START + inspection_offset
    data["assign"](
        asset,
        reservation=data["reservation"](status=TransactionStatus.RETURNED),
        blocked_from=START,
        blocked_until=stored_until,
        released_at=inspected_at,
        asset_state=AssetProgress.INSPECTED_NORMAL,
        collected_at=collected_at,
        inspected_at=inspected_at,
    )

    assert _count(db, data["item_type"], start=START + start_offset) == expected


def test_shortened_unreleased_early_return_assignment_respects_readiness(availability_data, db):
    data = availability_data
    asset = data["asset"]()
    collected_at = START + timedelta(hours=1)
    inspected_at = START + timedelta(minutes=90)
    readiness = max(
        collected_at + service.RELENDING_BUFFER,
        inspected_at,
    )
    _, assignment = data["assign"](
        asset,
        reservation=data["reservation"](status=TransactionStatus.RETURNED),
        blocked_from=START,
        blocked_until=readiness,
        asset_state=AssetProgress.INSPECTED_NORMAL,
        collected_at=collected_at,
        inspected_at=inspected_at,
    )

    assert assignment.released_at is None
    assert _count(db, data["item_type"], start=readiness - timedelta(microseconds=1)) == 0
    assert _count(db, data["item_type"], start=readiness) == 1


@pytest.mark.parametrize(
    ("current_time", "expected"),
    [
        (END, 1),
        (END + timedelta(microseconds=1), 0),
    ],
)
def test_on_loan_overdue_boundary_is_strictly_after_deadline(
    availability_data, db, current_time, expected
):
    data = availability_data
    data["set_now"](current_time)
    asset = data["asset"]()
    data["assign"](
        asset,
        reservation=data["reservation"](
            status=TransactionStatus.ON_LOAN,
            end_at=END,
        ),
        blocked_from=START,
        blocked_until=END + timedelta(minutes=60),
        asset_state=AssetProgress.ON_LOAN,
    )

    assert _count(db, data["item_type"], start=END + timedelta(hours=2)) == expected


def test_exclude_reservation_ignores_own_assignment_only(availability_data, db):
    data = availability_data
    asset = data["asset"]()
    own, _ = data["assign"](asset)
    assert _count(db, data["item_type"], exclude_reservation_id=own.id) == 1

    other, _ = data["assign"](asset)
    assert _count(db, data["item_type"], exclude_reservation_id=own.id) == 0
    assert _count(db, data["item_type"], exclude_reservation_id=-1) == 0


@pytest.mark.parametrize(
    "status",
    [AssetOperatingStatus.UNDER_REPAIR, AssetOperatingStatus.LOST, AssetOperatingStatus.RETIRED],
)
def test_extension_exclusion_does_not_bypass_operating_status(availability_data, db, status):
    data = availability_data
    asset = data["asset"](status=status)
    reservation, _ = data["assign"](asset)

    assert _count(db, data["item_type"], exclude_reservation_id=reservation.id) == 0


@pytest.mark.parametrize(
    ("asset_state", "end_at"),
    [
        (AssetProgress.AWAITING_ONLINE_CONFIRMATION, NOW - timedelta(seconds=1)),
        (AssetProgress.AWAITING_INSPECTION, END),
    ],
)
def test_extension_exclusion_does_not_bypass_return_restrictions(
    availability_data, db, asset_state, end_at
):
    data = availability_data
    asset = data["asset"]()
    reservation, _ = data["assign"](
        asset,
        reservation=data["reservation"](end_at=end_at),
        asset_state=asset_state,
    )

    assert _count(db, data["item_type"], exclude_reservation_id=reservation.id) == 0


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (START, START),
        (START + timedelta(hours=1), START),
    ],
)
def test_invalid_interval_raises_value_error(availability_data, db, start, end):
    with pytest.raises(ValueError):
        _count(db, availability_data["item_type"], start=start, end=end)


def test_naive_datetime_raises_value_error(availability_data, db):
    with pytest.raises(ValueError):
        _count(
            db,
            availability_data["item_type"],
            start=START.replace(tzinfo=None),
            end=END,
        )
