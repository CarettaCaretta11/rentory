"""Loan lifecycle logic. Owner: Minh. See docs/tasks/minh.md.

Functions here don't commit: the router (or job) commits once, so every step of an action
lands together or not at all.
"""

from datetime import datetime

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.loans.models import LoanEvent, LoanEventKind
from app.loans.state import TransactionStatus, can_transition
from app.notifications.service import notify
from app.orgs.models import Membership
from app.reservations.models import Reservation, ReservationAsset


def record_event(
    db: Session,
    reservation_id: int,
    kind: LoanEventKind,
    actor_id: int | None,
    comment: str | None = None,
) -> LoanEvent:
    """Add one line to a reservation's history. Contract: Lull's cancel calls it with the reason."""
    event = LoanEvent(reservation_id=reservation_id, kind=kind, actor_id=actor_id, comment=comment)
    db.add(event)
    return event


def release_assignments(db: Session, reservation_id: int, at: datetime) -> None:
    """Free every still-held asset of the reservation so others can book it."""
    db.execute(
        update(ReservationAsset)
        .where(ReservationAsset.reservation_id == reservation_id)
        .where(ReservationAsset.released_at.is_(None))
        .values(released_at=at)
    )


def is_party(db: Session, r: Reservation, user_id: int) -> bool:
    """BR-03: the applicant, person in charge, recipient or a current member of the borrower org
    can't process the reservation as an operator."""
    if user_id in (r.applicant_id, r.person_in_charge_id, r.recipient_id):
        return True
    member = db.scalar(
        select(Membership.id).where(
            Membership.user_id == user_id, Membership.organization_id == r.borrower_org_id
        )
    )
    return member is not None


def get_for_provider(db: Session, provider_id: int, reservation_id: int) -> Reservation:
    """The reservation, row-locked so two operators can't decide it at once. 404 if it isn't
    this provider's (AUTH-PERM-12)."""
    r = db.scalar(
        select(Reservation)
        .where(Reservation.id == reservation_id, Reservation.provider_id == provider_id)
        .with_for_update()
    )
    if r is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    return r


def _decide(
    db: Session, r: Reservation, operator_id: int, to: TransactionStatus, now: datetime
) -> bool:
    """Shared checks for approve/reject. False when it's a retry of the same decision."""
    if is_party(db, r, operator_id):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "You can't review this reservation because you're part of it (BR-03). "
            "Ask another operator.",
        )
    if r.status == to:
        return False  # same request sent twice: keep the first result (NFR-QUALITY-01)
    if not can_transition(r.status, to):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Reservation is already {r.status}")
    if now >= r.approval_deadline:  # judged now, even if the expiry job hasn't run (RES-STATE-04)
        raise HTTPException(status.HTTP_409_CONFLICT, "The approval deadline has passed")
    return True


def approve(db: Session, r: Reservation, operator_id: int, now: datetime) -> None:
    """RES-REQUEST-07: pending approval -> confirmed. Assignments were made at creation."""
    if not _decide(db, r, operator_id, TransactionStatus.CONFIRMED, now):
        return
    r.status = TransactionStatus.CONFIRMED
    record_event(db, r.id, LoanEventKind.APPROVED, operator_id)
    notify(
        db,
        user_id=r.person_in_charge_id,
        event_type="reservation.approved",
        event_key=f"reservation:{r.id}:approved",
        title=f"Reservation {r.number} was approved",
        link=f"/reservations/{r.id}",
    )


def reject(db: Session, r: Reservation, operator_id: int, reason: str, now: datetime) -> None:
    """RES-REQUEST-07: pending approval -> rejected with a reason; the assets are freed."""
    if not _decide(db, r, operator_id, TransactionStatus.REJECTED, now):
        return
    r.status = TransactionStatus.REJECTED
    release_assignments(db, r.id, now)
    record_event(db, r.id, LoanEventKind.REJECTED, operator_id, reason)
    notify(
        db,
        user_id=r.person_in_charge_id,
        event_type="reservation.rejected",
        event_key=f"reservation:{r.id}:rejected",
        # The reason stays out of the title: titles go out by email, which may only carry an
        # event notice + link (BR-MAIL-01). The borrower reads the reason after logging in.
        title=f"Reservation {r.number} was rejected",
        link=f"/reservations/{r.id}",
    )
