"""Group members and invitations (S3: ORG-MEMBER-01..04/06/09, BR-ORG-03, BR-ACCESS-01).

Who may do what (BR-ACCESS-01): an Admin invites, re-roles and removes Editors and Viewers;
the Owner also does so for Admins. Nobody becomes Owner here (that is a transfer, S7), and a
personal organization has no other members.

Invitations are tied to an email, an organization and a role. Only the logged-in account with
that email can accept, once, within 7 days. Reissuing to the same email revokes the previous
invitation: at most 3 per 60 minutes, 60 seconds apart. Acceptance re-checks the inviter's
current role, the organization's status and BR-03.

Role changes and removals need a fresh re-authentication (SEC-POLICY-14). Open reservations of
someone who stops being an editing member pass to the Owner (BR-ORG-02, ORG-MEMBER-08).
"""

from datetime import timedelta

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.auth.models import AccountState, User, UserSession
from app.auth.service import consume_reauth, is_allowed_email, normalize_email
from app.core.config import settings
from app.core.time import utcnow
from app.loans.models import LoanEventKind
from app.loans.service import is_party, record_event
from app.notifications.service import notify, queue_email
from app.orgs.models import (
    PROVIDER_ROLES,
    Invitation,
    Membership,
    Organization,
    OrgKind,
    OrgStatus,
    OwnershipTransfer,
    Role,
)
from app.orgs.schemas import InvitationForMe, InvitationOut, Member, OrgOut
from app.orgs.staff import OPEN
from app.reservations.models import Reservation

INVITATION_TTL = timedelta(days=7)
REISSUE_INTERVAL = timedelta(seconds=60)
REISSUE_WINDOW = timedelta(minutes=60)
REISSUE_MAX = 3  # including the first invitation

# Re-auth actions; the target is "<org id>:<user id>".
REAUTH_ROLE = "org.member.role"
REAUTH_REMOVE = "org.member.remove"

ROLE_LABEL = {
    Role.OWNER: "Owner",
    Role.ADMIN: "Admin",
    Role.EDITOR: "Editor",
    Role.VIEWER: "Viewer",
}
MANAGEABLE = {
    Role.OWNER: {Role.ADMIN, Role.EDITOR, Role.VIEWER},
    Role.ADMIN: {Role.EDITOR, Role.VIEWER},
}


def _may_manage(actor_role: Role, role: Role) -> bool:
    return role in MANAGEABLE.get(actor_role, set())


def _forbid_unless_may_manage(actor: Membership, *roles: Role) -> None:
    if not all(_may_manage(actor.role, r) for r in roles):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Only the Owner can invite, change or remove Admins.",
        )


def _lock_group(db: Session, org_id: int, actor: Membership) -> Organization:
    """Locks the organization, then re-reads the actor's role: it may have changed while this
    request waited for the lock."""
    # NO KEY UPDATE: serializes member changes without blocking new reservations' FK checks.
    org = db.scalar(
        select(Organization).where(Organization.id == org_id).with_for_update(key_share=True)
    )
    if org.kind != OrgKind.GROUP:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "A personal organization can't have other members."
        )
    current = db.scalar(
        select(Membership)
        .where(Membership.id == actor.id)
        .execution_options(populate_existing=True)
    )
    if current is None or org.status != OrgStatus.ACTIVE:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    if current.role not in MANAGEABLE:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient role")
    return org


# --- Members ---------------------------------------------------------------------------------


def list_members(db: Session, org_id: int) -> list[Member]:
    rows = db.execute(
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(Membership.organization_id == org_id)
        .order_by(Membership.created_at, User.id)
    ).all()
    order = {Role.OWNER: 0, Role.ADMIN: 1, Role.EDITOR: 2, Role.VIEWER: 3}
    members = [
        Member(user_id=u.id, name=u.name, email=u.email, role=m.role, since=m.created_at)
        for m, u in rows
    ]
    return sorted(members, key=lambda m: order[m.role])


def _target(db: Session, org_id: int, actor: Membership, user_id: int) -> Membership:
    m = db.scalar(
        select(Membership).where(
            Membership.organization_id == org_id, Membership.user_id == user_id
        )
    )
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This person isn't a member.")
    if m.user_id == actor.user_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You can't change your own membership.")
    if m.role == Role.OWNER:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "The Owner changes only by transferring ownership."
        )
    return m


