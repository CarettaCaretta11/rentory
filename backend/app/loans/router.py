"""Loan lifecycle endpoints (review, pickup, return, inspection, history). Owner: Minh."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from app.core.db import DbSession
from app.core.time import utcnow
from app.loans import service
from app.loans.schemas import RejectIn, ReservationForOperator
from app.loans.state import TransactionStatus
from app.orgs.deps import require_provider_role
from app.orgs.models import Membership
from app.reservations.models import Reservation

router = APIRouter(tags=["loans"])

Operator = Annotated[Membership, Depends(require_provider_role())]
PAGE_SIZE = 20  # BR-LIST-01


@router.get("/providers/{provider_id}/reservations", response_model=list[ReservationForOperator])
def list_reservations(
    provider_id: int,
    op: Operator,
    db: DbSession,
    status: TransactionStatus | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
) -> list[Reservation]:
    """The provider's reservations, newest application first (BR-LIST-01).
    `?status=pending_approval` is the review queue."""
    q = select(Reservation).where(Reservation.provider_id == provider_id)
    if status is not None:
        q = q.where(Reservation.status == status)
    q = q.order_by(Reservation.created_at.desc(), Reservation.number.desc())
    return list(db.scalars(q.limit(PAGE_SIZE).offset((page - 1) * PAGE_SIZE)))


@router.post(
    "/providers/{provider_id}/reservations/{reservation_id}/approve",
    response_model=ReservationForOperator,
)
def approve(provider_id: int, reservation_id: int, op: Operator, db: DbSession) -> Reservation:
    r = service.get_for_provider(db, provider_id, reservation_id)
    service.approve(db, r, op.user_id, utcnow())
    db.commit()
    return r


@router.post(
    "/providers/{provider_id}/reservations/{reservation_id}/reject",
    response_model=ReservationForOperator,
)
def reject(
    provider_id: int, reservation_id: int, body: RejectIn, op: Operator, db: DbSession
) -> Reservation:
    r = service.get_for_provider(db, provider_id, reservation_id)
    service.reject(db, r, op.user_id, body.reason, utcnow())
    db.commit()
    return r
