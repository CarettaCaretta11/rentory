"""Background loan jobs (M7): expiry and return reminders, plus extension expiry (M9). Owner: Minh.

The worker calls these every 30 s and commits after each. SRS: RES-REQUEST-06, RES-STATE-03/04,
MAIL-EVENT-04..06, BR-MAIL-01, BR-RES-05.

Safe with two workers at once: rows are taken with FOR UPDATE SKIP LOCKED, and every
notification has an event_key, so a rerun never duplicates. Locking order matches the
operators and L6 (#38): reservation rows first, by id.
"""

from datetime import datetime, timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.loans.extensions import tell
from app.loans.models import ExtensionRequest, ExtensionStatus, LoanEventKind
from app.loans.service import _kst, record_event, release_assignments
from app.loans.state import AssetProgress, TransactionStatus
from app.notifications.service import notify
from app.reservations.models import Reservation, ReservationAsset

S = TransactionStatus
BATCH = 100
DAY = timedelta(hours=24)
ADVANCE = {"24h": DAY, "1h": timedelta(hours=1)}  # before the return deadline
# ponytail: an advance reminder the worker missed by more than this is skipped, never sent late
# ("not generated retroactively"). Overdue ones aren't skipped: the latest missed one is sent.
GRACE = timedelta(minutes=5)


def expire_reservations(db: Session, now: datetime) -> int:
    """Pending past the approval deadline and confirmed (not picked up) past the pickup
    deadline become expired, and their assets are freed in the same transaction. Approval and
    pickup already refuse after the deadline by themselves (RES-STATE-04); this only records it."""
    due = db.scalars(
        select(Reservation)
        .where(
            or_(
                and_(
                    Reservation.status == S.PENDING_APPROVAL, Reservation.approval_deadline <= now
                ),
                and_(Reservation.status == S.CONFIRMED, Reservation.pickup_deadline <= now),
            )
        )
        .order_by(Reservation.id)
        .limit(BATCH)
        .with_for_update(skip_locked=True)  # an operator deciding it right now goes first
    ).all()
    for r in due:
        why = "wasn't approved" if r.status == S.PENDING_APPROVAL else "wasn't picked up"
        r.status = S.EXPIRED
        release_assignments(db, r.id, now)
        record_event(db, r.id, LoanEventKind.EXPIRED, None)
        notify(
            db,
            user_id=r.person_in_charge_id,
            event_type="reservation.expired",
            event_key=f"reservation:{r.id}:expired",
            title=f"Reservation {r.number} expired: it {why} in time",
            link=f"/reservations/{r.id}",
        )
    return len(due)


def _reminder(r: Reservation, now: datetime) -> tuple[str, str] | None:
    """The reminder due now for this loan, as (event_key suffix, wording), or None."""
    deadline = r.end_at
    if now >= deadline + DAY:  # overdue: every 24 h, only the latest one if some were missed
        n = (now - deadline) // DAY
        return f"overdue:{n}", f"overdue since {_kst(deadline)}"
    for name, before in ADVANCE.items():
        at = deadline - before
        if at <= now < at + GRACE and r.picked_up_at is not None and r.picked_up_at <= at:
            return f"due:{name}", f"due back by {_kst(deadline)}"
    return None


def send_return_reminders(db: Session, now: datetime) -> int:
    """24 h and 1 h before the return deadline, then from 24 h after it every 24 h
    (BR-MAIL-01). Counts only units still on loan: units with an online return request, collected
    or closed are left out, so a loan with none left gets no reminder."""
    on_loan = (
        select(ReservationAsset.reservation_id, func.count().label("n"))
        .where(ReservationAsset.asset_state == AssetProgress.ON_LOAN)
        .group_by(ReservationAsset.reservation_id)
        .subquery()
    )
    loans = db.execute(
        select(Reservation, on_loan.c.n)
        .join(on_loan, on_loan.c.reservation_id == Reservation.id)
        .where(
            Reservation.status.in_([S.ON_LOAN, S.PARTIALLY_RETURNED]),
            Reservation.end_at <= now + DAY,
        )
        .order_by(Reservation.id)
        .with_for_update(of=Reservation, skip_locked=True)
    ).all()
    sent = 0
    for r, n in loans:
        due = _reminder(r, now)
        if due is None:
            continue
        suffix, wording = due
        for user_id in {r.person_in_charge_id, r.recipient_id} - {None}:
            sent += (
                notify(
                    db,
                    user_id=user_id,
                    event_type="reservation.return_reminder",
                    # the deadline is in the key, so an extension (M9) starts the reminders afresh
                    event_key=f"loan:{r.id}:{r.end_at:%Y%m%d%H%M}:{suffix}",
                    title=f"{r.number}: {n} x {r.item_name_snapshot} {wording}",
                    link=f"/reservations/{r.id}",
                )
                is not None
            )
    return sent


def expire_extension_requests(db: Session, now: datetime) -> int:
    """A request nobody decided expires at the current return deadline (BR-LOAN-02,
    LOAN-EXTEND-06). Approval and rejection already refuse after it; this records it."""
    due = db.execute(
        select(ExtensionRequest, Reservation)
        .join(Reservation, Reservation.id == ExtensionRequest.reservation_id)
        .where(ExtensionRequest.status == ExtensionStatus.PENDING, Reservation.end_at <= now)
        .order_by(Reservation.id)
        .limit(BATCH)
        .with_for_update(of=Reservation, skip_locked=True)
    ).all()
    for x, r in due:
        x.status = ExtensionStatus.EXPIRED
        record_event(db, r.id, LoanEventKind.EXTENSION_EXPIRED, None)
        tell(db, r, x, f"{r.number}: the extension request expired at {_kst(r.end_at)}")
    return len(due)
