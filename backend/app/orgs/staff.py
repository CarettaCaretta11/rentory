"""Provider staff management (S5: ORG-ADMIN-03..05, BR-ORG-02, BR-03, AUTH-SESSION-11).

Only the Provider Admin manages staff (the router checks the role), and every change needs a
fresh re-authentication. Rules:
- Only an existing, active account can be added, by email. Its roles elsewhere are kept.
- The provider always keeps at least one Provider Admin (BR-ORG-02).
- Every open transaction keeps at least one operator who isn't a party to it (BR-03,
  ORG-ADMIN-04/08), so nobody is removed if that would leave a reservation unprocessable.
- Any change to someone's provider role logs them out everywhere (AUTH-SESSION-11).
- Past operator records stay: loan events point at users, not at memberships (ORG-ADMIN-05).
"""

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.auth.models import AccountState, User, UserSession
from app.auth.service import consume_reauth, normalize_email
from app.core.time import utcnow
from app.loans.service import is_party
from app.loans.state import TransactionStatus
from app.notifications.service import notify
from app.orgs.models import Membership, Organization, Role
from app.orgs.schemas import StaffMember
from app.reservations.models import Reservation

# Re-auth actions; the target is "<provider id>:<user id>" (add: "<provider id>:<email>").
REAUTH_ADD = "provider.staff.add"
REAUTH_ROLE = "provider.staff.role"
REAUTH_REMOVE = "provider.staff.remove"

OPEN = (
    TransactionStatus.PENDING_APPROVAL,
    TransactionStatus.CONFIRMED,
    TransactionStatus.ON_LOAN,
    TransactionStatus.PARTIALLY_RETURNED,
    TransactionStatus.AWAITING_INSPECTION,
)
ROLE_LABEL = {Role.PROVIDER_ADMIN: "Provider Admin", Role.PROVIDER_OPERATOR: "Operator"}


def list_staff(db: Session, provider_id: int) -> list[StaffMember]:
    rows = db.execute(
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(Membership.organization_id == provider_id)
        .order_by(Membership.role, User.name, User.id)
    ).all()
    return [
        StaffMember(user_id=u.id, name=u.name, email=u.email, role=m.role, since=m.created_at)
        for m, u in rows
    ]


def _lock(db: Session, provider_id: int) -> Organization:
    """Lock the provider so two admins can't remove the last two admins at the same time."""
    return db.scalar(select(Organization).where(Organization.id == provider_id).with_for_update())


def _membership(db: Session, provider_id: int, user_id: int) -> Membership:
    m = db.scalar(
        select(Membership).where(
            Membership.organization_id == provider_id, Membership.user_id == user_id
        )
    )
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This person isn't on the staff.")
    return m


def _admin_count(db: Session, provider_id: int) -> int:
    return len(
        db.scalars(
            select(Membership.id).where(
                Membership.organization_id == provider_id,
                Membership.role == Role.PROVIDER_ADMIN,
            )
        ).all()
    )


def _log_out_everywhere(db: Session, user_id: int) -> None:
    db.execute(
        update(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )


def _tell(db: Session, user_id: int, org: Organization, title: str) -> None:
    # Essential: a role change logs them out, so they hear about it even with emails off.
    notify(
        db,
        user_id=user_id,
        event_type="provider.staff",
        title=f"{org.name}: {title}",
        essential=True,
    )


def add_staff(
    db: Session, sess: UserSession, provider_id: int, email: str, role: Role
) -> StaffMember:
    org = _lock(db, provider_id)
    email = normalize_email(email)
    consume_reauth(db, sess, REAUTH_ADD, f"{provider_id}:{email}")
    user = db.scalar(select(User).where(User.email == email))
    if user is None or user.account_state != AccountState.ACTIVE:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "No active Rentory account uses this email. Ask them to sign up first.",
        )
    existing = db.scalar(
        select(Membership).where(
            Membership.organization_id == provider_id, Membership.user_id == user.id
        )
    )
    if existing is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{user.name} is already on the staff as {ROLE_LABEL[existing.role]}.",
        )
    m = Membership(user_id=user.id, organization_id=provider_id, role=role)
    db.add(m)
    _log_out_everywhere(db, user.id)
    _tell(db, user.id, org, f"you were added as {ROLE_LABEL[role]}. Please log in again.")
    db.flush()
    return StaffMember(user_id=user.id, name=user.name, email=user.email, role=role, since=utcnow())


def change_role(
    db: Session, sess: UserSession, provider_id: int, user_id: int, role: Role
) -> StaffMember:
    org = _lock(db, provider_id)
    m = _membership(db, provider_id, user_id)
    consume_reauth(db, sess, REAUTH_ROLE, f"{provider_id}:{user_id}")
    if m.role == role:
        raise HTTPException(status.HTTP_409_CONFLICT, f"They are already {ROLE_LABEL[role]}.")
    if m.role == Role.PROVIDER_ADMIN and _admin_count(db, provider_id) == 1:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This is the only Provider Admin. Make someone else Provider Admin first.",
        )
    m.role = role
    _log_out_everywhere(db, user_id)
    _tell(db, user_id, org, f"your role is now {ROLE_LABEL[role]}. Please log in again.")
    db.flush()
    user = db.get(User, user_id)
    return StaffMember(
        user_id=user.id, name=user.name, email=user.email, role=m.role, since=m.created_at
    )


def remove_staff(db: Session, sess: UserSession, provider_id: int, user_id: int) -> None:
    org = _lock(db, provider_id)
    m = _membership(db, provider_id, user_id)
    consume_reauth(db, sess, REAUTH_REMOVE, f"{provider_id}:{user_id}")
    if m.role == Role.PROVIDER_ADMIN and _admin_count(db, provider_id) == 1:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This is the only Provider Admin. Make someone else Provider Admin first.",
        )
    _check_operators_remain(db, provider_id, removed_user_id=user_id)
    db.delete(m)
    _log_out_everywhere(db, user_id)
    _tell(db, user_id, org, "you were removed from the staff.")
    db.flush()


def _check_operators_remain(db: Session, provider_id: int, removed_user_id: int) -> None:
    """BR-03 / ORG-ADMIN-08: every open transaction keeps a non-party operator."""
    remaining = db.scalars(
        select(Membership.user_id).where(
            Membership.organization_id == provider_id, Membership.user_id != removed_user_id
        )
    ).all()
    open_reservations = db.scalars(
        select(Reservation)
        .where(Reservation.provider_id == provider_id, Reservation.status.in_(OPEN))
        .order_by(Reservation.number)
    ).all()
    stuck = [
        r.number
        for r in open_reservations
        if not any(not is_party(db, r, uid) for uid in remaining)
    ]
    if stuck:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Nobody else could process {', '.join(stuck)} (staff can't handle their own "
            "club's reservations). Add another operator first.",
        )
