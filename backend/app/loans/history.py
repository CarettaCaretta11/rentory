"""History (M8): reservations with filters, and one reservation's events in order. M12: the
same list as a CSV file. Owner: Minh.

SRS: LOAN-HISTORY-01..06, BR-LOAN-03. Borrowers see their active org only (client QA #6),
operators their provider. Overdue is judged by when units were actually collected, so a unit
collected on time and waiting for inspection is not overdue.
"""

import csv
import io
from datetime import date, datetime, time, timedelta

from fastapi import HTTPException, status
from sqlalchemy import Select, and_, or_, select
from sqlalchemy.orm import Session

from app.auth.models import User
from app.core.time import KST, to_kst
from app.loans import returns
from app.loans.models import LoanEvent, LoanEventKind
from app.loans.schemas import HistoryDetail, HistoryEvent, HistoryFilter, HistoryRow
from app.loans.state import AssetProgress
from app.orgs.models import Organization
from app.reservations.models import Reservation, ReservationAsset

PAGE_SIZE = 20  # BR-LIST-01
EXPORT_LIMIT = 10_000  # LOAN-HISTORY-06
_OUT = (AssetProgress.ON_LOAN, AssetProgress.AWAITING_ONLINE_CONFIRMATION)


def _midnight(d: date) -> datetime:
    return datetime.combine(d, time(), KST)


def _query(f: HistoryFilter, provider_id: int | None, borrower_org_id: int | None) -> Select:
    """Newest application first. Exactly one of provider_id / borrower_org_id is set."""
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
    return q.order_by(Reservation.created_at.desc(), Reservation.id.desc())


def search(
    db: Session,
    f: HistoryFilter,
    now: datetime,
    *,
    provider_id: int | None = None,
    borrower_org_id: int | None = None,
) -> list[HistoryRow]:
    """One page (BR-LIST-01). Pass exactly one of provider_id / borrower_org_id."""
    q = _query(f, provider_id, borrower_org_id)
    rows = db.execute(q.limit(PAGE_SIZE).offset((f.page - 1) * PAGE_SIZE)).all()
    return _rows(db, rows, now, operator=provider_id is not None)


def _rows(db: Session, rows: list, now: datetime, operator: bool) -> list[HistoryRow]:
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
            org=borrower if operator else r.provider_name_snapshot,
            item_name=r.item_name_snapshot,
            quantity=r.quantity,
            start_at=r.start_at,
            end_at=r.end_at,
            status=r.status,
            overdue=r.id in late,
        )
        for r, borrower in rows
    ]


def _cell(text: str) -> str:
    """Stop a spreadsheet from running a name like "=HYPERLINK(...)" as a formula."""
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _kst_text(at: datetime) -> str:
    return f"{to_kst(at):%Y-%m-%d %H:%M}"


def export_csv(
    db: Session,
    f: HistoryFilter,
    now: datetime,
    *,
    provider_id: int | None = None,
    borrower_org_id: int | None = None,
) -> str:
    """LOAN-HISTORY-06: every match of the filters (no pages), at most EXPORT_LIMIT rows, same
    columns as the list. No photos, comments or reasons, so nothing private goes in the file."""
    rows = db.execute(_query(f, provider_id, borrower_org_id).limit(EXPORT_LIMIT + 1)).all()
    if len(rows) > EXPORT_LIMIT:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"More than {EXPORT_LIMIT:,} reservations match. Narrow the date range and try again.",
        )
    out = io.StringIO()
    w = csv.writer(out)
    org = "Borrower" if provider_id is not None else "Provider"
    w.writerow(["Number", org, "Item", "Quantity", "Start (KST)", "End (KST)", "Status", "Overdue"])
    for row in _rows(db, rows, now, operator=provider_id is not None):
        w.writerow(
            [
                row.number,
                _cell(row.org),
                _cell(row.item_name),
                row.quantity,
                _kst_text(row.start_at),
                _kst_text(row.end_at),
                row.status.replace("_", " "),
                "yes" if row.overdue else "no",
            ]
        )
    return "\ufeff" + out.getvalue()  # the BOM lets Excel read Korean names as UTF-8


def detail(db: Session, r: Reservation, base_url: str, *, provider_view: bool) -> HistoryDetail:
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
            HistoryEvent(
                kind=e.kind,
                at=e.created_at,
                actor=name,
                comment=(
                    None
                    if not provider_view
                    and e.kind
                    in {
                        LoanEventKind.CANCELLED,
                        LoanEventKind.ASSETS_REASSIGNED,
                    }
                    else e.comment
                ),
            )
            for e, name in events
        ],
        units=returns.return_view(db, r, base_url).units,
    )
