"""Loan lifecycle endpoints (review, pickup, return, inspection, history). Owner: Minh."""

from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from pydantic import AwareDatetime, TypeAdapter, ValidationError

from app.auth.deps import CurrentSession
from app.core import storage
from app.core.db import DbSession
from app.core.time import utcnow
from app.loans import corrections, extensions, history, returns, service, tasks
from app.loans.models import InspectionPhoto, ReturnPhoto
from app.loans.schemas import (
    CancelReturnIn,
    CollectIn,
    CorrectionIn,
    ExtensionIn,
    ExtensionView,
    HistoryDetail,
    HistoryFilter,
    HistoryRow,
    OperatorTasks,
    PickupIn,
    PickupView,
    RejectIn,
    RejectReturnIn,
    ReservationForOperator,
    ReturnView,
)
from app.orgs.deps import require_org_role, require_provider_role
from app.orgs.models import CAN_BORROW, Membership, Role
from app.reservations import impact_actions
from app.reservations.impact_schemas import (
    OperatorCancellationIn,
    ReassignIn,
    ReservationImpactView,
)
from app.reservations.models import InspectionResult, Reservation
from app.reservations.schemas import ReservationAccessErrorResponse, ReservationConflictResponse

router = APIRouter(tags=["loans"])

Operator = Annotated[Membership, Depends(require_provider_role())]
Borrower = Annotated[Membership, Depends(require_org_role(*CAN_BORROW))]  # BR-RETURN-02
_PHOTO_LINKS = TypeAdapter(list[set[int]])
_IMPACT_ACCESS_ERRORS = {
    401: {"model": ReservationAccessErrorResponse, "description": "Authentication required"},
    403: {"model": ReservationAccessErrorResponse, "description": "Provider role required"},
    404: {"model": ReservationAccessErrorResponse, "description": "Reservation not found"},
}
_IMPACT_WRITE_ERRORS = {
    **_IMPACT_ACCESS_ERRORS,
    409: {"model": ReservationConflictResponse, "description": "Reservation conflict"},
}


@router.get("/providers/{provider_id}/tasks")
def operator_tasks(provider_id: int, op: Operator, db: DbSession) -> OperatorTasks:
    """The operator task list (M6). The screen polls it every 30 s (INT-COMM-06)."""
    return tasks.operator_tasks(db, provider_id, utcnow())


@router.get(
    "/providers/{provider_id}/reservations/{reservation_id}/impact",
    responses=_IMPACT_ACCESS_ERRORS,
)
def reservation_impact(
    provider_id: int,
    reservation_id: int,
    op: Operator,
    db: DbSession,
) -> ReservationImpactView:
    return impact_actions.read_impact(db, provider_id, reservation_id)


@router.post(
    "/providers/{provider_id}/reservations/{reservation_id}/cancel",
    responses=_IMPACT_WRITE_ERRORS,
)
def operator_cancel(
    provider_id: int,
    reservation_id: int,
    body: OperatorCancellationIn,
    op: Operator,
    db: DbSession,
) -> ReservationImpactView:
    try:
        result = impact_actions.cancel(db, provider_id, reservation_id, op.user_id, body)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return result


