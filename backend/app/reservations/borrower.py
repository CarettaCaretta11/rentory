"""Borrower-scoped reads, cancellation, and BR-ACCESS-01 projections."""

from datetime import datetime

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.models import User
from app.core.time import utcnow
from app.loans.models import LoanEventKind
from app.loans.service import record_event, release_assignments
from app.loans.state import TransactionStatus, can_transition
from app.notifications.service import notify
from app.orgs.models import CAN_BORROW, Membership
from app.orgs.schemas import Counter
from app.reservations.impact import impacts_for
from app.reservations.models import Reservation
from app.reservations.schemas import (
    BorrowerReservationDetail,
    BorrowerReservationPage,
    BorrowerReservationSummary,
    ReservationErrorDetail,
    ViewerReservation,
    ViewerReservationPage,
)

PAGE_SIZE = 20
_AFTER_HANDOVER = {
    TransactionStatus.ON_LOAN,
    TransactionStatus.PARTIALLY_RETURNED,
    TransactionStatus.AWAITING_INSPECTION,
    TransactionStatus.RETURNED,
    TransactionStatus.CLOSED_INCLUDING_LOSS,
}


class CancellationConflict(ValueError):
    def __init__(self, detail: ReservationErrorDetail):
        super().__init__(detail.message)
        self.detail = detail


def _viewer_summary(reservation: Reservation) -> ViewerReservation:
    return ViewerReservation(
        number=reservation.number,
        provider_name=reservation.provider_name_snapshot,
        item_name=reservation.item_name_snapshot,
        start_at=reservation.start_at,
        end_at=reservation.end_at,
        quantity=reservation.quantity,
        status=reservation.status,
    )


def cancellation_problem(reservation: Reservation, now: datetime) -> ReservationErrorDetail | None:
    status = reservation.status
    if reservation.picked_up_at is not None or status in _AFTER_HANDOVER:
        return ReservationErrorDetail(
            code="already_handed_over",
            message=(
                "This reservation was already handed over. Use Return items for outstanding units."
            ),
        )
    if status == TransactionStatus.EXPIRED:
        return ReservationErrorDetail(
            code="reservation_expired", message="This reservation has expired."
        )
    if not can_transition(status, TransactionStatus.CANCELLED):
        return ReservationErrorDetail(
            code="cancellation_not_allowed",
            message=(
                f"A reservation with status {status.value.replace('_', ' ')} cannot be cancelled."
            ),
        )
    if status == TransactionStatus.PENDING_APPROVAL and now >= reservation.approval_deadline:
        return ReservationErrorDetail(
            code="approval_deadline_passed", message="The approval deadline has passed."
        )
    if status == TransactionStatus.CONFIRMED and now >= reservation.pickup_deadline:
        return ReservationErrorDetail(
            code="pickup_deadline_passed", message="The pickup deadline has passed."
        )
    return None


def can_cancel(reservation: Reservation, now: datetime) -> bool:
    """Preview the same eligibility checks used by the row-locked write."""
    return cancellation_problem(reservation, now) is None


def _borrower_summary(reservation: Reservation, now: datetime) -> BorrowerReservationSummary:
    return BorrowerReservationSummary(
        **_viewer_summary(reservation).model_dump(),
        id=reservation.id,
        can_cancel=can_cancel(reservation, now),
    )


def list_reservations(
    db: Session, membership: Membership, *, page: int
) -> ViewerReservationPage | BorrowerReservationPage:
    scope = Reservation.borrower_org_id == membership.organization_id
    total = db.execute(select(func.count()).select_from(Reservation).where(scope)).scalar_one()
    offset = (page - 1) * PAGE_SIZE
    # Avoid an out-of-range SQL offset for requests beyond the final page.
    rows = []
    if offset < total:
        rows = db.scalars(
            select(Reservation)
            .where(scope)
            .order_by(Reservation.created_at.desc(), Reservation.id.desc())
            .offset(offset)
            .limit(PAGE_SIZE)
        ).all()
    if membership.role in CAN_BORROW:
        now = utcnow()
        return BorrowerReservationPage(
            items=[_borrower_summary(row, now) for row in rows],
            page=page,
            page_size=PAGE_SIZE,
            total=total,
        )
    return ViewerReservationPage(
        items=[_viewer_summary(row) for row in rows],
        page=page,
        page_size=PAGE_SIZE,
        total=total,
    )


def _counter_at_booking(reservation: Reservation) -> Counter | None:
    try:
        return Counter.model_validate(reservation.counter_snapshot)
    except ValidationError:
        # Older records may have an empty counter snapshot.
        return None


def _find_reservation(
    db: Session, org_id: int, reservation_ref: str, *, lock: bool = False
) -> Reservation | None:
    if reservation_ref.isascii() and reservation_ref.isdecimal():
        reservation_id = int(reservation_ref)
        if not 1 <= reservation_id <= 2_147_483_647:
            return None
        matches = Reservation.id == reservation_id
    else:
        matches = Reservation.number == reservation_ref
    query = select(Reservation).where(Reservation.borrower_org_id == org_id, matches)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    return db.scalar(query)


def _borrower_detail(
    db: Session, row: Reservation, now: datetime, membership: Membership
) -> BorrowerReservationDetail:
    from app.reservations.person_in_charge import can_change  # avoid an import cycle

    impact = impacts_for(db, row.provider_id, [row], now).get(row.id)
    return BorrowerReservationDetail(
        **_borrower_summary(row, now).model_dump(),
        purpose=row.purpose,
        person_in_charge_id=row.person_in_charge_id,
        can_change_person_in_charge=can_change(membership, row),
        person_in_charge_name=db.scalar(
            select(User.name).where(User.id == row.person_in_charge_id)
        ),
        approval_deadline=row.approval_deadline,
        pickup_deadline=row.pickup_deadline,
        counter_at_booking=_counter_at_booking(row),
        impact=impact.warning if impact else None,
    )


def get_reservation(
    db: Session, membership: Membership, reservation_ref: str
) -> ViewerReservation | BorrowerReservationDetail | None:
    row = _find_reservation(db, membership.organization_id, reservation_ref)
    if row is None:
        return None
    if membership.role not in CAN_BORROW:
        return _viewer_summary(row)
    return _borrower_detail(db, row, utcnow(), membership)


def cancel_reservation(
    db: Session, membership: Membership, reservation_ref: str
) -> BorrowerReservationDetail | None:
    """Cancel in the caller's transaction, serialized with provider decisions and pickup."""
    row = _find_reservation(db, membership.organization_id, reservation_ref, lock=True)
    if row is None:
        return None
    now = utcnow()
    if row.status != TransactionStatus.CANCELLED:
        problem = cancellation_problem(row, now)
        if problem is not None:
            raise CancellationConflict(problem)
        row.status = TransactionStatus.CANCELLED
        release_assignments(db, row.id, now)
        record_event(db, row.id, LoanEventKind.CANCELLED, membership.user_id, comment=None)
        notify(
            db,
            user_id=row.person_in_charge_id,
            event_type="reservation.cancelled",
            event_key=f"reservation:{row.id}:cancelled",
            title=f"Reservation {row.number} was cancelled",
            link=f"/reservations/{row.id}",
        )
    return _borrower_detail(db, row, now, membership)
