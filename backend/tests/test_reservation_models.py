"""Database constraint tests for reservation models."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from app.catalog.models import Asset, Category, ItemType, LendingTarget
from app.orgs.models import Organization, OrgKind, OrgStatus
from app.reservations.models import Reservation, ReservationAsset


@pytest.fixture
def reservation_data(db: Session, make_user):
    provider = Organization(
        kind=OrgKind.PROVIDER,
        name="Clubs Union",
        status=OrgStatus.ACTIVE,
        is_public=True,
    )
    borrower = Organization(
        kind=OrgKind.GROUP,
        name="Borrower Club",
        status=OrgStatus.ACTIVE,
    )
    db.add_all([provider, borrower])
    db.flush()

    applicant = make_user()
    category = Category(provider_id=provider.id, name="Equipment")
    db.add(category)
    db.flush()
    item_type = ItemType(
        provider_id=provider.id,
        category_id=category.id,
        name="Tent",
        description="A camping tent.",
        lending_target=LendingTarget.BOTH,
    )
    db.add(item_type)
    db.flush()

    return {
        "provider": provider,
        "borrower": borrower,
        "applicant": applicant,
        "item_type": item_type,
        "start": datetime(2026, 12, 1, 9, tzinfo=UTC),
    }


def _reservation(reservation_data, **overrides) -> Reservation:
    data = reservation_data
    start = data["start"]
    values = {
        "number": f"R-2026-{uuid4().hex[:8]}",
        "provider_id": data["provider"].id,
        "provider_name_snapshot": "Clubs Union",
        "borrower_org_id": data["borrower"].id,
        "applicant_id": data["applicant"].id,
        "person_in_charge_id": data["applicant"].id,
        "item_type_id": data["item_type"].id,
        "quantity": 2,
        "start_at": start,
        "end_at": start + timedelta(hours=2),
        "purpose": "Club event",
        "approval_deadline": start - timedelta(hours=1),
        "pickup_deadline": start + timedelta(hours=1),
        "policy_version": 1,
        "policy_snapshot": {"max_quantity_per_reservation": 5},
        "item_name_snapshot": "Tent",
        "counter_snapshot": {"name": "Clubs Union counter"},
        "idempotency_key": uuid4().hex,
    }
    values.update(overrides)
    return Reservation(**values)


def _assert_database_rejects(db: Session, row) -> None:
    with pytest.raises((DataError, IntegrityError)), db.begin_nested():
        db.add(row)
        db.flush()


def test_reservation_and_nullable_asset_assignment_persist(reservation_data, db):
    reservation = _reservation(reservation_data)
    db.add(reservation)
    db.flush()

    asset = Asset(
        provider_id=reservation_data["provider"].id,
        item_type_id=reservation_data["item_type"].id,
        asset_number="TENT-001",
    )
    db.add(asset)
    db.flush()
    assignment = ReservationAsset(
        reservation_id=reservation.id,
        asset_id=asset.id,
        blocked_from=reservation.start_at,
        blocked_until=reservation.end_at + timedelta(hours=1),
        asset_state=None,
        released_at=None,
    )
    db.add(assignment)
    db.flush()
    db.refresh(assignment)

    assert reservation.quantity == 2
    assert assignment.asset_state is None
    assert assignment.released_at is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"quantity": 0},
        {
            "start_at": datetime(2026, 12, 1, 9, tzinfo=UTC),
            "end_at": datetime(2026, 12, 1, 9, tzinfo=UTC),
        },
    ],
)
def test_invalid_quantity_and_reservation_period_are_rejected(reservation_data, db, overrides):
    _assert_database_rejects(db, _reservation(reservation_data, **overrides))


@pytest.mark.parametrize("purpose", ["", "p" * 501])
def test_purpose_length_constraint_is_enforced_by_database(reservation_data, db, purpose):
    _assert_database_rejects(db, _reservation(reservation_data, purpose=purpose))


def test_provider_name_snapshot_is_limited_to_50_characters(reservation_data, db):
    _assert_database_rejects(db, _reservation(reservation_data, provider_name_snapshot="P" * 51))


def test_duplicate_reservation_number_is_rejected(reservation_data, db):
    reservation = _reservation(reservation_data, number="R-2026-0042")
    db.add(reservation)
    db.flush()

    _assert_database_rejects(
        db,
        _reservation(
            reservation_data,
            number="R-2026-0042",
            idempotency_key=uuid4().hex,
        ),
    )


def test_idempotency_key_is_unique_within_applicant_and_borrower_scope(
    reservation_data, db, make_user
):
    key = "same-retry-key"
    first = _reservation(reservation_data, idempotency_key=key)
    db.add(first)
    db.flush()

    _assert_database_rejects(db, _reservation(reservation_data, idempotency_key=key))

    other_applicant = make_user()
    same_borrower_other_applicant = _reservation(
        reservation_data,
        applicant_id=other_applicant.id,
        person_in_charge_id=other_applicant.id,
        idempotency_key=key,
    )
    db.add(same_borrower_other_applicant)
    db.flush()

    other_borrower = Organization(
        kind=OrgKind.GROUP,
        name="Another Borrower",
        status=OrgStatus.ACTIVE,
    )
    db.add(other_borrower)
    db.flush()
    db.add(
        _reservation(
            reservation_data,
            borrower_org_id=other_borrower.id,
            idempotency_key=key,
        )
    )
    db.flush()


def test_duplicate_reservation_asset_association_is_rejected(reservation_data, db):
    reservation = _reservation(reservation_data)
    db.add(reservation)
    asset = Asset(
        provider_id=reservation_data["provider"].id,
        item_type_id=reservation_data["item_type"].id,
        asset_number="TENT-001",
    )
    db.add(asset)
    db.flush()

    assignment_values = {
        "reservation_id": reservation.id,
        "asset_id": asset.id,
        "blocked_from": reservation.start_at,
        "blocked_until": reservation.end_at + timedelta(hours=1),
    }
    db.add(ReservationAsset(**assignment_values))
    db.flush()

    _assert_database_rejects(db, ReservationAsset(**assignment_values))


def test_invalid_blocked_interval_is_rejected(reservation_data, db):
    reservation = _reservation(reservation_data)
    asset = Asset(
        provider_id=reservation_data["provider"].id,
        item_type_id=reservation_data["item_type"].id,
        asset_number="TENT-001",
    )
    db.add_all([reservation, asset])
    db.flush()

    _assert_database_rejects(
        db,
        ReservationAsset(
            reservation_id=reservation.id,
            asset_id=asset.id,
            blocked_from=reservation.start_at,
            blocked_until=reservation.start_at,
        ),
    )
