"""Ownership transfer (S7: ORG-MEMBER-05, BR-ORG-03).

The Owner offers ownership to another member of a group organization; the member accepts within
7 days. Both confirm with their password (SEC-POLICY-14). On acceptance the member becomes the
Owner and the previous Owner an Admin. Only one offer is pending per organization: a new offer
replaces it. Everything is re-checked at acceptance, not when the offer was made.
"""

from datetime import timedelta

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.auth.models import AccountState, User, UserSession
from app.auth.service import consume_reauth
from app.core.time import utcnow
from app.notifications.service import notify
from app.orgs.members import _lock_group
from app.orgs.models import Membership, Organization, OrgStatus, OwnershipTransfer, Role
from app.orgs.schemas import OrgOut, OwnershipOfferForMe, OwnershipTransferOut

TRANSFER_TTL = timedelta(days=7)

# Re-auth actions. Offer target: "<org id>:<user id>"; accept target: the offer id.
REAUTH_OFFER = "org.owner.transfer"
REAUTH_ACCEPT = "org.owner.accept"


def _pending(now):
    return (
        OwnershipTransfer.accepted_at.is_(None),
        OwnershipTransfer.closed_at.is_(None),
        OwnershipTransfer.expires_at > now,
    )


def _recipient_is_member():
    return (Membership.organization_id == OwnershipTransfer.organization_id) & (
        Membership.user_id == OwnershipTransfer.to_user_id
    )


def _membership(db: Session, org_id: int, user_id: int | None) -> Membership | None:
    return db.scalar(
        select(Membership).where(
            Membership.organization_id == org_id, Membership.user_id == user_id
        )
    )


def _lock_as_owner(db: Session, org_id: int, actor: Membership) -> Organization:
    org = _lock_group(db, org_id, actor)
    if actor.role != Role.OWNER:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the Owner can transfer ownership.")
    return org


def pending_transfer(db: Session, org_id: int) -> OwnershipTransferOut | None:
    t = db.scalar(
        select(OwnershipTransfer)
        .join(Membership, _recipient_is_member())
        .where(OwnershipTransfer.organization_id == org_id, *_pending(utcnow()))
        .options(selectinload(OwnershipTransfer.to_user))
    )
    if t is None:
        return None
    return OwnershipTransferOut(
        id=t.id,
        to_user_id=t.to_user_id,
        to_name=t.to_user.name,
        created_at=t.created_at,
        expires_at=t.expires_at,
    )


def offer_ownership(
    db: Session, sess: UserSession, org_id: int, actor: Membership, user_id: int
) -> OwnershipTransferOut:
    org = _lock_as_owner(db, org_id, actor)
    if user_id == actor.user_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "You are already the Owner.")
    target = db.scalar(
        select(User)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.organization_id == org_id, User.id == user_id)
    )
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This person isn't a member.")
    if target.account_state != AccountState.ACTIVE:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{target.name}'s account is being closed.")
    consume_reauth(db, sess, REAUTH_OFFER, f"{org_id}:{user_id}")

    now = utcnow()
    for previous in db.scalars(
        select(OwnershipTransfer).where(OwnershipTransfer.organization_id == org_id, *_pending(now))
    ):
        previous.closed_at = now
    db.add(
        OwnershipTransfer(
            organization_id=org_id,
            from_user_id=actor.user_id,
            to_user_id=user_id,
            created_at=now,
            expires_at=now + TRANSFER_TTL,
        )
    )
    owner = db.get(User, actor.user_id)
    notify(
        db,
        user_id=user_id,
        event_type="org.ownership.offered",
        title=f"{owner.name} wants to make you the Owner of {org.name}.",
        link="/orgs",
    )
    db.flush()
    return pending_transfer(db, org_id)


def cancel_offer(db: Session, org_id: int, actor: Membership) -> None:
    _lock_as_owner(db, org_id, actor)
    t = db.scalar(
        select(OwnershipTransfer).where(
            OwnershipTransfer.organization_id == org_id, *_pending(utcnow())
        )
    )
    if t is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "There is no pending offer.")
    t.closed_at = utcnow()


def my_offers(db: Session, user: User) -> list[OwnershipOfferForMe]:
    rows = db.execute(
        select(OwnershipTransfer, Organization)
        .join(Organization, Organization.id == OwnershipTransfer.organization_id)
        .join(Membership, _recipient_is_member())
        .where(
            OwnershipTransfer.to_user_id == user.id,
            Organization.status == OrgStatus.ACTIVE,
            *_pending(utcnow()),
        )
        .options(selectinload(OwnershipTransfer.from_user))
        .order_by(OwnershipTransfer.created_at.desc())
    ).all()
    return [
        OwnershipOfferForMe(
            id=t.id,
            org=OrgOut.model_validate(org),
            from_name=t.from_user.name if t.from_user else None,
            expires_at=t.expires_at,
        )
        for t, org in rows
    ]


def _my_offer(db: Session, user: User, transfer_id: int) -> tuple[OwnershipTransfer, Organization]:
    """Locks the organization, then the offer: the same order as offering and cancelling."""
    t = db.get(OwnershipTransfer, transfer_id)
    if t is None or t.to_user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    org = db.scalar(
        select(Organization)
        .where(Organization.id == t.organization_id)
        .with_for_update(key_share=True)
    )
    t = db.scalar(
        select(OwnershipTransfer)
        .where(OwnershipTransfer.id == transfer_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if t.accepted_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "This offer was already accepted.")
    if t.closed_at is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This offer was cancelled, declined or replaced."
        )
    if t.expires_at <= utcnow():
        raise HTTPException(status.HTTP_409_CONFLICT, "This offer has expired.")
    return t, org


def accept_offer(db: Session, sess: UserSession, user: User, transfer_id: int) -> Membership:
    t, org = _my_offer(db, user, transfer_id)
    if org.status != OrgStatus.ACTIVE:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{org.name} is no longer active.")
    mine = _membership(db, org.id, user.id)
    if mine is None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"You are no longer a member of {org.name}.")
    owner = _membership(db, org.id, t.from_user_id)
    if owner is None or owner.role != Role.OWNER:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "The person who made this offer is no longer the Owner.",
        )
    if user.account_state != AccountState.ACTIVE:
        raise HTTPException(status.HTTP_409_CONFLICT, "Your account is being closed.")
    consume_reauth(db, sess, REAUTH_ACCEPT, transfer_id)

    owner.role = Role.ADMIN
    mine.role = Role.OWNER
    t.accepted_at = utcnow()
    notify(
        db,
        user_id=owner.user_id,
        event_type="org.ownership.accepted",
        title=f"{user.name} is now the Owner of {org.name}. You are an Admin.",
        link="/orgs",
    )
    db.flush()
    return mine


def decline_offer(db: Session, user: User, transfer_id: int) -> None:
    t, org = _my_offer(db, user, transfer_id)
    t.closed_at = utcnow()
    if t.from_user_id is not None:
        notify(
            db,
            user_id=t.from_user_id,
            event_type="org.ownership.declined",
            title=f"{user.name} declined to become the Owner of {org.name}.",
            link="/orgs",
        )