def change_member_role(
    db: Session, sess: UserSession, org_id: int, actor: Membership, user_id: int, role: Role
) -> Member:
    org = _lock_group(db, org_id, actor)
    m = _target(db, org_id, actor, user_id)
    _forbid_unless_may_manage(actor, m.role, role)
    consume_reauth(db, sess, REAUTH_ROLE, f"{org_id}:{user_id}")
    if m.role == role:
        raise HTTPException(status.HTTP_409_CONFLICT, f"They are already {ROLE_LABEL[role]}.")
    if role == Role.VIEWER:
        _hand_over_to_owner(db, org, user_id, sess.user_id, "now a Viewer")
    m.role = role
    notify(
        db,
        user_id=user_id,
        event_type="org.member.role",
        title=f"{org.name}: your role is now {ROLE_LABEL[role]}.",
        link="/orgs",
    )
    db.flush()
    user = db.get(User, user_id)
    return Member(user_id=user.id, name=user.name, email=user.email, role=role, since=m.created_at)


def remove_member(
    db: Session, sess: UserSession, org_id: int, actor: Membership, user_id: int
) -> None:
    org = _lock_group(db, org_id, actor)
    m = _target(db, org_id, actor, user_id)
    _forbid_unless_may_manage(actor, m.role)
    consume_reauth(db, sess, REAUTH_REMOVE, f"{org_id}:{user_id}")
    _hand_over_to_owner(db, org, user_id, sess.user_id, "removed from the organization")
    # An ownership offer to them ends with their membership, so rejoining doesn't revive it.
    for offer in db.scalars(
        select(OwnershipTransfer).where(
            OwnershipTransfer.organization_id == org_id,
            OwnershipTransfer.to_user_id == user_id,
            OwnershipTransfer.accepted_at.is_(None),
            OwnershipTransfer.closed_at.is_(None),
        )
    ):
        offer.closed_at = utcnow()
    db.delete(m)
    notify(
        db,
        user_id=user_id,
        event_type="org.member.removed",
        title=f"You were removed from {org.name}.",
    )
    db.flush()


def _hand_over_to_owner(
    db: Session, org: Organization, user_id: int, actor_id: int, why: str
) -> None:
    """BR-ORG-02: someone who can no longer edit stops being in charge of open reservations;
    without another choice, the Owner takes them over. Recorded and notified (ORG-MEMBER-08)."""
    reservations = db.scalars(
        select(Reservation)
        .where(
            Reservation.borrower_org_id == org.id,
            Reservation.person_in_charge_id == user_id,
            Reservation.status.in_(OPEN),
        )
        .order_by(Reservation.number)
        .with_for_update()
    ).all()
    if not reservations:
        return
    owner = db.scalar(
        select(User)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.organization_id == org.id, Membership.role == Role.OWNER)
    )
    if owner is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{org.name} has no Owner to take over their open reservations.",
        )
    previous = db.get(User, user_id)
    for r in reservations:
        r.person_in_charge_id = owner.id
        record_event(
            db,
            r.id,
            LoanEventKind.PERSON_IN_CHARGE_CHANGED,
            actor_id,
            f"{previous.name} → {owner.name} ({previous.name} {why})",
        )
    numbers = ", ".join(r.number for r in reservations)
    notify(
        db,
        user_id=owner.id,
        event_type="reservation.person_in_charge",
        title=f"{org.name}: you are now in charge of {numbers}.",
        link="/reservations",
    )


# --- Invitations -----------------------------------------------------------------------------


def _pending(now):
    return (
        Invitation.accepted_at.is_(None),
        Invitation.revoked_at.is_(None),
        Invitation.expires_at > now,
    )


def list_invitations(db: Session, org_id: int) -> list[InvitationOut]:
    rows = db.scalars(
        select(Invitation)
        .where(Invitation.organization_id == org_id, *_pending(utcnow()))
        .options(selectinload(Invitation.invited_by))
        .order_by(Invitation.created_at.desc())
    ).all()
    return [_invitation_out(i) for i in rows]


def _invitation_out(i: Invitation) -> InvitationOut:
    return InvitationOut(
        id=i.id,
        email=i.email,
        role=i.role,
        invited_by=i.invited_by.name if i.invited_by else None,
        created_at=i.created_at,
        expires_at=i.expires_at,
    )


