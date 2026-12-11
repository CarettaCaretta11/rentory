"""Deleting your own account (D9: AUTH-USER-15..20, BR-ACCOUNT-02). Owner: Dat.

A request is refused while something would be left without an owner: items still out on a
personal reservation, a club the user owns, a provider where they are the only Provider
Admin or the last operator who may process an open reservation, or being the only Platform
Admin. `check()` lists these, and what an accepted request will do.

An accepted request (re-auth action `auth.withdrawal`, target = the user id) does this in one
transaction: personal reservations before pickup are cancelled, the user leaves every club and
provider (open club reservations they were in charge of go to the Owner), pending organization
applications are cancelled, every session ends, and the account becomes Withdrawal pending
for 720 hours.

Until that deadline the user can still log in, but only to cancel the deletion (or log out);
every other endpoint answers 401. Cancelling restores the account and its personal
organization only: memberships, roles and cancelled reservations do not come back. From the
deadline on, login and password reset are refused and the account is Deletion in progress.
Erasing the data itself (SRS 4.17) is not built: docs/decisions.md #5.
"""

from datetime import timedelta

from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.auth.models import AccountState, User, UserSession
from app.auth.schemas import WithdrawalCheck
from app.auth.service import consume_reauth, end_device_trust, withdrawal_expired
from app.core.config import settings
from app.core.time import KST, utcnow
from app.loans.models import LoanEventKind
from app.loans.service import record_event, release_assignments
from app.loans.state import TransactionStatus
from app.notifications.service import queue_email
from app.orgs.members import _hand_over_to_owner
from app.orgs.models import Membership, Organization, OrgKind, OrgStatus, OwnershipTransfer, Role
from app.orgs.service import cancel_pending_applications, get_personal_org
from app.orgs.staff import _admin_count, _check_operators_remain
from app.reservations.models import Reservation

GRACE = timedelta(hours=720)  # BR-ACCOUNT-02
REAUTH_ACTION = "auth.withdrawal"
UNRESOLVED = (
    TransactionStatus.ON_LOAN,
    TransactionStatus.PARTIALLY_RETURNED,
    TransactionStatus.AWAITING_INSPECTION,
)
BEFORE_PICKUP = (TransactionStatus.PENDING_APPROVAL, TransactionStatus.CONFIRMED)


def _personal_numbers(db: Session, user_id: int, statuses) -> list[str]:
    personal = get_personal_org(db, user_id)
    if personal is None:
        return []
    return list(
        db.scalars(
            select(Reservation.number)
            .where(Reservation.borrower_org_id == personal.id, Reservation.status.in_(statuses))
            .order_by(Reservation.number)
        )
    )


def _shared_memberships(db: Session, user_id: int) -> list[tuple[Membership, Organization]]:
    """The user's memberships in clubs and providers (not the personal organization)."""
    rows = db.execute(
        select(Membership, Organization)
        .join(Organization, Organization.id == Membership.organization_id)
        .where(Membership.user_id == user_id, Organization.kind != OrgKind.PERSONAL)
        .order_by(Organization.name, Organization.id)
    ).all()
    return [(m, org) for m, org in rows]


def blockers(db: Session, user: User) -> list[str]:
    """What the user has to settle first (AUTH-USER-16). Empty = the request is accepted."""
    out: list[str] = []
    still_out = _personal_numbers(db, user.id, UNRESOLVED)
    if still_out:
        out.append(
            f"Items are still out on your personal reservations: {', '.join(still_out)}. "
            "Return them and wait for the inspection."
        )
    for m, org in _shared_memberships(db, user.id):
        if org.status != OrgStatus.ACTIVE:
            continue
        if org.kind == OrgKind.GROUP:
            if m.role == Role.OWNER:
                out.append(f"You own {org.name}. Transfer the ownership or close it first.")
        elif m.role == Role.PROVIDER_ADMIN and _admin_count(db, org.id) == 1:
            out.append(
                f"You are the only Provider Admin of {org.name}. "
                "Make someone else Provider Admin or close it first."
            )
        else:
            try:
                _check_operators_remain(db, org.id, removed_user_id=user.id)
            except HTTPException as e:
                out.append(f"{org.name}: {e.detail}")
    if user.is_platform_admin:
        others = db.scalar(
            select(func.count())
            .select_from(User)
            .where(
                User.is_platform_admin,
                User.id != user.id,
                User.account_state == AccountState.ACTIVE,
            )
        )
        if not others:
            out.append("You are the only Platform Admin. Hand the role to someone else first.")
    return out


