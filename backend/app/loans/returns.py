"""Returns: online requests with photos (M4), then collection and inspection (M5). Owner: Minh.

SRS: RETURN-REQUEST-01..07, RETURN-INSPECT-01..07, BR-RETURN-01..04, BR-LOAN-03, BR-FILE-01,
NFR-SAFETY-04. Like service.py, nothing here commits.

Per asset: ON_LOAN -> (online request) AWAITING_ONLINE_CONFIRMATION -> (collected)
AWAITING_INSPECTION -> INSPECTED_NORMAL / INSPECTED_DAMAGED. Sending a request is not
collection, and collection is not a Normal result. The loan's status is recomputed with M1 after
every step. A normally inspected unit can be lent again from max(collection + 60 min,
inspection) (BR-RETURN-04): Lull's availability and the pickup checks read collected_at and
inspected_at, so an early return frees the unit early.
"""

import logging
from datetime import datetime
from typing import BinaryIO

from fastapi import HTTPException, status
from sqlalchemy import ColumnElement, select
from sqlalchemy.orm import Session

from app.auth.models import User
from app.catalog.models import Asset, AssetOperatingStatus
from app.catalog.service import set_asset_status
from app.core import storage
from app.loans.models import (
    InspectionPhoto,
    LoanEventKind,
    ReturnOutcome,
    ReturnPhoto,
    ReturnRequest,
    ReturnRequestAsset,
)
from app.loans.schemas import (
    RecipientOut,
    ReturnPhotoOut,
    ReturnRequestAssetOut,
    ReturnRequestOut,
    ReturnUnitOut,
    ReturnView,
)
from app.loans.service import eligible_recipients, is_party, record_event
from app.loans.state import (
    AssetProgress,
    TransactionStatus,
    can_transition,
    compute_transaction_status,
)
from app.notifications.service import notify
from app.reservations.models import InspectionResult, Reservation, ReservationAsset

log = logging.getLogger(__name__)
MAX_PHOTOS = 5  # BR-RETURN-01


def _422(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail)


def get_for_borrower(db: Session, org_id: int, reservation_id: int) -> Reservation:
    """The org's reservation, row-locked like get_for_provider(), so a request, a cancel and
    the operator's collection never interleave. 404 if it isn't this org's."""
    r = db.scalar(
        select(Reservation)
        .where(Reservation.id == reservation_id, Reservation.borrower_org_id == org_id)
        .with_for_update()
    )
    if r is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    return r


def _units(db: Session, r: Reservation) -> dict[int, tuple[ReservationAsset, str]]:
    """Handed-over units by asset id, with their asset numbers, in asset-number order."""
    rows = db.execute(
        select(ReservationAsset, Asset.asset_number)
        .join(Asset, Asset.id == ReservationAsset.asset_id)
        .where(ReservationAsset.reservation_id == r.id, ReservationAsset.asset_state.is_not(None))
        .order_by(Asset.asset_number)
    ).all()
    return {ra.asset_id: (ra, number) for ra, number in rows}