def invite(
    db: Session, org_id: int, actor: Membership, raw_email: str, role: Role
) -> InvitationOut:
    org = _lock_group(db, org_id, actor)
    _forbid_unless_may_manage(actor, role)
    email = _invitable_email(db, org_id, raw_email)
    now = utcnow()
    replaced = db.scalars(
        select(Invitation).where(
            Invitation.organization_id == org_id, Invitation.email == email, *_pending(now)
        )
    ).all()
    # Replacing is cancelling: an Admin can't override the Owner's invitation of an Admin.
    _forbid_unless_may_manage(actor, *(previous.role for previous in replaced))
    _check_reissue_limits(db, org_id, email, now)
    for previous in replaced:
        previous.revoked_at = now

    inviter = db.get(User, actor.user_id)
    invitation = Invitation(
        organization_id=org_id,
        email=email,
        role=role,
        invited_by=inviter,
        created_at=now,
        expires_at=now + INVITATION_TTL,
    )
    db.add(invitation)
    db.flush()
    _send_invitation(db, org, invitation, inviter)
    return _invitation_out(invitation)


def _invitable_email(db: Session, org_id: int, raw_email: str) -> str:
    """The normalized address, if it is a KAIST one that isn't already a member's."""
    email = normalize_email(raw_email)
    if not is_allowed_email(email):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Use a KAIST email address (@kaist.ac.kr)."
        )
    member = db.scalar(
        select(User.name)
        .join(Membership, Membership.user_id == User.id)
        .where(User.email == email, Membership.organization_id == org_id)
    )
    if member is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{member} is already a member.")
    return email


def _check_reissue_limits(db: Session, org_id: int, email: str, now) -> None:
    """BR-ORG-03: 60 seconds apart, at most 3 per 60 minutes (the first one included)."""
    recent = db.scalars(
        select(Invitation.created_at)
        .where(
            Invitation.organization_id == org_id,
            Invitation.email == email,
            Invitation.created_at > now - REISSUE_WINDOW,
        )
        .order_by(Invitation.created_at.desc())
    ).all()
    if recent and recent[0] > now - REISSUE_INTERVAL:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "An invitation was just sent to this address. Wait a minute before sending another.",
        )
    if len(recent) >= REISSUE_MAX:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"This address got {REISSUE_MAX} invitations in the last hour. Try again later.",
        )


def _send_invitation(db: Session, org: Organization, i: Invitation, inviter: User) -> None:
    what = f"{inviter.name} invited you to join {org.name} on Rentory as {ROLE_LABEL[i.role]}."
    queue_email(
        db,
        to_email=i.email,
        subject=f"Invitation to join {org.name} on Rentory",
        body=(
            f"{what}\n\n"
            f"Log in (or sign up) with this email address, then open Organizations to accept:\n"
            f"{settings.frontend_url}/orgs\n\n"
            "The invitation is valid for 7 days. If you weren't expecting it, ignore this email."
        ),
    )
    user = db.scalar(
        select(User).where(User.email == i.email, User.account_state == AccountState.ACTIVE)
    )
    if user is not None:
        notify(
            db,
            user_id=user.id,
            event_type="org.invitation",
            event_key=f"invitation:{i.id}",
            title=what,
            link="/orgs",
            send_email=False,  # the invitation email above already went out
        )


def cancel_invitation(db: Session, org_id: int, actor: Membership, invitation_id: int) -> None:
    _lock_group(db, org_id, actor)
    i = db.scalar(
        select(Invitation).where(
            Invitation.id == invitation_id,
            Invitation.organization_id == org_id,
            *_pending(utcnow()),
        )
    )
    if i is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This invitation is no longer pending.")
    _forbid_unless_may_manage(actor, i.role)
    i.revoked_at = utcnow()


def my_invitations(db: Session, user: User) -> list[InvitationForMe]:
    rows = db.execute(
        select(Invitation, Organization)
        .join(Organization, Organization.id == Invitation.organization_id)
        .where(
            Invitation.email == user.email,
            Organization.status == OrgStatus.ACTIVE,
            *_pending(utcnow()),
        )
        .options(selectinload(Invitation.invited_by))
        .order_by(Invitation.created_at.desc())
    ).all()
    return [
        InvitationForMe(
            id=i.id,
            org=OrgOut.model_validate(org),
            role=i.role,
            invited_by=i.invited_by.name if i.invited_by else None,
            expires_at=i.expires_at,
        )
        for i, org in rows
    ]


