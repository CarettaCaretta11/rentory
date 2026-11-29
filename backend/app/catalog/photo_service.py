"""Catalog photo associations, visibility, and transaction handling."""

import logging
from typing import BinaryIO

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalog.models import ItemType, ItemTypePhoto
from app.catalog.service import CatalogConflict, CatalogNotFound
from app.core import storage
from app.orgs.models import CAN_BORROW, PROVIDER_ROLES, Membership, Organization, OrgKind, OrgStatus
from app.reservations.models import Reservation

log = logging.getLogger(__name__)
MAX_PHOTOS = 5


class PhotoLimitReached(CatalogConflict):
    """The type already has the maximum number of photos."""


def _item(db: Session, provider_id: int, item_type_id: int, *, lock: bool = False) -> ItemType:
    query = select(ItemType).where(ItemType.provider_id == provider_id, ItemType.id == item_type_id)
    if lock:
        query = query.with_for_update()
    item = db.scalar(query.execution_options(populate_existing=True))
    if item is None:
        raise CatalogNotFound
    return item


def require_photo_view(
    db: Session, provider_id: int, item_type_id: int, user_id: int, reservation_id: int | None
) -> None:
    item = _item(db, provider_id, item_type_id)
    provider = db.get(Organization, provider_id)
    if provider is None or provider.kind != OrgKind.PROVIDER:
        raise CatalogNotFound

    if provider.status == OrgStatus.ACTIVE and provider.is_public and item.is_public:
        return

    # BR-ORG-02: current provider staff retain read access to their own retained material.
    # Photo routes require CurrentUser, and writes still require an active provider.
    if (
        db.scalar(
            select(Membership.id).where(
                Membership.organization_id == provider_id,
                Membership.user_id == user_id,
                Membership.role.in_(PROVIDER_ROLES),
            )
        )
        is not None
    ):
        return

    # ITEM-SEARCH-07: borrowers can also read within a matching transaction.
    # Recheck their current organization role.
    if (
        reservation_id is not None
        and db.scalar(
            select(Reservation.id)
            .join(Organization, Organization.id == Reservation.borrower_org_id)
            .join(Membership, Membership.organization_id == Organization.id)
            .where(
                Reservation.id == reservation_id,
                Reservation.provider_id == provider_id,
                Reservation.item_type_id == item_type_id,
                Organization.kind.in_((OrgKind.PERSONAL, OrgKind.GROUP)),
                Organization.status == OrgStatus.ACTIVE,
                Membership.user_id == user_id,
                Membership.role.in_(CAN_BORROW),
            )
        )
        is not None
    ):
        return
    raise CatalogNotFound


def list_photos(db: Session, provider_id: int, item_type_id: int) -> list[ItemTypePhoto]:
    return list(
        db.scalars(
            select(ItemTypePhoto)
            .where(
                ItemTypePhoto.provider_id == provider_id,
                ItemTypePhoto.item_type_id == item_type_id,
            )
            .order_by(ItemTypePhoto.sort_order)
        )
    )


def get_photo(db: Session, provider_id: int, item_type_id: int, photo_id: int) -> ItemTypePhoto:
    photo = db.scalar(
        select(ItemTypePhoto).where(
            ItemTypePhoto.provider_id == provider_id,
            ItemTypePhoto.item_type_id == item_type_id,
            ItemTypePhoto.id == photo_id,
        )
    )
    if photo is None:
        raise CatalogNotFound
    return photo


def _cleanup(ref: storage.FileRef) -> None:
    try:
        storage.delete(ref)
    except OSError:
        # The DB association is already absent. Keep the ref for operational retry.
        log.exception("Could not clean up unassociated catalog photo ref=%s", ref)


def upload_photo(db: Session, provider_id: int, item_type_id: int, file: BinaryIO) -> ItemTypePhoto:
    _item(db, provider_id, item_type_id)
    ref = storage.save_upload(file)
    try:
        _item(db, provider_id, item_type_id, lock=True)
        photos = list_photos(db, provider_id, item_type_id)
        if len(photos) >= MAX_PHOTOS:
            raise PhotoLimitReached
        used = {photo.sort_order for photo in photos}
        photo = ItemTypePhoto(
            provider_id=provider_id,
            item_type_id=item_type_id,
            file_ref=ref,
            sort_order=next(position for position in range(MAX_PHOTOS) if position not in used),
            is_representative=not photos,
        )
        db.add(photo)
        db.flush()
    except Exception:
        try:
            db.rollback()
        finally:
            _cleanup(ref)
        raise

    try:
        db.commit()
    except Exception:
        # A disconnected commit can have an unknown outcome. Retain the blob in
        # that case so a committed association can never lose its bytes.
        db.rollback()
        try:
            linked = db.scalar(select(ItemTypePhoto.id).where(ItemTypePhoto.file_ref == ref))
        except Exception:
            log.exception("Could not reconcile catalog upload ref=%s after commit failure", ref)
        else:
            if linked is None:
                _cleanup(ref)
        raise
    return photo


def select_representative(
    db: Session, provider_id: int, item_type_id: int, photo_id: int
) -> ItemTypePhoto:
    _item(db, provider_id, item_type_id, lock=True)
    target = get_photo(db, provider_id, item_type_id, photo_id)
    if not target.is_representative:
        for photo in list_photos(db, provider_id, item_type_id):
            if photo.is_representative:
                photo.is_representative = False
        db.flush()
        target.is_representative = True
    db.commit()
    return target


def delete_photo(db: Session, provider_id: int, item_type_id: int, photo_id: int) -> None:
    _item(db, provider_id, item_type_id, lock=True)
    photo = get_photo(db, provider_id, item_type_id, photo_id)
    if photo.is_representative:
        replacement = db.scalar(
            select(ItemTypePhoto)
            .where(
                ItemTypePhoto.provider_id == provider_id,
                ItemTypePhoto.item_type_id == item_type_id,
                ItemTypePhoto.id != photo_id,
            )
            .order_by(ItemTypePhoto.created_at, ItemTypePhoto.id)
            .limit(1)
        )
    else:
        replacement = None

    ref = photo.file_ref
    db.delete(photo)
    db.flush()
    if replacement is not None:
        replacement.is_representative = True
    db.commit()
    _cleanup(ref)
