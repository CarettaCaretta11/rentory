"""Loan lifecycle logic. Owner: Minh. See docs/tasks/minh.md.

Functions here don't commit: the router (or job) commits once, so every step of an action
lands together or not at all.
"""

from datetime import datetime

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.auth.models import AccountState, User
from app.catalog.models import Asset, AssetOperatingStatus
from app.core.time import to_kst
from app.loans.models import LoanEvent, LoanEventKind
from app.loans.schemas import (
    PickupView,
    RecipientOut,
    ReservationForOperator,
    UnitOut,
)
from app.loans.state import AssetProgress, TransactionStatus, can_transition
from app.notifications.service import notify
from app.orgs.models import CAN_BORROW, Membership
from app.orgs.schemas import LendingPolicy
from app.orgs.service import get_lending_policy
from app.reservations.models import Reservation, ReservationAsset
from app.reservations.service import RELENDING_BUFFER, assignment_interval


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


# --- M3: pickup (handover) ---------------------------------------------------------------


def _kst(dt: datetime) -> str:
    return f"{to_kst(dt):%b %d %H:%M} KST"


def _window_error(db: Session, r: Reservation, now: datetime) -> str | None:
    """BR-LOAN-01 / LOAN-PICKUP-02: why the counter can't hand over right now, or None."""
    if r.picked_up_at is not None:
        return f"Already handed over at {_kst(r.picked_up_at)}"
    if r.status != TransactionStatus.CONFIRMED:
        return f"The reservation is {r.status}, not confirmed"
    if now < r.start_at:
        return f"Pickup opens at {_kst(r.start_at)}"
    if now >= r.pickup_deadline:  # BR-RES-05; judged now even if the expiry job hasn't run
        return f"The pickup window closed at {_kst(r.pickup_deadline)}"
    policy = LendingPolicy.model_validate(r.policy_snapshot)  # days/hours as reserved
    k = to_kst(now)
    if k.weekday() not in policy.operating_weekdays:
        return "The counter isn't open on this weekday"
    if not policy.opening_time <= k.time() < policy.closing_time:
        return f"The counter is open {policy.opening_time:%H:%M}-{policy.closing_time:%H:%M} KST"
    if k.date() in get_lending_policy(db, r.provider_id).closure_dates:  # current closures
        return "The counter is closed today"
    return None


def unit_problems(
    db: Session, r: Reservation, asset_ids: set[int], now: datetime
) -> dict[int, str]:
    """BR-RETURN-04: why each unit isn't ready to hand over. Warnings only (client QA #4)."""
    problems = {
        a.id: f"Marked {a.operating_status.replace('_', ' ')}"
        for a in db.scalars(select(Asset).where(Asset.id.in_(asset_ids)))
        if a.operating_status != AssetOperatingStatus.NORMAL
    }
    rows = db.execute(
        select(ReservationAsset, Reservation.number)
        .join(Reservation, Reservation.id == ReservationAsset.reservation_id)
        .where(ReservationAsset.asset_id.in_(asset_ids), ReservationAsset.reservation_id != r.id)
    )
    for ra, number in rows:
        if ra.asset_id in problems:
            continue
        if ra.asset_state in (AssetProgress.ON_LOAN, AssetProgress.AWAITING_ONLINE_CONFIRMATION):
            problems[ra.asset_id] = f"Still out on {number}"
        elif ra.asset_state == AssetProgress.AWAITING_INSPECTION:
            problems[ra.asset_id] = f"Returned from {number}, not inspected yet"
        elif (
            ra.asset_state == AssetProgress.INSPECTED_NORMAL and ra.collected_at and ra.inspected_at
        ):
            ready = max(ra.collected_at + RELENDING_BUFFER, ra.inspected_at)
            if now < ready:
                problems[ra.asset_id] = f"Just returned from {number}, ready at {_kst(ready)}"
    return problems


def _held(db: Session, r: Reservation) -> dict[int, ReservationAsset]:
    """The units assigned to the reservation (before pickup) or handed over (after)."""
    held = (
        ReservationAsset.asset_state.is_not(None)
        if r.picked_up_at
        else ReservationAsset.released_at.is_(None)
    )
    rows = db.scalars(select(ReservationAsset).where(ReservationAsset.reservation_id == r.id, held))
    return {ra.asset_id: ra for ra in rows}


def swap_candidates(db: Session, r: Reservation, now: datetime) -> list[Asset]:
    """Free Normal units of the same item type that could replace an assigned one."""
    start, end = assignment_interval(r.start_at, r.end_at)
    # ponytail: assignments of expired-but-not-yet-released reservations still count as taken
    # until the M7 expiry job frees them. Conservative: fewer candidates, never a double booking.
    taken = select(ReservationAsset.asset_id).where(
        ReservationAsset.released_at.is_(None),
        ReservationAsset.blocked_from < end,
        ReservationAsset.blocked_until > start,
    )
    assets = db.scalars(
        select(Asset)
        .where(
            Asset.provider_id == r.provider_id,
            Asset.item_type_id == r.item_type_id,
            Asset.operating_status == AssetOperatingStatus.NORMAL,
            Asset.id.not_in(taken),
        )
        .order_by(Asset.asset_number)
    ).all()
    problems = unit_problems(db, r, {a.id for a in assets}, now)
    return [a for a in assets if a.id not in problems]


