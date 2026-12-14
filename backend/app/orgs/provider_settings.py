"""Provider settings: closure days and visibility (S4: RES-POLICY-04, ORG-PROVIDER-04) and the
optional two-factor requirement for staff (S6: BR-ORG-02, SEC-POLICY-08).

Only the Provider Admin changes these (the router checks the role). The counter and the lending
policy live in app/orgs/service.py.
"""

from datetime import date, datetime, time, timedelta

from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.auth import totp
from app.auth.models import User, UserSession
from app.auth.service import consume_reauth
from app.core.time import KST, utcnow
from app.loans.state import TransactionStatus
from app.notifications.service import notify
from app.orgs.models import Membership, Organization, OrgStatus, ProviderClosureDay
from app.orgs.schemas import ClosureDayAdded, ProviderTwoFactorOut, ProviderVisibilityOut
from app.orgs.service import get_counter
from app.reservations.models import Reservation

# Picked up and at least one unit still out: the return day can't become a closure day.
ON_LOAN = (TransactionStatus.ON_LOAN, TransactionStatus.PARTIALLY_RETURNED)
# Not picked up yet: a closure day on the pickup or return day makes them targets for
# notification, cancellation and reapplication (BR-RES-02).
BEFORE_PICKUP = (TransactionStatus.PENDING_APPROVAL, TransactionStatus.CONFIRMED)


def _lock_provider(db: Session, provider_id: int) -> Organization:
    """Lock the provider row first, as reservation intake expects of policy writers."""
    return db.scalar(select(Organization).where(Organization.id == provider_id).with_for_update())


def _kst_day(column, day: date):
    start = datetime.combine(day, time(0), tzinfo=KST)
    return (column >= start) & (column < start + timedelta(days=1))


def add_closure_day(db: Session, provider_id: int, admin: User, day: date) -> ClosureDayAdded:
    """Close the counter on `day` (KST). Does not commit."""
    _lock_provider(db, provider_id)
    if db.get(ProviderClosureDay, (provider_id, day)) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "That day is already a closure day.")

    due_back = db.scalars(
        select(Reservation.number)
        .where(
            Reservation.provider_id == provider_id,
            Reservation.status.in_(ON_LOAN),
            _kst_day(Reservation.end_at, day),
        )
        .order_by(Reservation.number)
    ).all()
    if due_back:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Items of {', '.join(due_back)} are due back on that day, so the counter has to be "
            "open. Pick another day, or close it after they are returned.",
        )

    affected = db.scalars(
        select(Reservation)
        .where(
            Reservation.provider_id == provider_id,
            Reservation.status.in_(BEFORE_PICKUP),
            or_(_kst_day(Reservation.start_at, day), _kst_day(Reservation.end_at, day)),
        )
        .order_by(Reservation.start_at, Reservation.id)
    ).all()

    db.add(ProviderClosureDay(provider_id=provider_id, day=day, created_by_id=admin.id))
    for r in affected:
        notify(
            db,
            user_id=r.person_in_charge_id,
            event_type="reservation.closure_day",
            event_key=f"reservation:{r.id}:closure:{day.isoformat()}",
            title=(
                f"The counter is closed on {day:%a %d %b}, the pickup or return day of "
                f"reservation {r.number}. Please cancel it and apply again for another day."
            ),
            link=f"/reservations/{r.id}",
        )
    db.flush()
    return ClosureDayAdded(day=day, affected_reservations=[r.number for r in affected])


def remove_closure_day(db: Session, provider_id: int, day: date) -> None:
    """Open the counter again on `day`. Does not commit."""
    _lock_provider(db, provider_id)
    row = db.get(ProviderClosureDay, (provider_id, day))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That day is not a closure day.")
    db.delete(row)
    db.flush()


def publish_blockers(db: Session, org: Organization) -> list[str]:
    """Why the provider can't be published now (BR-ORG-01, BR-RES-02); empty if it can."""
    blockers = []
    if org.status != OrgStatus.ACTIVE:
        blockers.append("The provider isn't active.")
    if get_counter(db, org.id) is None:
        blockers.append("Set the counter (place name and location guidance) first.")
    return blockers


def provider_visibility(db: Session, provider_id: int) -> ProviderVisibilityOut:
    org = db.get(Organization, provider_id)
    return ProviderVisibilityOut(
        is_public=org.is_public, publish_blockers=publish_blockers(db, org)
    )


def set_provider_visibility(
    db: Session, provider_id: int, is_public: bool
) -> ProviderVisibilityOut:
    """Publish or unpublish the provider. Unpublishing only hides it from browsing and new
    reservations; existing reservations and loans go on as before (BR-ORG-01). Does not commit.
    """
    org = _lock_provider(db, provider_id)
    blockers = publish_blockers(db, org)
    if is_public and blockers:
        raise HTTPException(status.HTTP_409_CONFLICT, " ".join(blockers))
    org.is_public = is_public
    db.flush()
    return ProviderVisibilityOut(is_public=org.is_public, publish_blockers=blockers)


# --- Two-factor requirement for staff (S6) -----------------------------------------------------

REAUTH_REQUIRE_TOTP = "provider.require_totp"  # target: the provider id


def _staff_without_two_factor(db: Session, provider_id: int) -> list[User]:
    staff = db.scalars(
        select(User)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.organization_id == provider_id)
        .order_by(User.name, User.id)
    ).all()
    return [u for u in staff if not totp.is_enabled(db, u.id)]


def provider_two_factor(db: Session, provider_id: int) -> ProviderTwoFactorOut:
    org = db.get(Organization, provider_id)
    return ProviderTwoFactorOut(
        require=org.require_totp,
        staff_without_two_factor=[u.name for u in _staff_without_two_factor(db, provider_id)],
    )


def set_provider_two_factor(
    db: Session, sess: UserSession, provider_id: int, require: bool
) -> ProviderTwoFactorOut:
    """Turn the staff two-factor requirement on or off (BR-ORG-02, SEC-POLICY-08). Needs re-auth.
    Switching it on needs the admin's own two-factor authentication to be on, or they would lock
    themselves out. Staff without it are told; they can use the provider again once they set it
    up. Does not commit.
    """
    org = _lock_provider(db, provider_id)
    consume_reauth(db, sess, REAUTH_REQUIRE_TOTP, provider_id)
    if require and not totp.is_enabled(db, sess.user_id):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Turn on two-factor authentication for your own account first (Profile), "
            "or you would lock yourself out.",
        )
    changed = org.require_totp != require
    org.require_totp = require
    db.flush()
    without = _staff_without_two_factor(db, provider_id)
    if changed and require:
        for u in without:
            notify(
                db,
                user_id=u.id,
                event_type="provider.two_factor_required",
                event_key=f"provider:{provider_id}:two-factor:{int(utcnow().timestamp())}",
                title=(
                    f"{org.name} now requires two-factor authentication for its staff. Turn it "
                    "on in your profile to keep working there."
                ),
                link="/profile",
                essential=True,
            )
    db.flush()
    return ProviderTwoFactorOut(
        require=org.require_totp, staff_without_two_factor=[u.name for u in without]
    )