def return_view(db: Session, r: Reservation, base_url: str) -> ReturnView:
    """`base_url` is the caller's reservation URL (borrower or operator side) for photo links."""
    units = _units(db, r)
    requests = db.scalars(
        select(ReturnRequest)
        .where(ReturnRequest.reservation_id == r.id)
        .order_by(ReturnRequest.id.desc())
    ).all()
    ids = [q.id for q in requests]
    links = db.scalars(
        select(ReturnRequestAsset)
        .where(ReturnRequestAsset.request_id.in_(ids))
        .order_by(ReturnRequestAsset.asset_id)
    ).all()
    photos = db.scalars(
        select(ReturnPhoto).where(ReturnPhoto.request_id.in_(ids)).order_by(ReturnPhoto.id)
    ).all()
    inspection_photos = db.scalars(
        select(InspectionPhoto)
        .where(InspectionPhoto.reservation_id == r.id)
        .order_by(InspectionPhoto.id)
    ).all()
    from app.loans.corrections import list_corrections  # avoid an import cycle

    return ReturnView(
        corrections=list_corrections(db, r),
        reservation_id=r.id,
        number=r.number,
        status=r.status,
        item_name=r.item_name_snapshot,
        return_by=r.end_at,
        units=[
            ReturnUnitOut(
                asset_id=asset_id,
                asset_number=number,
                state=ra.asset_state,
                collected_at=ra.collected_at,
                inspected_at=ra.inspected_at,
                inspection_result=ra.inspection_result,
                inspection_reason=ra.inspection_reason,
                inspection_photos=[
                    ReturnPhotoOut(
                        id=p.id, asset_ids=[asset_id], url=f"{base_url}/inspection-photos/{p.id}"
                    )
                    for p in inspection_photos
                    if p.asset_id == asset_id
                ],
            )
            for asset_id, (ra, number) in units.items()
        ],
        requests=[
            ReturnRequestOut(
                id=q.id,
                requester_id=q.requester_id,
                description=q.description,
                rejection_reason=q.rejection_reason,
                created_at=q.created_at,
                assets=[
                    ReturnRequestAssetOut(asset_id=link.asset_id, outcome=link.outcome)
                    for link in links
                    if link.request_id == q.id
                ],
                photos=[
                    ReturnPhotoOut(
                        id=p.id, asset_ids=p.asset_ids, url=f"{base_url}/return-photos/{p.id}"
                    )
                    for p in photos
                    if p.request_id == q.id
                ],
            )
            for q in requests
        ],
    )


def _discard(refs: list[storage.FileRef]) -> None:
    for ref in refs:
        try:
            storage.delete(ref)
        except OSError:
            log.exception("Could not delete unused return photo ref=%s", ref)


def submit(
    db: Session,
    r: Reservation,
    user_id: int,
    asset_ids: set[int],
    photos: list[BinaryIO],
    links: list[set[int]],
    description: str,
    now: datetime,
) -> ReturnRequest:
    """Request the return of some or all uncollected units, with 1-5 photos. `links[i]` is the
    set of selected assets photo i shows. Saved only once every photo is stored
    (RETURN-REQUEST-04); on any failure the stored photos are deleted again."""
    if r.status not in (TransactionStatus.ON_LOAN, TransactionStatus.PARTIALLY_RETURNED):
        raise HTTPException(status.HTTP_409_CONFLICT, "Nothing on this reservation to return")
    units = _units(db, r)
    if not asset_ids or asset_ids - units.keys():
        raise _422("Select items from this loan")
    for asset_id in sorted(asset_ids, key=lambda a: units[a][1]):
        ra, number = units[asset_id]
        if ra.asset_state == AssetProgress.AWAITING_ONLINE_CONFIRMATION:
            raise HTTPException(
                status.HTTP_409_CONFLICT, f"{number} already has an open return request"
            )
        if ra.asset_state != AssetProgress.ON_LOAN:
            raise HTTPException(status.HTTP_409_CONFLICT, f"{number} is already returned")

    # BR-RETURN-01: 1-5 photos, each selected asset on at least one of them
    if not 1 <= len(photos) <= MAX_PHOTOS:
        raise _422(f"Add 1 to {MAX_PHOTOS} photos")
    if len(links) != len(photos) or any(not link or link - asset_ids for link in links):
        raise _422("Link each photo to the selected items it shows")
    missing = asset_ids - set().union(*links)
    if missing:
        raise _422("No photo shows " + ", ".join(sorted(units[a][1] for a in missing)))

    refs: list[storage.FileRef] = []
    try:
        for i, photo in enumerate(photos, 1):
            try:
                refs.append(storage.save_upload(photo))
            except storage.InvalidUploadError as e:
                raise _422(f"Photo {i}: {e}") from None
        request = ReturnRequest(
            reservation_id=r.id,
            requester_id=user_id,
            description=description.strip() or None,
            created_at=now,
        )
        db.add(request)
        db.flush()
        db.add_all(ReturnRequestAsset(request_id=request.id, asset_id=a) for a in asset_ids)
        db.add_all(
            ReturnPhoto(request_id=request.id, file_ref=ref, asset_ids=sorted(link))
            for ref, link in zip(refs, links, strict=True)
        )
        for asset_id in asset_ids:
            units[asset_id][0].asset_state = AssetProgress.AWAITING_ONLINE_CONFIRMATION
        record_event(db, r.id, LoanEventKind.RETURN_REQUESTED, user_id, request.description)
        for to in {user_id, r.person_in_charge_id}:
            notify(
                db,
                user_id=to,
                event_type="reservation.return_requested",
                event_key=f"reservation:{r.id}:return_request:{request.id}",
                title=f"{r.number}: return request sent for {len(asset_ids)} x "
                f"{r.item_name_snapshot}. Not returned until the operator collects them",
                link=f"/reservations/{r.id}/return",
            )
        db.flush()
    except Exception:
        _discard(refs)
        raise
    return request


