"""Close (terminate) an organization (S8: BR-ORG-01/02, ORG-MANAGE-07/08, ORG-PROVIDER-07/08).
Owner: Son (built by Kamran).

A group organization's Owner, or a provider's Provider Admin, closes it after re-authenticating
(action `org.terminate`, target "<org id>"), typing its name to confirm and giving a reason of
1-500 characters. It is refused while any loan of the organization (as borrower or as provider)
is unresolved after pickup; the refusal lists them (ORG-MANAGE-07). Otherwise, in one
transaction:
- reservations before pickup are cancelled and their units released, each person in charge is
  notified;
- a group's pending invitations and ownership offers end;
- a provider stops being public;
- the organization becomes Terminated (who, when, why are kept) and every member is notified.

A terminated organization is never restored (BR-ORG-02). Existing access rules already hide it:
membership checks, browsing and reservation intake only accept active organizations. Its past
reservations stay in the other side's history. A personal organization closes only with its
account (D9), so it can't be terminated here.
"""

from fastapi import HTTPException, status
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.auth.models import User, UserSession
from app.auth.service import consume_reauth
from app.core.time import utcnow
from app.loans.models import LoanEventKind
from app.loans.service import record_event, release_assignments
from app.loans.state import TransactionStatus
from app.notifications.service import notify
from app.orgs.models import (
    Invitation,
    Membership,
    Organization,
    OrgKind,
    OrgStatus,
    OwnershipTransfer,
)
from app.orgs.schemas import TerminationCheck, TerminationOut
from app.reservations.models import Reservation

REAUTH_ACTION = "org.terminate"
UNRESOLVED = (
    TransactionStatus.ON_LOAN,
    TransactionStatus.PARTIALLY_RETURNED,
    TransactionStatus.AWAITING_INSPECTION,
)
BEFORE_PICKUP = (TransactionStatus.PENDING_APPROVAL, TransactionStatus.CONFIRMED)


def _involving(org_id: int):
    return or_(Reservation.borrower_org_id == org_id, Reservation.provider_id == org_id)


def _numbers(db: Session, org_id: int, statuses) -> list[str]:
    return list(
        db.scalars(
            select(Reservation.number)
            .where(_involving(org_id), Reservation.status.in_(statuses))
            .order_by(Reservation.number)
        )
    )


def check(db: Session, org: Organization) -> TerminationCheck:
    return TerminationCheck(
        blocking=_numbers(db, org.id, UNRESOLVED), will_cancel=_numbers(db, org.id, BEFORE_PICKUP)
    )


def terminate(
    db: Session, sess: UserSession, actor: User, org_id: int, reason: str, confirm_name: str
) -> TerminationOut:
    """Does not commit. The router has checked the role (Owner / Provider Admin)."""
    org = db.scalar(select(Organization).where(Organization.id == org_id).with_for_update())
    if org is None or org.status != OrgStatus.ACTIVE:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    if org.kind == OrgKind.PERSONAL:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Your personal organization closes only when your account is deleted.",
        )
    if confirm_name.strip() != org.name:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f'Type the name exactly as shown ("{org.name}") to confirm.',
        )
    consume_reauth(db, sess, REAUTH_ACTION, str(org.id))

    blocking = _numbers(db, org.id, UNRESOLVED)
    if blocking:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{org.name} can't be closed while items are still out: {', '.join(blocking)}. "
            "Close it after they are returned and inspected.",
        )

    now = utcnow()
    cancelled = db.scalars(
        select(Reservation)
        .where(_involving(org.id), Reservation.status.in_(BEFORE_PICKUP))
        .order_by(Reservation.number)
        .with_for_update()
    ).all()
    for r in cancelled:
        r.status = TransactionStatus.CANCELLED
        release_assignments(db, r.id, now)
        record_event(
            db, r.id, LoanEventKind.CANCELLED, actor.id, f"{org.name} was closed: {reason}"
        )
        notify(
            db,
            user_id=r.person_in_charge_id,
            event_type="reservation.cancelled",
            event_key=f"reservation:{r.id}:cancelled",
            title=f"Reservation {r.number} was cancelled because {org.name} was closed.",
            link=f"/reservations/{r.id}",
        )

    if org.kind == OrgKind.GROUP:
        db.execute(
            update(Invitation)
            .where(
                Invitation.organization_id == org.id,
                Invitation.accepted_at.is_(None),
                Invitation.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        db.execute(
            update(OwnershipTransfer)
            .where(
                OwnershipTransfer.organization_id == org.id,
                OwnershipTransfer.accepted_at.is_(None),
                OwnershipTransfer.closed_at.is_(None),
            )
            .values(closed_at=now)
        )
    org.is_public = False
    org.status = OrgStatus.TERMINATED
    org.terminated_at, org.terminated_by_id, org.termination_reason = now, actor.id, reason

    members = db.scalars(select(Membership.user_id).where(Membership.organization_id == org.id))
    for user_id in members:
        notify(
            db,
            user_id=user_id,
            event_type="org.terminated",
            event_key=f"org:{org.id}:terminated",
            title=f"{org.name} was closed by {actor.name}.",
        )
    db.flush()
    return TerminationOut(cancelled=[r.number for r in cancelled])
