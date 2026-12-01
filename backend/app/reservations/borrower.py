"""Borrower-scoped reads and BR-ACCESS-01 response projections."""

from datetime import datetime

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.models import User
from app.core.time import utcnow
from app.loans.state import TransactionStatus
from app.orgs.models import CAN_BORROW, Membership
from app.orgs.schemas import Counter
from app.reservations.models import Reservation
from app.reservations.schemas import (
    BorrowerReservationDetail,
    BorrowerReservationPage,
    BorrowerReservationSummary,
    ViewerReservation,
    ViewerReservationPage,
)

PAGE_SIZE = 20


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


def can_cancel(reservation: Reservation, now: datetime) -> bool:
    """Preview BR-RES-05 eligibility. A future write must recheck under lock."""
    if reservation.picked_up_at is not None:
        return False
    if reservation.status == TransactionStatus.PENDING_APPROVAL:
        return now < reservation.approval_deadline
    if reservation.status == TransactionStatus.CONFIRMED:
        return now < reservation.pickup_deadline
    return False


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


def get_reservation(
    db: Session, membership: Membership, reservation_ref: str
) -> ViewerReservation | BorrowerReservationDetail | None:
    if reservation_ref.isascii() and reservation_ref.isdecimal():
        reservation_id = int(reservation_ref)
        if not 1 <= reservation_id <= 2_147_483_647:
            return None
        matches = Reservation.id == reservation_id
    else:
        matches = Reservation.number == reservation_ref
    row = db.scalar(
        select(Reservation).where(
            Reservation.borrower_org_id == membership.organization_id, matches
        )
    )
    if row is None:
        return None
    if membership.role not in CAN_BORROW:
        return _viewer_summary(row)
    return BorrowerReservationDetail(
        **_borrower_summary(row, utcnow()).model_dump(),
        purpose=row.purpose,
        person_in_charge_name=db.scalar(
            select(User.name).where(User.id == row.person_in_charge_id)
        ),
        approval_deadline=row.approval_deadline,
        pickup_deadline=row.pickup_deadline,
        counter_at_booking=_counter_at_booking(row),
    )