def cancel(
    db: Session, r: Reservation, user_id: int, request_id: int, asset_ids: set[int], now: datetime
) -> None:
    """The requester takes some assets back out of their open request (RETURN-REQUEST-05). The
    request itself stays as history. Assets no longer open (already cancelled) are skipped, so
    a retry does nothing."""
    request = db.scalar(
        select(ReturnRequest).where(
            ReturnRequest.id == request_id, ReturnRequest.reservation_id == r.id
        )
    )
    if request is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    if request.requester_id != user_id:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Only the person who sent this request can cancel it"
        )
    links = {
        link.asset_id: link
        for link in db.scalars(
            select(ReturnRequestAsset).where(ReturnRequestAsset.request_id == request.id)
        )
    }
    if asset_ids - links.keys():
        raise _422("Select items from this return request")
    units = _units(db, r)
    open_ = [a for a in asset_ids if links[a].closed_at is None]
    for asset_id in open_:
        links[asset_id].closed_at, links[asset_id].outcome = now, ReturnOutcome.CANCELLED
        units[asset_id][0].asset_state = AssetProgress.ON_LOAN
    if open_:
        record_event(db, r.id, LoanEventKind.RETURN_CANCELLED, user_id)


def find_photo(
    db: Session, reservation_id: int, photo_id: int, scope: ColumnElement[bool]
) -> ReturnPhoto:
    """A photo of this reservation, if `scope` (the caller's access to the reservation) holds.
    Photos are for the provider's operators and the borrower org's current Owners/Admins/Editors
    only (BR-LOAN-03); the router checks the role before calling this."""
    photo = db.scalar(
        select(ReturnPhoto)
        .join(ReturnRequest, ReturnRequest.id == ReturnPhoto.request_id)
        .join(Reservation, Reservation.id == ReturnRequest.reservation_id)
        .where(ReturnPhoto.id == photo_id, Reservation.id == reservation_id, scope)
    )
    if photo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    return photo


def find_inspection_photo(
    db: Session, reservation_id: int, photo_id: int, scope: ColumnElement[bool]
) -> InspectionPhoto:
    """Like find_photo(), for the operator's inspection evidence."""
    photo = db.scalar(
        select(InspectionPhoto)
        .join(Reservation, Reservation.id == InspectionPhoto.reservation_id)
        .where(InspectionPhoto.id == photo_id, Reservation.id == reservation_id, scope)
    )
    if photo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    return photo


# --- M5: the operator's side ----------------------------------------------------------------

_UNCOLLECTED = (AssetProgress.ON_LOAN, AssetProgress.AWAITING_ONLINE_CONFIRMATION)


def operator_view(db: Session, r: Reservation, base_url: str) -> ReturnView:
    view = return_view(db, r, base_url)
    view.returners = [RecipientOut(user_id=u.id, name=u.name) for u in eligible_recipients(db, r)]
    return view


def _check_operator(db: Session, r: Reservation, operator_id: int) -> None:
    if is_party(db, r, operator_id):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "You can't process this return because you're part of the reservation (BR-03). "
            "Ask another operator.",
        )


def _recompute(r: Reservation, units: dict[int, tuple[ReservationAsset, str]]) -> None:
    """BR-RETURN-03 via M1, from the units' current states."""
    new = compute_transaction_status(ra.asset_state for ra, _ in units.values())
    if new != r.status:
        if not can_transition(r.status, new):
            raise HTTPException(status.HTTP_409_CONFLICT, f"Reservation is {r.status}")
        r.status = new


def _requesters(db: Session, r: Reservation, asset_ids: list[int]) -> set[int | None]:
    """Who sent the online requests these collected units came back through."""
    return set(
        db.scalars(
            select(ReturnRequest.requester_id)
            .join(ReturnRequestAsset, ReturnRequestAsset.request_id == ReturnRequest.id)
            .where(
                ReturnRequest.reservation_id == r.id,
                ReturnRequestAsset.asset_id.in_(asset_ids),
                ReturnRequestAsset.outcome == ReturnOutcome.COLLECTED,
            )
        )
    )


