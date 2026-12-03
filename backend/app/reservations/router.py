"""Borrower reservation endpoints. Owner: Lull."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Response

from app.core.db import DbSession
from app.orgs.deps import require_org_role
from app.orgs.models import CAN_BORROW, Membership
from app.reservations import creation
from app.reservations.options import reservation_options
from app.reservations.schemas import (
    ReservationAccessErrorResponse,
    ReservationConflictResponse,
    ReservationCreate,
    ReservationErrorDetail,
    ReservationOptions,
    ReservationOptionsQuery,
    ReservationValidationResponse,
)

router = APIRouter(tags=["reservations"])
Borrower = Annotated[Membership, Depends(require_org_role(*CAN_BORROW))]
OrgId = Annotated[int, Path(gt=0)]

_ERROR_RESPONSES = {
    401: {"model": ReservationAccessErrorResponse, "description": "Authentication required"},
    403: {"model": ReservationAccessErrorResponse, "description": "Borrowing permission required"},
    404: {"model": ReservationAccessErrorResponse, "description": "Resource not found"},
    409: {"model": ReservationConflictResponse, "description": "Reservation conflict"},
    422: {"model": ReservationValidationResponse, "description": "Invalid request"},
}
_ACCESS_ERRORS = {"unauthenticated": 401, "forbidden": 403, "not_found": 404}
_CONFLICTS = {
    "active_limit_reached",
    "counter_incomplete",
    "idempotency_conflict",
    "idempotency_receipt_unavailable",
    "insufficient_availability",
    "no_eligible_operator",
}


def _http_error(error: creation.ReservationCreationError) -> HTTPException:
    if error.code in _ACCESS_ERRORS:
        return HTTPException(_ACCESS_ERRORS[error.code], str(error))
    detail = ReservationErrorDetail(code=error.code, message=str(error), field=error.field)
    return HTTPException(
        409 if error.code in _CONFLICTS else 422, detail.model_dump(exclude_none=True)
    )


@router.post(
    "/orgs/{org_id}/reservations",
    status_code=201,
    responses={
        **_ERROR_RESPONSES,
        200: {"model": creation.CreationReceipt, "description": "Matching idempotent replay"},
    },
)
def create_reservation(
    org_id: OrgId,
    borrower: Borrower,
    db: DbSession,
    body: ReservationCreate,
    response: Response,
    idempotency_key: Annotated[
        str, Header(alias="Idempotency-Key", description="1–128 visible ASCII characters")
    ],
) -> creation.CreationReceipt:
    try:
        result = creation.create_reservation(
            db,
            borrower_org_id=org_id,
            applicant_id=borrower.user_id,
            item_type_id=body.item_type_id,
            quantity=body.quantity,
            start_at=body.start_at,
            end_at=body.end_at,
            purpose=body.purpose,
            idempotency_key=idempotency_key,
        )
        db.commit()
    except creation.ReservationCreationError as exc:
        db.rollback()
        raise _http_error(exc) from exc
    except Exception:
        db.rollback()
        raise
    if result.replayed:
        response.status_code = 200
    return result.receipt


@router.get("/orgs/{org_id}/reservation-options", responses=_ERROR_RESPONSES)
def get_reservation_options(
    org_id: OrgId,
    _borrower: Borrower,
    db: DbSession,
    query: Annotated[ReservationOptionsQuery, Query()],
) -> ReservationOptions:
    """Preview policy-only options. Creation rechecks policy, permissions and inventory."""
    try:
        return reservation_options(db, query)
    except creation.ReservationCreationError as exc:
        raise _http_error(exc) from exc
