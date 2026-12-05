"""Loan extension (M9): the borrower asks for a later return deadline, an operator decides.
Owner: Minh.

SRS: LOAN-EXTEND-01..07, BR-LOAN-02, BR-RES-06. A request changes nothing (LOAN-EXTEND-05).
Approval re-checks every rule as of now, then moves the deadline of every unit still out and
blocks those units for the longer period, all in one transaction (LOAN-EXTEND-04/06). Units
already collected keep their records. Reminders follow the new deadline by themselves (M7 keys
include it). The M7 job expires a request nobody decided at the deadline.
"""

from datetime import datetime

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.models import AccountState, User
from app.catalog.models import Asset
from app.core.time import is_half_hour_step, to_kst
from app.loans.models import ExtensionRequest, ExtensionStatus, LoanEventKind
from app.loans.schemas import ExtensionOut, ExtensionView
from app.loans.service import _kst, is_party, record_event
from app.loans.state import AssetProgress, TransactionStatus
from app.notifications.service import notify
from app.orgs.models import CAN_BORROW, Membership
from app.orgs.schemas import LendingPolicy
from app.orgs.service import get_lending_policy
from app.reservations.models import Reservation, ReservationAsset
from app.reservations.service import assignment_interval, eligible_asset_ids_by_item_type

X = ExtensionStatus
WAITING = "An extension request is already waiting for the operator"


def _409(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail)


def _requests(db: Session, r: Reservation) -> list[ExtensionRequest]:
    return list(
        db.scalars(
            select(ExtensionRequest)
            .where(ExtensionRequest.reservation_id == r.id)
            .order_by(ExtensionRequest.id.desc())
        )
    )


def latest_end(r: Reservation) -> datetime:
    """BR-LOAN-02: within the extension period after the current deadline and the total period
    after the start, from the policy the loan was made under (default +168 h and 336 h)."""
    policy = LendingPolicy.model_validate(r.policy_snapshot)
    return min(r.end_at + policy.extension, r.start_at + policy.extension_total)


def _why_not(
    db: Session, r: Reservation, requests: list[ExtensionRequest], now: datetime
) -> str | None:
    """BR-LOAN-02: why this loan can't be extended right now, or None. A pending request isn't
    checked here: approving it is fine, sending a second one isn't."""
    if r.status not in (TransactionStatus.ON_LOAN, TransactionStatus.PARTIALLY_RETURNED):
        return "Only a loan with items still out can be extended"
    if now >= r.end_at:  # judged now, even if the expiry job hasn't run
        return "The return deadline has passed"
    if any(x.status == X.APPROVED for x in requests):
        return "This loan was already extended once"
    states = set(
        db.scalars(
            select(ReservationAsset.asset_state).where(ReservationAsset.reservation_id == r.id)
        )
    )
    if AssetProgress.AWAITING_ONLINE_CONFIRMATION in states:
        return "An online return request is waiting for collection"
    if AssetProgress.AWAITING_INSPECTION in states:
        return "Returned items are waiting for inspection"
    if AssetProgress.ON_LOAN not in states:
        return "No items are still out"
    return None


def _period_error(db: Session, r: Reservation, new_end: datetime) -> str | None:
    """LOAN-EXTEND-02: days and hours as the loan was made, closures as they are now (BR-RES-08)."""
    policy = LendingPolicy.model_validate(r.policy_snapshot)
    if new_end <= r.end_at:
        return f"Pick a time after the current deadline, {_kst(r.end_at)}"
    if new_end > latest_end(r):
        return f"The latest you can ask for is {_kst(latest_end(r))}"
    if not is_half_hour_step(new_end):
        return "Pick a time on the hour or half hour"
    k = to_kst(new_end)
    closed = get_lending_policy(db, r.provider_id).closure_dates
    if k.weekday() not in policy.operating_weekdays or k.date() in closed:
        return "The counter is closed that day"
    if not policy.opening_time <= k.time() <= policy.closing_time:
        hours = f"{policy.opening_time:%H:%M}-{policy.closing_time:%H:%M}"
        return f"Pick a time when the counter is open, {hours} KST"
    return None


def view(db: Session, r: Reservation, now: datetime) -> ExtensionView:
    requests = _requests(db, r)
    why = _why_not(db, r, requests, now)
    if why is None and any(x.status == X.PENDING for x in requests):
        why = WAITING
    return ExtensionView(
        end_at=r.end_at,
        latest_end_at=latest_end(r),
        why_not=why,
        requests=[ExtensionOut.model_validate(x) for x in requests],
    )


def tell(db: Session, r: Reservation, x: ExtensionRequest, title: str) -> None:
    """LOAN-EXTEND-07: the person in charge hears every outcome, with the deadlines."""
    notify(
        db,
        user_id=r.person_in_charge_id,
        event_type=f"reservation.extension_{x.status}",
        event_key=f"extension:{x.id}:{x.status}",
        title=title,  # no reason in it: titles may go out by email (BR-MAIL-01)
        link=f"/reservations/{r.id}/return",
    )