def _tell(
    db: Session, r: Reservation, also: set[int | None], event_type: str, key: str, title: str
) -> None:
    """RETURN-INSPECT-09: the person in charge and the requester, once per event_key."""
    for user_id in {r.person_in_charge_id, *also} - {None}:
        notify(
            db,
            user_id=user_id,
            event_type=event_type,
            event_key=key,
            title=title,  # no reason or comment text (BR-MAIL-01)
            link=f"/reservations/{r.id}/return",
        )


def collect(
    db: Session,
    r: Reservation,
    operator_id: int,
    asset_ids: set[int],
    collected_at: datetime | None,
    returned_by_id: int | None,
    comment: str,
    now: datetime,
) -> None:
    """RETURN-INSPECT-02/06: the operator received these units, with or without an online
    request. They wait for inspection. Units already collected are skipped, so a retry changes
    nothing."""
    _check_operator(db, r, operator_id)
    units = _units(db, r)
    if asset_ids - units.keys():
        raise _422("Select items handed over on this loan")
    lost = [units[a][1] for a in asset_ids if units[a][0].asset_state == AssetProgress.LOSS_CLOSED]
    if lost:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{', '.join(sorted(lost))} was lost")
    todo = sorted(a for a in asset_ids if units[a][0].asset_state in _UNCOLLECTED)
    if not todo:
        return
    at = collected_at or now
    # BR-RETURN-02: the actual time, even outside opening hours
    if r.picked_up_at is None or not r.picked_up_at <= at <= now:
        raise _422("The collection time must be after the handover and not in the future")
    if returned_by_id is not None and returned_by_id not in {
        u.id for u in eligible_recipients(db, r)
    }:
        raise _422(
            "The person returning must be an Owner, Admin or Editor of the borrower organization"
        )

    open_links = db.scalars(
        select(ReturnRequestAsset)
        .join(ReturnRequest, ReturnRequest.id == ReturnRequestAsset.request_id)
        .where(
            ReturnRequest.reservation_id == r.id,
            ReturnRequestAsset.asset_id.in_(todo),
            ReturnRequestAsset.closed_at.is_(None),
        )
    )
    for link in open_links:
        link.closed_at, link.outcome = now, ReturnOutcome.COLLECTED
    for asset_id in todo:
        ra = units[asset_id][0]
        ra.asset_state = AssetProgress.AWAITING_INSPECTION
        ra.collected_at, ra.collected_by_id, ra.returned_by_id = at, operator_id, returned_by_id
    _recompute(r, units)
    event = record_event(db, r.id, LoanEventKind.COLLECTED, operator_id, comment or None)
    db.flush()
    _tell(
        db,
        r,
        _requesters(db, r, todo),
        "reservation.collected",
        f"reservation:{r.id}:collected:{event.id}",
        f"{r.number}: {len(todo)} x {r.item_name_snapshot} collected. Inspection comes next",
    )


def _online_photo_of(db: Session, r: Reservation, asset_id: int) -> bool:
    """Whether the online request this unit was collected through has a photo of it."""
    shown = db.scalars(
        select(ReturnPhoto.asset_ids)
        .join(ReturnRequest, ReturnRequest.id == ReturnPhoto.request_id)
        .join(ReturnRequestAsset, ReturnRequestAsset.request_id == ReturnRequest.id)
        .where(
            ReturnRequest.reservation_id == r.id,
            ReturnRequestAsset.asset_id == asset_id,
            ReturnRequestAsset.outcome == ReturnOutcome.COLLECTED,
        )
    )
    return any(asset_id in ids for ids in shown)


