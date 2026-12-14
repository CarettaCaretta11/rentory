"""The operator task list (M6): what needs doing at this provider right now. Owner: Minh.

SRS: MAIL-EVENT-03, UI-OPERATOR-01, BR-MAIL-01 (waiting > 24 h is flagged). Read-only; done
work drops out on its own because every list is built from current states.
"""

from datetime import datetime, time, timedelta

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.core.time import KST, to_kst
from app.loans.models import ExtensionRequest, ExtensionStatus, ReturnRequest, ReturnRequestAsset
from app.loans.schemas import OperatorTasks, TaskOut
from app.loans.state import AssetProgress, TransactionStatus
from app.orgs.models import Organization
from app.reservations.impact import impact_tasks
from app.reservations.models import Reservation, ReservationAsset

S = TransactionStatus
LATE = timedelta(hours=24)


def _rows(db: Session, q: Select, now: datetime, late_after: timedelta | None) -> list[TaskOut]:
    """`q` selects (Reservation, borrower name, units, at). Late = `at` is over `late_after` ago."""
    return [
        TaskOut(
            reservation_id=r.id,
            number=r.number,
            borrower=borrower,
            item_name=r.item_name_snapshot,
            units=units,
            at=at,
            late=late_after is not None and now - at > late_after,
        )
        for r, borrower, units, at in db.execute(q)
    ]


def operator_tasks(db: Session, provider_id: int, now: datetime) -> OperatorTasks:
    def base(*cols):
        return (
            select(Reservation, Organization.name, *cols)
            .join(Organization, Organization.id == Reservation.borrower_org_id)
            .where(Reservation.provider_id == provider_id)
        )

    def in_stage(state: AssetProgress, since):
        return (
            base(func.count(), func.min(since))
            .join(ReservationAsset, ReservationAsset.reservation_id == Reservation.id)
            .where(ReservationAsset.asset_state == state)
            .group_by(Reservation.id, Organization.name)
            .order_by(func.min(since))
        )

    tomorrow = datetime.combine(to_kst(now).date() + timedelta(days=1), time(), KST)
    online = (
        base(func.count(), func.min(ReturnRequest.created_at))
        .join(ReturnRequest, ReturnRequest.reservation_id == Reservation.id)
        .join(ReturnRequestAsset, ReturnRequestAsset.request_id == ReturnRequest.id)
        .where(ReturnRequestAsset.closed_at.is_(None))
        .group_by(Reservation.id, Organization.name)
        .order_by(func.min(ReturnRequest.created_at))
    )
    overdue = in_stage(AssetProgress.ON_LOAN, Reservation.end_at).where(
        Reservation.status.in_([S.ON_LOAN, S.PARTIALLY_RETURNED]), Reservation.end_at < now
    )
    extensions = (  # decide by the return deadline, when the request expires (M9)
        in_stage(AssetProgress.ON_LOAN, Reservation.end_at)
        .join(ExtensionRequest, ExtensionRequest.reservation_id == Reservation.id)
        .where(ExtensionRequest.status == ExtensionStatus.PENDING, Reservation.end_at > now)
    )
    return OperatorTasks(
        impacts=impact_tasks(db, provider_id, now),
        reviews=_rows(
            db,
            base(Reservation.quantity, Reservation.approval_deadline)
            .where(Reservation.status == S.PENDING_APPROVAL, Reservation.approval_deadline > now)
            .order_by(Reservation.approval_deadline),
            now,
            None,
        ),
        pickups=_rows(  # today's (KST) pickups whose window is still open
            db,
            base(Reservation.quantity, Reservation.start_at)
            .where(
                Reservation.status == S.CONFIRMED,
                Reservation.pickup_deadline > now,
                Reservation.start_at < tomorrow,
            )
            .order_by(Reservation.start_at),
            now,
            None,
        ),
        online_returns=_rows(db, online, now, LATE),
        inspections=_rows(
            db,
            in_stage(AssetProgress.AWAITING_INSPECTION, ReservationAsset.collected_at),
            now,
            LATE,
        ),
        overdue=_rows(db, overdue, now, timedelta(0)),  # at = the return deadline
        extensions=_rows(db, extensions, now, None),
    )