def request(
    db: Session, r: Reservation, user_id: int, new_end: datetime, now: datetime
) -> ExtensionRequest:
    """LOAN-EXTEND-01..03: record the request. The deadline and the units stay as they are
    until an operator approves (LOAN-EXTEND-05)."""
    requests = _requests(db, r)
    if why := _why_not(db, r, requests, now):
        raise _409(why)
    if any(x.status == X.PENDING for x in requests):
        raise _409(WAITING)
    if error := _period_error(db, r, new_end):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, error)
    x = ExtensionRequest(
        reservation_id=r.id,
        requester_id=user_id,
        old_end_at=r.end_at,
        new_end_at=new_end,
        status=X.PENDING,
        created_at=now,
    )
    db.add(x)
    comment = f"{_kst(r.end_at)} -> {_kst(new_end)}"
    record_event(db, r.id, LoanEventKind.EXTENSION_REQUESTED, user_id, comment)
    return x


def _pending(
    db: Session, r: Reservation, request_id: int, done: ExtensionStatus, now: datetime
) -> ExtensionRequest | None:
    """The pending request, or None when this is a retry of the same action (NFR-QUALITY-01)."""
    x = db.scalar(
        select(ExtensionRequest).where(
            ExtensionRequest.id == request_id, ExtensionRequest.reservation_id == r.id
        )
    )
    if x is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    if x.status == done:
        return None
    if x.status != X.PENDING:
        raise _409(f"This request was already {x.status}")
    if now >= r.end_at:  # LOAN-EXTEND-06; the job records the expiry
        raise _409("The return deadline has passed, so this request expired")
    return x


def cancel(db: Session, r: Reservation, user_id: int, request_id: int, now: datetime) -> None:
    """The borrower takes it back. Doesn't count as an approval (BR-LOAN-02)."""
    x = _pending(db, r, request_id, X.CANCELLED, now)
    if x is None:
        return
    x.status = X.CANCELLED
    record_event(db, r.id, LoanEventKind.EXTENSION_CANCELLED, user_id)


def _not_party(db: Session, r: Reservation, operator_id: int) -> None:
    if is_party(db, r, operator_id):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "You can't decide this extension because you're part of the reservation (BR-03). "
            "Ask another operator.",
        )


def _can_borrow(db: Session, r: Reservation, user_id: int | None) -> bool:
    """The requester still holds edit permission in the borrower org (BR-LOAN-02)."""
    member = db.scalar(
        select(Membership.id)
        .join(User, User.id == Membership.user_id)
        .where(
            Membership.user_id == user_id,
            Membership.organization_id == r.borrower_org_id,
            Membership.role.in_(CAN_BORROW),
            User.account_state == AccountState.ACTIVE,
        )
    )
    return member is not None


def approve(db: Session, r: Reservation, operator_id: int, request_id: int, now: datetime) -> None:
    """LOAN-EXTEND-04/06: every rule again as of now, then the new deadline, the longer
    assignments and the approval count land together. Refused if anything changed."""
    _not_party(db, r, operator_id)
    x = _pending(db, r, request_id, X.APPROVED, now)
    if x is None:
        return
    if why := _why_not(db, r, _requests(db, r), now):
        raise _409(why)
    if not _can_borrow(db, r, x.requester_id):
        raise _409("The person who asked is no longer an Owner, Admin or Editor of the borrower")
    if error := _period_error(db, r, x.new_end_at):
        raise _409(error)

    out = list(
        db.scalars(
            select(ReservationAsset).where(
                ReservationAsset.reservation_id == r.id,
                ReservationAsset.asset_state == AssetProgress.ON_LOAN,
            )
        )
    )
    ids = sorted(ra.asset_id for ra in out)
    # Lock the units in ascending id order like reservation creation (L6), so no one books them
    # for the extra time while this checks (LOAN-EXTEND-05, BR-RES-06).
    db.scalars(select(Asset.id).where(Asset.id.in_(ids)).order_by(Asset.id).with_for_update()).all()
    free = eligible_asset_ids_by_item_type(
        db,
        item_type_ids=[r.item_type_id],
        start=r.end_at,  # only the extra time needs to be free
        end=x.new_end_at,
        exclude_reservation_id=r.id,
        candidate_asset_ids=ids,
        at=now,
    )[r.item_type_id]
    if busy := set(ids) - free:
        numbers = db.scalars(
            select(Asset.asset_number).where(Asset.id.in_(busy)).order_by(Asset.asset_number)
        )
        raise _409(f"{', '.join(numbers)} is booked by someone else in the extra time (BR-RES-06)")

    old = r.end_at
    r.end_at = x.new_end_at
    blocked_until = assignment_interval(r.start_at, r.end_at)[1]
    for ra in out:  # collected units keep their records (LOAN-EXTEND-04)
        ra.blocked_until = blocked_until
    x.status = X.APPROVED
    record_event(
        db, r.id, LoanEventKind.EXTENSION_APPROVED, operator_id, f"{_kst(old)} -> {_kst(r.end_at)}"
    )
    tell(db, r, x, f"{r.number}: extension approved. Return by {_kst(r.end_at)} (was {_kst(old)})")


def reject(
    db: Session, r: Reservation, operator_id: int, request_id: int, reason: str, now: datetime
) -> None:
    _not_party(db, r, operator_id)
    x = _pending(db, r, request_id, X.REJECTED, now)
    if x is None:
        return
    x.status, x.rejection_reason = X.REJECTED, reason
    record_event(db, r.id, LoanEventKind.EXTENSION_REJECTED, operator_id, reason)
    tell(db, r, x, f"{r.number}: extension not approved. Return by {_kst(r.end_at)}")