def eligible_recipients(db: Session, r: Reservation) -> list[User]:
    """BR-LOAN-01: the individual, or a current Owner/Admin/Editor of the borrower org."""
    return list(
        db.scalars(
            select(User)
            .join(Membership, Membership.user_id == User.id)
            .where(
                Membership.organization_id == r.borrower_org_id,
                Membership.role.in_(CAN_BORROW),
                User.account_state == AccountState.ACTIVE,
            )
            .order_by(User.name, User.id)
        )
    )


def pickup_view(db: Session, r: Reservation, now: datetime) -> PickupView:
    held = _held(db, r)
    numbers = dict(
        db.execute(select(Asset.id, Asset.asset_number).where(Asset.id.in_(list(held)))).all()
    )
    open_ = r.status == TransactionStatus.CONFIRMED
    problems = unit_problems(db, r, set(held), now) if open_ else {}
    return PickupView(
        reservation=ReservationForOperator.model_validate(r),
        window_error=_window_error(db, r, now),
        units=sorted(
            (UnitOut(asset_id=i, asset_number=numbers[i], problem=problems.get(i)) for i in held),
            key=lambda u: u.asset_number,
        ),
        swap_candidates=[
            UnitOut(asset_id=a.id, asset_number=a.asset_number)
            for a in (swap_candidates(db, r, now) if open_ else [])
        ],
        recipients=[
            RecipientOut(user_id=u.id, name=u.name)
            for u in (eligible_recipients(db, r) if open_ else [])
        ],
    )


def hand_over(
    db: Session,
    r: Reservation,
    operator_id: int,
    recipient_id: int,
    asset_ids: set[int],
    comment: str,
    now: datetime,
) -> None:
    """LOAN-PICKUP-02..08: confirmed -> on loan. Unit problems are warnings (client QA #4): the
    operator may swap units or hand over fewer, with a comment. Units not handed over are freed."""
    if is_party(db, r, operator_id):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "You can't hand over this reservation because you're part of it (BR-03). "
            "Ask another operator.",
        )
    if r.picked_up_at is not None:
        return  # only the first confirmation counts (LOAN-PICKUP-07)
    if error := _window_error(db, r, now):
        raise HTTPException(status.HTTP_409_CONFLICT, error)
    if recipient_id not in {u.id for u in eligible_recipients(db, r)}:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "This person can't pick up: they must be an Owner, Admin or Editor of the borrower "
            "organization",
        )
    if len(asset_ids) > r.quantity:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"Only {r.quantity} units were reserved"
        )

    assigned = _held(db, r)
    swaps = asset_ids - assigned.keys()
    if swaps:
        # Lock the units so two counters can't swap the same one into different loans. Ascending
        # id order, like reservation creation (L6), so the two never deadlock.
        db.scalars(
            select(Asset.id).where(Asset.id.in_(swaps)).order_by(Asset.id).with_for_update()
        ).all()
        if not swaps <= {a.id for a in swap_candidates(db, r, now)}:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "A unit you swapped in isn't a free unit of this item. Pick one from the list.",
            )
    problems = unit_problems(db, r, asset_ids & assigned.keys(), now)
    if (asset_ids != assigned.keys() or problems) and not comment:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Add a comment explaining the swap, the missing units or the unit warnings",
        )

    for asset_id, ra in assigned.items():
        if asset_id in asset_ids:
            ra.asset_state = AssetProgress.ON_LOAN
        else:
            ra.released_at = now  # not handed over: free it for others (LOAN-PICKUP-05)
    blocked_from, blocked_until = assignment_interval(r.start_at, r.end_at)
    db.add_all(
        ReservationAsset(
            reservation_id=r.id,
            asset_id=asset_id,
            blocked_from=blocked_from,
            blocked_until=blocked_until,
            asset_state=AssetProgress.ON_LOAN,
        )
        for asset_id in swaps
    )
    r.status = TransactionStatus.ON_LOAN
    r.picked_up_at, r.recipient_id, r.handed_over_by_id = now, recipient_id, operator_id
    record_event(db, r.id, LoanEventKind.PICKED_UP, operator_id, comment or None)
    title = (
        f"{r.number}: {len(asset_ids)} x {r.item_name_snapshot} handed over. "
        f"Return by {_kst(r.end_at)}"
    )  # LOAN-PICKUP-08; no comment text in the title (BR-MAIL-01)
    for user_id in {recipient_id, r.person_in_charge_id}:
        notify(
            db,
            user_id=user_id,
            event_type="reservation.picked_up",
            event_key=f"reservation:{r.id}:picked_up",
            title=title,
            link=f"/reservations/{r.id}",
        )