@router.post(
    "/providers/{provider_id}/reservations/{reservation_id}/reassign",
    responses=_IMPACT_WRITE_ERRORS,
)
def operator_reassign(
    provider_id: int,
    reservation_id: int,
    body: ReassignIn,
    op: Operator,
    db: DbSession,
) -> ReservationImpactView:
    try:
        result = impact_actions.reassign(
            db,
            provider_id,
            reservation_id,
            op.user_id,
            body.replacement_asset_ids,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return result


@router.get("/providers/{provider_id}/reservations")
def operator_history(
    provider_id: int, op: Operator, db: DbSession, f: Annotated[HistoryFilter, Query()]
) -> list[HistoryRow]:
    """The provider's history (M8), newest application first, 20 per page (BR-LIST-01).
    The task list (M6) covers what needs doing now."""
    return history.search(db, f, utcnow(), provider_id=provider_id)


@router.get("/providers/{provider_id}/reservations/{reservation_id}/history")
def operator_history_detail(
    provider_id: int, reservation_id: int, op: Operator, db: DbSession
) -> HistoryDetail:
    r = service.get_for_provider(db, provider_id, reservation_id)
    return history.detail(db, r, _operator_url(provider_id, reservation_id), provider_view=True)


@router.get("/orgs/{org_id}/history")
def borrower_history(
    org_id: int, m: Borrower, db: DbSession, f: Annotated[HistoryFilter, Query()]
) -> list[HistoryRow]:
    """The active org's history (M8, client QA #6). Viewers keep Lull's basic list instead,
    since this shows who did what (BR-ACCESS-01)."""
    return history.search(db, f, utcnow(), borrower_org_id=org_id)


@router.get("/orgs/{org_id}/reservations/{reservation_id}/history")
def borrower_history_detail(
    org_id: int, reservation_id: int, m: Borrower, db: DbSession
) -> HistoryDetail:
    r = returns.get_for_borrower(db, org_id, reservation_id)
    return history.detail(db, r, _borrower_url(org_id, reservation_id), provider_view=False)


# M12, LOAN-HISTORY-06: the history list as a file, same filters, `page` ignored. Operators, and
# Owners and Admins of the borrower (BR-LOAN-03; a personal org's owner is the person themselves).
Exporter = Annotated[Membership, Depends(require_org_role(Role.OWNER, Role.ADMIN))]
_CSV = {
    "response_class": Response,
    "responses": {200: {"content": {"text/csv": {}}}},
}


def _csv(text: str) -> Response:
    disposition = 'attachment; filename="history.csv"'
    return Response(text, media_type="text/csv", headers={"Content-Disposition": disposition})


@router.get("/providers/{provider_id}/history.csv", **_CSV)
def operator_history_csv(
    provider_id: int, op: Operator, db: DbSession, f: Annotated[HistoryFilter, Query()]
) -> Response:
    return _csv(history.export_csv(db, f, utcnow(), provider_id=provider_id))


@router.get("/orgs/{org_id}/history.csv", **_CSV)
def borrower_history_csv(
    org_id: int, m: Exporter, db: DbSession, f: Annotated[HistoryFilter, Query()]
) -> Response:
    return _csv(history.export_csv(db, f, utcnow(), borrower_org_id=org_id))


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


@router.get("/providers/{provider_id}/reservations/{reservation_id}/pickup")
def pickup_check(provider_id: int, reservation_id: int, op: Operator, db: DbSession) -> PickupView:
    """The counter screen: window, assigned units with warnings, swap units, who may receive."""
    r = service.get_for_provider(db, provider_id, reservation_id)
    return service.pickup_view(db, r, utcnow())


@router.post("/providers/{provider_id}/reservations/{reservation_id}/pickup")
def pickup(
    provider_id: int, reservation_id: int, body: PickupIn, op: Operator, db: DbSession
) -> PickupView:
    r = service.get_for_provider(db, provider_id, reservation_id)
    now = utcnow()
    service.hand_over(db, r, op.user_id, body.recipient_id, body.asset_ids, body.comment, now)
    db.commit()
    return service.pickup_view(db, r, now)


def _borrower_url(org_id: int, reservation_id: int) -> str:
    return f"/api/v1/orgs/{org_id}/reservations/{reservation_id}"


@router.get("/orgs/{org_id}/reservations/{reservation_id}/return")
def return_page(org_id: int, reservation_id: int, m: Borrower, db: DbSession) -> ReturnView:
    """The borrower's return screen: handed-over units and their return requests."""
    r = returns.get_for_borrower(db, org_id, reservation_id)
    return returns.return_view(db, r, _borrower_url(org_id, reservation_id))


@router.post("/orgs/{org_id}/reservations/{reservation_id}/return-requests", status_code=201)
def request_return(
    org_id: int,
    reservation_id: int,
    m: Borrower,
    db: DbSession,
    asset_ids: Annotated[list[int], Form()],
    photos: Annotated[list[UploadFile], File()],
    photo_assets: Annotated[str, Form(description="JSON: per photo, the asset ids it shows")],
    description: Annotated[str, Form(max_length=1000)] = "",
) -> ReturnView:
    """Multipart: `asset_ids` (repeat per asset), `photos` (1-5 files), `photo_assets` like
    `[[1, 2], [2]]` (one list per photo, same order) and an optional `description`."""
    try:
        links = _PHOTO_LINKS.validate_json(photo_assets)
    except ValidationError:
        detail = "photo_assets must be one list of asset ids per photo"
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail) from None
    r = returns.get_for_borrower(db, org_id, reservation_id)
    files = [p.file for p in photos]
    returns.submit(db, r, m.user_id, set(asset_ids), files, links, description, utcnow())
    # If the commit fails the photos stay on disk: an orphan file is harmless, a saved request
    # without its photos is not.
    db.commit()
    return returns.return_view(db, r, _borrower_url(org_id, reservation_id))