def _my_invitation(db: Session, user: User, invitation_id: int) -> tuple[Invitation, Organization]:
    """Locks the organization, then the invitation: the same order as invite() and cancel()."""
    i = db.get(Invitation, invitation_id)
    if i is None or i.email != user.email:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    org = db.scalar(
        select(Organization)
        .where(Organization.id == i.organization_id)
        .with_for_update(key_share=True)
    )
    i = db.scalar(
        select(Invitation)
        .where(Invitation.id == invitation_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if i is None or org is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    return i, org


def accept_invitation(db: Session, user: User, invitation_id: int) -> Membership:
    """Explicit acceptance (ORG-MEMBER-02). Accepting the same invitation again changes nothing
    (ORG-MEMBER-03). Everything is re-checked now, not at issuance (ORG-MEMBER-04)."""
    i, org = _my_invitation(db, user, invitation_id)
    mine = db.scalar(
        select(Membership).where(
            Membership.organization_id == org.id, Membership.user_id == user.id
        )
    )
    if i.accepted_at is not None and i.accepted_by_id == user.id and mine is not None:
        return mine
    _check_still_valid(i)
    if org.status != OrgStatus.ACTIVE:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{org.name} is no longer active.")
    if mine is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"You are already a member of {org.name}.")
    inviter = (
        db.scalar(
            select(Membership).where(
                Membership.organization_id == org.id, Membership.user_id == i.invited_by_id
            )
        )
        if i.invited_by_id is not None
        else None
    )
    if inviter is None or not _may_manage(inviter.role, i.role):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "The person who invited you can no longer invite with this role. Ask the "
            "organization for a new invitation.",
        )
    _check_operators_remain_after_join(db, org.id, user.id)

    m = Membership(user_id=user.id, organization_id=org.id, role=i.role)
    db.add(m)
    i.accepted_at = utcnow()
    i.accepted_by_id = user.id
    notify(
        db,
        user_id=inviter.user_id,
        event_type="org.invitation.accepted",
        title=f"{user.name} joined {org.name} as {ROLE_LABEL[i.role]}.",
        link="/orgs",
    )
    db.flush()
    return m


def decline_invitation(db: Session, user: User, invitation_id: int) -> None:
    i, _ = _my_invitation(db, user, invitation_id)
    _check_still_valid(i)
    i.revoked_at = utcnow()


def _check_still_valid(i: Invitation) -> None:
    if i.accepted_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "This invitation was already used.")
    if i.revoked_at is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This invitation was cancelled or replaced by a newer one.",
        )
    if i.expires_at <= utcnow():
        raise HTTPException(status.HTTP_409_CONFLICT, "This invitation has expired.")


def _check_operators_remain_after_join(db: Session, org_id: int, user_id: int) -> None:
    """BR-03: a provider operator who joins becomes a party to this organization's open
    reservations at their provider; each one must keep an operator who isn't a party."""
    provider_ids = db.scalars(
        select(Membership.organization_id).where(
            Membership.user_id == user_id, Membership.role.in_(PROVIDER_ROLES)
        )
    ).all()
    if not provider_ids:
        return
    # Serializes with staff changes and new reservations at those providers.
    db.scalars(
        select(Organization.id)
        .where(Organization.id.in_(provider_ids))
        .order_by(Organization.id)
        .with_for_update()
    ).all()
    reservations = db.scalars(
        select(Reservation)
        .where(
            Reservation.borrower_org_id == org_id,
            Reservation.provider_id.in_(provider_ids),
            Reservation.status.in_(OPEN),
        )
        .order_by(Reservation.number)
    ).all()
    stuck = []
    for r in reservations:
        others = db.scalars(
            select(Membership.user_id)
            .join(User, User.id == Membership.user_id)
            .where(
                Membership.organization_id == r.provider_id,
                Membership.role.in_(PROVIDER_ROLES),
                Membership.user_id != user_id,
                User.account_state == AccountState.ACTIVE,
            )
        ).all()
        if not any(not is_party(db, r, uid) for uid in others):
            stuck.append(r.number)
    if stuck:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"You can't join yet: staff can't handle their own club's reservations, and nobody "
            f"else at your provider could process {', '.join(stuck)}. Ask your provider to add "
            "another operator first.",
        )
