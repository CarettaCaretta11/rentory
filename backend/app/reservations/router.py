"""Borrower reservation endpoints. Owner: Lull."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Response

from app.core.db import DbSession
from app.orgs.deps import require_org_role
from app.orgs.models import CAN_BORROW, Membership
from app.reservations import borrower as borrower_reads
from app.reservations import creation
from app.reservations import person_in_charge as charge
from app.reservations.options import reservation_options
from app.reservations.schemas import (
    BorrowerReservationDetail,
    BorrowerReservationPage,
    ChargeCandidate,
    PersonInChargeIn,
    ReservationAccessErrorResponse,
    ReservationConflictResponse,
    ReservationCreate,
    ReservationErrorDetail,
    ReservationOptions,
    ReservationOptionsQuery,
    ReservationValidationResponse,
    ViewerReservation,
    ViewerReservationPage,
)

router = APIRouter(tags=["reservations"])
Borrower = Annotated[Membership, Depends(require_org_role(*CAN_BORROW))]
BorrowerMember = Annotated[Membership, Depends(require_org_role())]
OrgId = Annotated[int, Path(gt=0)]
ReservationRef = Annotated[
    str, Path(min_length=1, max_length=20, description="Reservation number or numeric ID")
]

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


_READ_ERRORS = {code: _ERROR_RESPONSES[code] for code in (401, 403, 404)}


@router.get("/orgs/{org_id}/reservations", responses=_READ_ERRORS)
def list_reservations(
    org_id: OrgId,
    member: BorrowerMember,
    db: DbSession,
    page: Annotated[int, Query(ge=1)] = 1,
) -> BorrowerReservationPage | ViewerReservationPage:
    """List one borrower organization's reservations, newest first."""
    return borrower_reads.list_reservations(db, member, page=page)


@router.get("/orgs/{org_id}/reservations/{reservation_ref}", responses=_READ_ERRORS)
def get_reservation(
    org_id: OrgId,
    reservation_ref: ReservationRef,
    member: BorrowerMember,
    db: DbSession,
) -> BorrowerReservationDetail | ViewerReservation:
    """Read transaction snapshots within the caller's borrower organization."""
    result = borrower_reads.get_reservation(db, member, reservation_ref)
    if result is None:
        raise HTTPException(404, "Not found")
    return result


@router.post(
    "/orgs/{org_id}/reservations/{reservation_ref}/cancel",
    responses={**_READ_ERRORS, 409: _ERROR_RESPONSES[409]},
)
def cancel_reservation(
    org_id: OrgId,
    reservation_ref: ReservationRef,
    member: Borrower,
    db: DbSession,
) -> BorrowerReservationDetail:
    """Cancel before pickup and return the updated borrower detail."""
    try:
        result = borrower_reads.cancel_reservation(db, member, reservation_ref)
        if result is None:
            raise HTTPException(404, "Not found")
        db.commit()
    except borrower_reads.CancellationConflict as exc:
        db.rollback()
        raise HTTPException(409, exc.detail.model_dump(exclude_none=True)) from exc
    except Exception:
        db.rollback()
        raise
    return result


@router.get(
    "/orgs/{org_id}/reservations/{reservation_ref}/person-in-charge/candidates",
    responses=_READ_ERRORS,
)
def person_in_charge_candidates(
    org_id: OrgId, reservation_ref: ReservationRef, member: Borrower, db: DbSession
) -> list[ChargeCandidate]:
    """L10: the active Owners, Admins and Editors who can be put in charge."""
    return charge.candidates(db, member, reservation_ref)


@router.put(
    "/orgs/{org_id}/reservations/{reservation_ref}/person-in-charge",
    responses={**_READ_ERRORS, 409: _ERROR_RESPONSES[409]},
)
def change_person_in_charge(
    org_id: OrgId,
    reservation_ref: ReservationRef,
    data: PersonInChargeIn,
    member: Borrower,
    db: DbSession,
) -> BorrowerReservationDetail:
    """L10 (RES-REQUEST-08, BR-RES-03): the Owner, an Admin or the current person in charge
    hands an open reservation to another active editing member. Recorded and notified."""
    r = charge.change_person_in_charge(db, member, reservation_ref, data.user_id)
    db.commit()
    return borrower_reads.get_reservation(db, member, str(r.id))