@router.post("/orgs/{org_id}/reservations/{reservation_id}/return-requests/{request_id}/cancel")
def cancel_return(
    org_id: int,
    reservation_id: int,
    request_id: int,
    body: CancelReturnIn,
    m: Borrower,
    db: DbSession,
) -> ReturnView:
    r = returns.get_for_borrower(db, org_id, reservation_id)
    returns.cancel(db, r, m.user_id, request_id, body.asset_ids, utcnow())
    db.commit()
    return returns.return_view(db, r, _borrower_url(org_id, reservation_id))


def _photo_response(photo: ReturnPhoto | InspectionPhoto) -> Response:
    try:
        with storage.open(photo.file_ref) as f:
            # ponytail: whole file in memory (max 16 MiB); stream it like catalog photos if needed
            data, media_type = f.stream.read(), f.media_type
    except FileNotFoundError:
        raise HTTPException(404, "Not found") from None
    headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
    return Response(data, media_type=media_type, headers=headers)


@router.get("/orgs/{org_id}/reservations/{reservation_id}/return-photos/{photo_id}")
def borrower_return_photo(
    org_id: int, reservation_id: int, photo_id: int, m: Borrower, db: DbSession
) -> Response:
    scope = Reservation.borrower_org_id == org_id
    return _photo_response(returns.find_photo(db, reservation_id, photo_id, scope))


@router.get("/providers/{provider_id}/reservations/{reservation_id}/return-photos/{photo_id}")
def operator_return_photo(
    provider_id: int, reservation_id: int, photo_id: int, op: Operator, db: DbSession
) -> Response:
    scope = Reservation.provider_id == provider_id
    return _photo_response(returns.find_photo(db, reservation_id, photo_id, scope))


@router.get("/orgs/{org_id}/reservations/{reservation_id}/inspection-photos/{photo_id}")
def borrower_inspection_photo(
    org_id: int, reservation_id: int, photo_id: int, m: Borrower, db: DbSession
) -> Response:
    scope = Reservation.borrower_org_id == org_id
    return _photo_response(returns.find_inspection_photo(db, reservation_id, photo_id, scope))


# --- M5: collection and inspection (operators) ---------------------------------------------


def _operator_url(provider_id: int, reservation_id: int) -> str:
    return f"/api/v1/providers/{provider_id}/reservations/{reservation_id}"


@router.get("/providers/{provider_id}/reservations/{reservation_id}/return")
def operator_return_page(
    provider_id: int, reservation_id: int, op: Operator, db: DbSession
) -> ReturnView:
    """The counter's return screen: units, online requests with photos, who may hand back."""
    r = service.get_for_provider(db, provider_id, reservation_id)
    return returns.operator_view(db, r, _operator_url(provider_id, reservation_id))


@router.post("/providers/{provider_id}/reservations/{reservation_id}/collect")
def collect(
    provider_id: int, reservation_id: int, body: CollectIn, op: Operator, db: DbSession
) -> ReturnView:
    r = service.get_for_provider(db, provider_id, reservation_id)
    returns.collect(
        db,
        r,
        op.user_id,
        body.asset_ids,
        body.collected_at,
        body.returned_by_id,
        body.comment,
        utcnow(),
    )
    db.commit()
    return returns.operator_view(db, r, _operator_url(provider_id, reservation_id))


@router.post("/providers/{provider_id}/reservations/{reservation_id}/assets/{asset_id}/inspect")
def inspect(
    provider_id: int,
    reservation_id: int,
    asset_id: int,
    op: Operator,
    db: DbSession,
    result: Annotated[InspectionResult, Form(description="normal or damaged")],
    reason: Annotated[str, Form(max_length=1000, description="required if damaged")] = "",
    inspected_at: Annotated[AwareDatetime | None, Form()] = None,
    comment: Annotated[str, Form(max_length=1000)] = "",
    photos: Annotated[list[UploadFile] | None, File()] = None,
) -> ReturnView:
    """Multipart. Damage photos (1-5) are required unless the unit came back through an online
    request with photos."""
    r = service.get_for_provider(db, provider_id, reservation_id)
    files = [p.file for p in photos or []]
    now = utcnow()
    returns.inspect(db, r, op.user_id, asset_id, result, reason, inspected_at, comment, files, now)
    db.commit()  # if it fails the photos stay on disk, like request_return()
    return returns.operator_view(db, r, _operator_url(provider_id, reservation_id))


