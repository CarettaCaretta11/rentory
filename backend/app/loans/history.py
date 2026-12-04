"""History (M8): reservations with filters, and one reservation's events in order. Owner: Minh.

SRS: LOAN-HISTORY-01..05, BR-LOAN-03. Borrowers see their active org only (client QA #6),
operators their provider. Overdue is judged by when units were actually collected, so a unit
collected on time and waiting for inspection is not overdue.
"""

from datetime import date, datetime, time, timedelta

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.auth.models import User
from app.core.time import KST
from app.loans import returns
from app.loans.models import LoanEvent
from app.loans.schemas import HistoryDetail, HistoryEvent, HistoryFilter, HistoryRow
from app.loans.state import AssetProgress
from app.orgs.models import Organization
from app.reservations.models import Reservation, ReservationAsset

PAGE_SIZE = 20  # BR-LIST-01
_OUT = (AssetProgress.ON_LOAN, AssetProgress.AWAITING_ONLINE_CONFIRMATION)


def _midnight(d: date) -> datetime:
    return datetime.combine(d, time(), KST)


def search(
    db: Session,
    f: HistoryFilter,
    now: datetime,
    *,
    provider_id: int | None = None,
    borrower_org_id: int | None = None,
) -> list[HistoryRow]:
    """One page, newest application first. Pass exactly one of provider_id / borrower_org_id."""
    q = select(Reservation, Organization.name).join(
        Organization, Organization.id == Reservation.borrower_org_id
    )
    if provider_id is not None:
        q = q.where(Reservation.provider_id == provider_id)
    else:
        q = q.where(Reservation.borrower_org_id == borrower_org_id)
    if f.status is not None:
        q = q.where(Reservation.status == f.status)
    if f.start is not None:
        q = q.where(Reservation.end_at > _midnight(f.start))
    if f.end is not None:
        q = q.where(Reservation.start_at < _midnight(f.end + timedelta(days=1)))
    if f.item:
        q = q.where(Reservation.item_name_snapshot.icontains(f.item, autoescape=True))
    rows = db.execute(
        q.order_by(Reservation.created_at.desc(), Reservation.id.desc())
        .limit(PAGE_SIZE)
        .offset((f.page - 1) * PAGE_SIZE)
    ).all()

    late = set(
        db.scalars(
            select(ReservationAsset.reservation_id)
            .join(Reservation, Reservation.id == ReservationAsset.reservation_id)
            .where(
                ReservationAsset.reservation_id.in_([r.id for r, _ in rows]),
                or_(
                    ReservationAsset.collected_at > Reservation.end_at,
                    and_(ReservationAsset.asset_state.in_(_OUT), Reservation.end_at < now),
                ),
            )
        )
    )
    return [
        HistoryRow(
            id=r.id,
            number=r.number,
            org=borrower if provider_id is not None else r.provider_name_snapshot,
            item_name=r.item_name_snapshot,
            quantity=r.quantity,
            start_at=r.start_at,
            end_at=r.end_at,
            status=r.status,
            overdue=r.id in late,
        )
        for r, borrower in rows
    ]


def detail(db: Session, r: Reservation, base_url: str) -> HistoryDetail:
    """Every event in order, starting with the application itself (agreed with Lull on #38:
    "requested" comes from Reservation.created_at, not a loan event)."""
    applicant = db.scalar(select(User.name).where(User.id == r.applicant_id))
    events = db.execute(
        select(LoanEvent, User.name)
        .outerjoin(User, User.id == LoanEvent.actor_id)
        .where(LoanEvent.reservation_id == r.id)
        .order_by(LoanEvent.created_at, LoanEvent.id)
    ).all()
    return HistoryDetail(
        events=[HistoryEvent(kind="requested", at=r.created_at, actor=applicant)]
        + [
            HistoryEvent(kind=e.kind, at=e.created_at, actor=name, comment=e.comment)
            for e, name in events
        ],
        units=returns.return_view(db, r, base_url).units,
    )
