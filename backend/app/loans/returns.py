"""Online return requests with photos (M4). Owner: Minh.

SRS: RETURN-REQUEST-01..07, BR-RETURN-01/02, BR-LOAN-03, BR-FILE-01. Like service.py, nothing
here commits. Sending a request is not collection: its assets go from ON_LOAN to
AWAITING_ONLINE_CONFIRMATION and the loan's status stays the same (M1).
"""

import logging
from datetime import datetime
from typing import BinaryIO

from fastapi import HTTPException, status
from sqlalchemy import ColumnElement, select
from sqlalchemy.orm import Session

from app.catalog.models import Asset
from app.core import storage
from app.loans.models import (
    LoanEventKind,
    ReturnOutcome,
    ReturnPhoto,
    ReturnRequest,
    ReturnRequestAsset,
)
from app.loans.schemas import (
    ReturnPhotoOut,
    ReturnRequestAssetOut,
    ReturnRequestOut,
    ReturnUnitOut,
    ReturnView,
)
from app.loans.service import record_event
from app.loans.state import AssetProgress, TransactionStatus
from app.notifications.service import notify
from app.reservations.models import Reservation, ReservationAsset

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


def return_view(db: Session, r: Reservation, photo_url: str) -> ReturnView:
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
    return ReturnView(
        reservation_id=r.id,
        number=r.number,
        status=r.status,
        item_name=r.item_name_snapshot,
        return_by=r.end_at,
        units=[
            ReturnUnitOut(asset_id=asset_id, asset_number=number, state=ra.asset_state)
            for asset_id, (ra, number) in units.items()
        ],
        requests=[
            ReturnRequestOut(
                id=q.id,
                requester_id=q.requester_id,
                description=q.description,
                created_at=q.created_at,
                assets=[
                    ReturnRequestAssetOut(asset_id=link.asset_id, outcome=link.outcome)
                    for link in links
                    if link.request_id == q.id
                ],
                photos=[
                    ReturnPhotoOut(id=p.id, asset_ids=p.asset_ids, url=f"{photo_url}/{p.id}")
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
        record_event(db, r.id, LoanEventKind.RETURN_REQUESTED, user_id)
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
