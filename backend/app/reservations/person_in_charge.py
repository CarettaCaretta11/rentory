"""Change the person in charge of a reservation (L10: RES-REQUEST-08, BR-RES-03, ORG-MEMBER-08).

The person in charge starts as the applicant. While the reservation is still open, the Owner, an
Admin or the current person in charge can hand it to another active Owner, Admin or Editor of
the same borrower organization. The change is recorded in the reservation's history (previous
and new person, actor, time) and the new person in charge is notified.

BR-03 / ORG-ADMIN-08 can't be affected: every candidate is already a member of the borrower
organization, so already a party, and the set of operators who may process it stays the same.
"""

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.models import AccountState, User
from app.loans.models import LoanEventKind
from app.loans.service import record_event
from app.loans.state import TransactionStatus
from app.notifications.service import notify
from app.orgs.models import CAN_BORROW, Membership, Role
from app.reservations.borrower import _find_reservation
from app.reservations.models import Reservation
from app.reservations.schemas import ChargeCandidate

OPEN = (
    TransactionStatus.PENDING_APPROVAL,
    TransactionStatus.CONFIRMED,
    TransactionStatus.ON_LOAN,
    TransactionStatus.PARTIALLY_RETURNED,
    TransactionStatus.AWAITING_INSPECTION,
)


def can_change(membership: Membership, r: Reservation) -> bool:
    return r.status in OPEN and (
        membership.role in (Role.OWNER, Role.ADMIN) or membership.user_id == r.person_in_charge_id
    )


def _editing_members(db: Session, org_id: int):
    return db.execute(
        select(User, Membership.role)
        .join(Membership, Membership.user_id == User.id)
        .where(
            Membership.organization_id == org_id,
            Membership.role.in_(CAN_BORROW),
            User.account_state == AccountState.ACTIVE,
        )
        .order_by(User.name, User.id)
    ).all()


def _reservation(db: Session, membership: Membership, ref: str, *, lock: bool) -> Reservation:
    r = _find_reservation(db, membership.organization_id, ref, lock=lock)
    if r is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    return r


def candidates(db: Session, membership: Membership, ref: str) -> list[ChargeCandidate]:
    r = _reservation(db, membership, ref, lock=False)
    return [
        ChargeCandidate(
            user_id=u.id, name=u.name, role=role, is_current=u.id == r.person_in_charge_id
        )
        for u, role in _editing_members(db, membership.organization_id)
    ]


def change_person_in_charge(
    db: Session, membership: Membership, ref: str, user_id: int
) -> Reservation:
    """Does not commit. 403 without the right, 409 when the reservation is no longer open or
    nothing changes, 422 when the person isn't an active editing member."""
    r = _reservation(db, membership, ref, lock=True)
    if r.status not in OPEN:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This reservation is finished, so its person in charge can't change any more.",
        )
    if not can_change(membership, r):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Only the Owner, an Admin or the current person in charge can change this.",
        )
    if user_id == r.person_in_charge_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "They are already in charge.")
    eligible = {u.id: u for u, _ in _editing_members(db, membership.organization_id)}
    new = eligible.get(user_id)
    if new is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Pick an active Owner, Admin or Editor of this organization.",
        )
    previous = db.get(User, r.person_in_charge_id) if r.person_in_charge_id else None
    r.person_in_charge_id = new.id
    record_event(
        db,
        r.id,
        LoanEventKind.PERSON_IN_CHARGE_CHANGED,
        membership.user_id,
        f"{previous.name if previous else 'nobody'} → {new.name}",
    )
    notify(
        db,
        user_id=new.id,
        event_type="reservation.person_in_charge",
        title=f"You are now in charge of reservation {r.number}.",
        link=f"/reservations/{r.id}",
    )
    if previous is not None and previous.id != membership.user_id:
        notify(
            db,
            user_id=previous.id,
            event_type="reservation.person_in_charge",
            title=f"{new.name} is now in charge of reservation {r.number} instead of you.",
            link=f"/reservations/{r.id}",
            send_email=False,
        )
    db.flush()
    return r