def inspect(
    db: Session,
    r: Reservation,
    operator_id: int,
    asset_id: int,
    result: InspectionResult,
    reason: str,
    inspected_at: datetime | None,
    comment: str,
    photos: list[BinaryIO],
    now: datetime,
) -> None:
    """RETURN-INSPECT-01/07: Normal or Damaged for one collected unit. Only the first result
    counts: a retry keeps it. Damaged puts the asset Under repair (NFR-SAFETY-04) but still
    resolves it, so the loan can close."""
    _check_operator(db, r, operator_id)
    units = _units(db, r)
    if asset_id not in units:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    ra, number = units[asset_id]
    if ra.inspected_at is not None:
        return  # RETURN-INSPECT-07; changing a result is a factual correction (M11)
    if ra.asset_state != AssetProgress.AWAITING_INSPECTION:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{number} hasn't been collected yet")
    if result not in (InspectionResult.NORMAL, InspectionResult.DAMAGED):
        raise _422("The result is Normal or Damaged")  # "not collected" is a correction (M11)
    damaged = result == InspectionResult.DAMAGED
    reason = reason.strip()
    if damaged and not 1 <= len(reason) <= 1000:
        raise _422("Say what is damaged (1-1000 characters)")
    at = inspected_at or now
    if ra.collected_at is None or not ra.collected_at <= at <= now:
        raise _422("The inspection time must be after the collection and not in the future")
    if len(photos) > MAX_PHOTOS:
        raise _422(f"Add at most {MAX_PHOTOS} photos")
    # BR-RETURN-01: an on-site return needs damage photos; an online one already has photos
    if damaged and not photos and not _online_photo_of(db, r, asset_id):
        raise _422(f"Add 1 to {MAX_PHOTOS} photos of the damage")

    refs: list[storage.FileRef] = []
    try:
        for i, photo in enumerate(photos, 1):
            try:
                refs.append(storage.save_upload(photo))
            except storage.InvalidUploadError as e:
                raise _422(f"Photo {i}: {e}") from None
        db.add_all(
            InspectionPhoto(reservation_id=r.id, asset_id=asset_id, file_ref=ref) for ref in refs
        )
        ra.asset_state = (
            AssetProgress.INSPECTED_DAMAGED if damaged else AssetProgress.INSPECTED_NORMAL
        )
        ra.inspected_at, ra.inspected_by_id, ra.inspection_result = at, operator_id, result
        ra.inspection_reason = reason if damaged else None
        ra.released_at = now  # the loan is done with it; BR-RETURN-04 timing still applies
        if damaged:
            asset = db.scalar(
                select(Asset)
                .where(Asset.id == asset_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            operator = db.get(User, operator_id)
            assert asset is not None and operator is not None
            note = f"Damaged on return of {r.number}: {reason}"[:1000]
            set_asset_status(db, asset, AssetOperatingStatus.UNDER_REPAIR, note, operator)
        _recompute(r, units)
        record_event(db, r.id, LoanEventKind.INSPECTED, operator_id, comment.strip() or None)
        _tell(
            db,
            r,
            _requesters(db, r, [asset_id]),
            "reservation.inspected",
            f"reservation:{r.id}:inspected:{asset_id}",
            f"{r.number}: {number} inspected, {'damaged' if damaged else 'normal'}",
        )
        db.flush()
    except Exception:
        _discard(refs)
        raise


def reject_request(
    db: Session, r: Reservation, operator_id: int, request_id: int, reason: str, now: datetime
) -> None:
    """RETURN-INSPECT-04: before collection, the operator can't confirm the return. Its open
    units stay on loan and the borrower may send a new request. A retry does nothing."""
    _check_operator(db, r, operator_id)
    request = db.scalar(
        select(ReturnRequest).where(
            ReturnRequest.id == request_id, ReturnRequest.reservation_id == r.id
        )
    )
    if request is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    open_links = db.scalars(
        select(ReturnRequestAsset).where(
            ReturnRequestAsset.request_id == request.id, ReturnRequestAsset.closed_at.is_(None)
        )
    ).all()
    if not open_links:
        return
    units = _units(db, r)
    for link in open_links:
        link.closed_at, link.outcome = now, ReturnOutcome.REJECTED
        units[link.asset_id][0].asset_state = AssetProgress.ON_LOAN
    request.rejection_reason = reason
    _recompute(r, units)
    record_event(db, r.id, LoanEventKind.RETURN_REJECTED, operator_id, reason)
    _tell(
        db,
        r,
        {request.requester_id},
        "reservation.return_rejected",
        f"reservation:{r.id}:return_request:{request.id}:rejected",
        f"{r.number}: return request not accepted. The items are still on loan",
    )