@router.post("/providers/{provider_id}/reservations/{reservation_id}/corrections")
def correct(
    provider_id: int,
    reservation_id: int,
    body: CorrectionIn,
    op: Operator,
    sess: CurrentSession,
    db: DbSession,
) -> ReturnView:
    """M11 (RETURN-INSPECT-08, BR-06): correct one unit's collection time or inspection result.
    Needs re-auth: action `loan.correct`, target `"<reservation id>:<asset id>"`."""
    r = service.get_for_provider(db, provider_id, reservation_id)
    corrections.correct(db, sess, r, op.user_id, body, utcnow())
    db.commit()
    return returns.operator_view(db, r, _operator_url(provider_id, reservation_id))


@router.post(
    "/providers/{provider_id}/reservations/{reservation_id}/return-requests/{request_id}/reject"
)
def reject_return(
    provider_id: int,
    reservation_id: int,
    request_id: int,
    body: RejectReturnIn,
    op: Operator,
    db: DbSession,
) -> ReturnView:
    r = service.get_for_provider(db, provider_id, reservation_id)
    returns.reject_request(db, r, op.user_id, request_id, body.reason, utcnow())
    db.commit()
    return returns.operator_view(db, r, _operator_url(provider_id, reservation_id))


@router.get("/providers/{provider_id}/reservations/{reservation_id}/inspection-photos/{photo_id}")
def operator_inspection_photo(
    provider_id: int, reservation_id: int, photo_id: int, op: Operator, db: DbSession
) -> Response:
    scope = Reservation.provider_id == provider_id
    return _photo_response(returns.find_inspection_photo(db, reservation_id, photo_id, scope))


# --- M9: loan extension --------------------------------------------------------------------


@router.get("/orgs/{org_id}/reservations/{reservation_id}/extension")
def extension_page(org_id: int, reservation_id: int, m: Borrower, db: DbSession) -> ExtensionView:
    r = returns.get_for_borrower(db, org_id, reservation_id)
    return extensions.view(db, r, utcnow())


@router.post("/orgs/{org_id}/reservations/{reservation_id}/extension-requests", status_code=201)
def request_extension(
    org_id: int, reservation_id: int, body: ExtensionIn, m: Borrower, db: DbSession
) -> ExtensionView:
    """BR-LOAN-02: Owners, Admins and Editors of the borrower org may ask."""
    r = returns.get_for_borrower(db, org_id, reservation_id)
    now = utcnow()
    extensions.request(db, r, m.user_id, body.new_end_at, now)
    db.commit()
    return extensions.view(db, r, now)


@router.post("/orgs/{org_id}/reservations/{reservation_id}/extension-requests/{request_id}/cancel")
def cancel_extension(
    org_id: int, reservation_id: int, request_id: int, m: Borrower, db: DbSession
) -> ExtensionView:
    r = returns.get_for_borrower(db, org_id, reservation_id)
    now = utcnow()
    extensions.cancel(db, r, m.user_id, request_id, now)
    db.commit()
    return extensions.view(db, r, now)


@router.get("/providers/{provider_id}/reservations/{reservation_id}/extension")
def operator_extension_page(
    provider_id: int, reservation_id: int, op: Operator, db: DbSession
) -> ExtensionView:
    r = service.get_for_provider(db, provider_id, reservation_id)
    return extensions.view(db, r, utcnow())


@router.post(
    "/providers/{provider_id}/reservations/{reservation_id}/extension-requests/{request_id}/approve"
)
def approve_extension(
    provider_id: int, reservation_id: int, request_id: int, op: Operator, db: DbSession
) -> ExtensionView:
    r = service.get_for_provider(db, provider_id, reservation_id)
    now = utcnow()
    extensions.approve(db, r, op.user_id, request_id, now)
    db.commit()
    return extensions.view(db, r, now)


@router.post(
    "/providers/{provider_id}/reservations/{reservation_id}/extension-requests/{request_id}/reject"
)
def reject_extension(
    provider_id: int,
    reservation_id: int,
    request_id: int,
    body: RejectReturnIn,
    op: Operator,
    db: DbSession,
) -> ExtensionView:
    r = service.get_for_provider(db, provider_id, reservation_id)
    now = utcnow()
    extensions.reject(db, r, op.user_id, request_id, body.reason, now)
    db.commit()
    return extensions.view(db, r, now)