def check(db: Session, user: User) -> WithdrawalCheck:
    """What the confirmation page shows before the request (AUTH-USER-15/16)."""
    return WithdrawalCheck(
        blockers=blockers(db, user),
        will_cancel=_personal_numbers(db, user.id, BEFORE_PICKUP),
        will_leave=[
            org.name
            for _, org in _shared_memberships(db, user.id)
            if org.status == OrgStatus.ACTIVE
        ],
        grace_hours=int(GRACE.total_seconds() // 3600),
    )


def _end_sessions(db: Session, user_id: int, now) -> None:
    db.execute(
        update(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )


def request_withdrawal(db: Session, sess: UserSession, user_id: int) -> User:
    """Accept the request and start the grace period (AUTH-USER-17). Does not commit."""
    user = db.scalar(select(User).where(User.id == user_id).with_for_update())
    problems = blockers(db, user)  # re-checked on the latest data, inside the transaction
    if problems:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Your account can't be deleted yet. " + " ".join(problems),
        )
    consume_reauth(db, sess, REAUTH_ACTION, str(user.id))

    now = utcnow()
    personal = get_personal_org(db, user.id)
    if personal is not None:
        for r in db.scalars(
            select(Reservation)
            .where(
                Reservation.borrower_org_id == personal.id,
                Reservation.status.in_(BEFORE_PICKUP),
            )
            .order_by(Reservation.number)
            .with_for_update()
        ).all():
            r.status = TransactionStatus.CANCELLED
            release_assignments(db, r.id, now)
            record_event(
                db, r.id, LoanEventKind.CANCELLED, user.id, "The borrower deleted their account"
            )

    for m, org in _shared_memberships(db, user.id):
        if org.kind == OrgKind.GROUP and org.status == OrgStatus.ACTIVE:
            _hand_over_to_owner(db, org, user.id, user.id, "deleted their account")
        db.execute(
            update(OwnershipTransfer)
            .where(
                OwnershipTransfer.organization_id == org.id,
                OwnershipTransfer.to_user_id == user.id,
                OwnershipTransfer.accepted_at.is_(None),
                OwnershipTransfer.closed_at.is_(None),
            )
            .values(closed_at=now)
        )
        db.delete(m)
    cancel_pending_applications(db, user.id)

    user.is_platform_admin = False
    user.account_state = AccountState.WITHDRAWAL_PENDING
    user.withdrawal_deadline = now + GRACE
    _end_sessions(db, user.id, now)
    end_device_trust(db, user.id)
    deadline = user.withdrawal_deadline.astimezone(KST).strftime("%d %b %Y, %H:%M KST")
    queue_email(
        db,
        to_email=user.email,
        subject="[Rentory] Your account is scheduled for deletion",
        body=(
            f"You asked to delete your Rentory account. It stays recoverable until {deadline} "
            "(720 hours). After that it can't be restored.\n\n"
            f"To keep the account, log in at {settings.frontend_url}/login before then and "
            'choose "Keep my account". Your club and provider memberships and cancelled '
            "reservations are not restored.\n\n"
            "If this wasn't you, log in, keep the account and change your password.\n"
        ),
    )
    db.flush()
    return user


def cancel_withdrawal(db: Session, user_id: int) -> User:
    """Keep the account after all (AUTH-USER-19). The router then issues a new session.

    Does not commit. Every existing session ends, so only the new one is left.
    """
    user = db.scalar(select(User).where(User.id == user_id).with_for_update())
    now = utcnow()
    if user.account_state != AccountState.WITHDRAWAL_PENDING or withdrawal_expired(user, now):
        raise HTTPException(status.HTTP_409_CONFLICT, "This account can't be restored.")
    user.account_state = AccountState.ACTIVE
    user.withdrawal_deadline = None
    _end_sessions(db, user.id, now)
    queue_email(
        db,
        to_email=user.email,
        subject="[Rentory] Your account was restored",
        body=(
            "The deletion of your Rentory account was cancelled, and you can use it again.\n\n"
            "Club and provider memberships you had before are not restored; ask to be "
            "invited again.\n\nIf this wasn't you, change your password now.\n"
        ),
    )
    db.flush()
    return user
