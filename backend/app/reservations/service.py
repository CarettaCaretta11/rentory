"""Reservation logic other areas call. Owner: Lull."""

from collections.abc import Collection
from datetime import datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.catalog.models import Asset, AssetOperatingStatus
from app.core.time import utcnow
from app.loans.state import AssetProgress, TransactionStatus
from app.reservations.models import Reservation, ReservationAsset

# BR-RES-06: an asset is "taken" over [start, scheduled_end + 60 min). Fixed rule, not a setting.
RELENDING_BUFFER = timedelta(minutes=60)


def assignment_interval(start: datetime, scheduled_end: datetime) -> tuple[datetime, datetime]:
    """Half-open interval an assigned asset is blocked for: [start, end + 60 min)."""
    return start, scheduled_end + RELENDING_BUFFER


def hold_asset(
    db: Session, reservation: Reservation, asset_id: int, *, state: AssetProgress | None = None
) -> None:
    """Insert or reopen a previously released, never handed-over reservation unit.

    The caller owns the reservation and asset locks. Prior releases remain in loan history.
    """
    row = db.get(ReservationAsset, (reservation.id, asset_id), populate_existing=True)
    if row is None:
        row = ReservationAsset(reservation_id=reservation.id, asset_id=asset_id)
        db.add(row)
    elif row.released_at is None or row.asset_state is not None:
        raise ValueError("Only a released pre-pickup hold can be reused")
    row.blocked_from, row.blocked_until = assignment_interval(
        reservation.start_at, reservation.end_at
    )
    row.released_at = None
    row.asset_state = state


def intervals_overlap(a: tuple[datetime, datetime], b: tuple[datetime, datetime]) -> bool:
    """Half-open overlap: [a0, a1) and [b0, b1) touch-but-don't-overlap when a1 == b0."""
    return a[0] < b[1] and b[0] < a[1]


def check_availability(
    db: Session,
    *,
    item_type_id: int,
    start: datetime,
    end: datetime,
    exclude_reservation_id: int | None = None,
) -> int:
    """Count normal assets free for the entire requested interval (ITEM-AVAIL-01, BR-RES-06).

    Availability is read-only. Expired reservations are ignored based on current time even if
    the background expiry job has not released their assignments yet (RES-STATE-04).
    """
    return availability_by_item_type(
        db,
        item_type_ids=[item_type_id],
        start=start,
        end=end,
        exclude_reservation_id=exclude_reservation_id,
    )[item_type_id]


def availability_by_item_type(
    db: Session,
    *,
    item_type_ids: list[int],
    start: datetime,
    end: datetime,
    exclude_reservation_id: int | None = None,
) -> dict[int, int]:
    """Apply the same whole-period rules to a batch with a single availability snapshot."""
    eligible = eligible_asset_ids_by_item_type(
        db,
        item_type_ids=item_type_ids,
        start=start,
        end=end,
        exclude_reservation_id=exclude_reservation_id,
    )
    return {item_type_id: len(asset_ids) for item_type_id, asset_ids in eligible.items()}


def eligible_asset_ids_by_item_type(
    db: Session,
    *,
    item_type_ids: list[int],
    start: datetime,
    end: datetime,
    exclude_reservation_id: int | None = None,
    candidate_asset_ids: Collection[int] | None = None,
    at: datetime | None = None,
    refresh_loaded: bool = False,
) -> dict[int, set[int]]:
    """Select whole-period eligible units, optionally restricted to already locked asset IDs."""
    _require_aware_interval(start, end)
    if start >= end:
        raise ValueError("start must be before end")

    eligible: dict[int, set[int]] = {item_type_id: set() for item_type_id in item_type_ids}
    if not eligible or (candidate_asset_ids is not None and not candidate_asset_ids):
        return eligible
    now = utcnow() if at is None else at
    requested = assignment_interval(start, end)
    asset_query = select(Asset.id, Asset.item_type_id).where(
        Asset.item_type_id.in_(eligible),
        Asset.operating_status == AssetOperatingStatus.NORMAL,
    )
    if candidate_asset_ids is not None:
        asset_query = asset_query.where(Asset.id.in_(candidate_asset_ids))
    rows = db.execute(asset_query)
    item_by_asset = {asset_id: item_type_id for asset_id, item_type_id in rows}
    candidates = set(item_by_asset)
    candidates.difference_update(_blocked_asset_ids(db, at=now, asset_ids=candidates))
    if not candidates:
        return eligible

    query = (
        select(ReservationAsset, Reservation)
        .join(Reservation, Reservation.id == ReservationAsset.reservation_id)
        .where(
            ReservationAsset.asset_id.in_(candidates),
            or_(
                ReservationAsset.released_at.is_(None),
                ReservationAsset.asset_state == AssetProgress.INSPECTED_NORMAL,
            ),
            ReservationAsset.blocked_from < requested[1],
            or_(
                ReservationAsset.blocked_until > requested[0],
                ReservationAsset.collected_at > requested[0] - RELENDING_BUFFER,
                ReservationAsset.inspected_at > requested[0],
            ),
        )
    )
    if exclude_reservation_id is not None:
        query = query.where(ReservationAsset.reservation_id != exclude_reservation_id)
    if refresh_loaded:
        # Intake can have waited for a lifecycle change since these objects were loaded.
        query = query.execution_options(populate_existing=True)

    for assignment, reservation in db.execute(query).all():
        if assignment_is_logically_expired(assignment, reservation, now):
            continue
        if intervals_overlap(requested, assignment_blocked_interval(assignment)):
            candidates.discard(assignment.asset_id)

    for asset_id in candidates:
        eligible[item_by_asset[asset_id]].add(asset_id)
    return eligible


def _require_aware_interval(start: datetime, end: datetime) -> None:
    if start.utcoffset() is None or end.utcoffset() is None:
        raise ValueError("start and end must be timezone-aware")


def assignment_is_logically_expired(
    assignment: ReservationAsset, reservation: Reservation, at: datetime
) -> bool:
    """Whether an unreleased assignment should stop reserving inventory as of `at`."""
    if assignment.asset_state is not None or reservation.picked_up_at is not None:
        return False

    if reservation.status in {
        TransactionStatus.REJECTED,
        TransactionStatus.CANCELLED,
        TransactionStatus.EXPIRED,
    }:
        return True

    if reservation.status == TransactionStatus.PENDING_APPROVAL:
        return at >= reservation.approval_deadline
    if reservation.status == TransactionStatus.CONFIRMED:
        return at >= reservation.pickup_deadline
    return False


def assignment_blocked_interval(assignment: ReservationAsset) -> tuple[datetime, datetime]:
    """Use actual collection and inspection times for a normally returned asset's readiness."""
    if (
        assignment.asset_state == AssetProgress.INSPECTED_NORMAL
        and assignment.collected_at is not None
        and assignment.inspected_at is not None
    ):
        ready_at = max(
            assignment.collected_at + RELENDING_BUFFER,
            assignment.inspected_at,
        )
        return assignment.blocked_from, ready_at

    # Other assignment intervals are stored with their applicable buffer already included.
    return assignment.blocked_from, assignment.blocked_until


def _blocked_asset_ids(db: Session, *, at: datetime, asset_ids: set[int]) -> set[int]:
    """Find overdue or awaiting-inspection assets using shared model fields.

    This private adapter can later delegate to Minh's M5 helper without changing the public
    availability contract. Online confirmation is not collection, but it is not inspection;
    it blocks future availability only after the effective return deadline passes. In-progress
    states remain authoritative despite a historical released_at: M5 must advance the asset state
    when collection, inspection, or other physical handling resolves that state. Otherwise an
    overdue or uninspected asset intentionally remains unavailable.
    """
    if not asset_ids:
        return set()

    rows = db.execute(
        select(ReservationAsset.asset_id, ReservationAsset.asset_state, Reservation.end_at)
        .join(Reservation, Reservation.id == ReservationAsset.reservation_id)
        .where(
            ReservationAsset.asset_id.in_(asset_ids),
            ReservationAsset.asset_state.in_(
                [
                    AssetProgress.ON_LOAN,
                    AssetProgress.AWAITING_ONLINE_CONFIRMATION,
                    AssetProgress.AWAITING_INSPECTION,
                ]
            ),
        )
    ).all()
    return {
        asset_id
        for asset_id, state, effective_deadline in rows
        if unknown_readiness(state, effective_deadline, at)
    }


def unknown_readiness(
    state: AssetProgress | None, effective_deadline: datetime, at: datetime
) -> bool:
    return state == AssetProgress.AWAITING_INSPECTION or (
        state in {AssetProgress.ON_LOAN, AssetProgress.AWAITING_ONLINE_CONFIRMATION}
        and at > effective_deadline
    )
