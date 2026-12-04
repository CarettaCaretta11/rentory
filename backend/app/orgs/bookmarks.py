"""Organization bookmarks (S9: ORG-BOOKMARK-01..06, BR-BOOKMARK-01). Owner: Son (built by Kamran).

A bookmark belongs to a borrower organization (a personal one too) and is shared by its
members: every member can see them, Owners, Admins and Editors can add and delete them
(Viewers only look). One per organization x item (the item fixes the provider), at most 200
per organization. Bookmarks don't reserve anything. When a provider or item stops being public
or active, the bookmark stays but shows as unavailable, with no photo and no detail link.
"""

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.models import User
from app.catalog.models import ItemType
from app.catalog.service import representative_ids, representative_thumbnail_url
from app.orgs.models import Bookmark, Organization, OrgStatus
from app.orgs.schemas import BOOKMARK_LIMIT, BOOKMARK_PAGE_SIZE, BookmarkOut, BookmarkPage


def _available(provider: Organization, item: ItemType) -> bool:
    return provider.status == OrgStatus.ACTIVE and provider.is_public and item.is_public


def _count(db: Session, org_id: int) -> int:
    return db.scalar(select(func.count()).where(Bookmark.borrower_org_id == org_id)) or 0


def list_bookmarks(
    db: Session,
    org_id: int,
    *,
    page: int = 1,
    provider_id: int | None = None,
    item_type_id: int | None = None,
) -> BookmarkPage:
    """Newest first (BR-LIST-01), 20 per page, optionally for one provider or one item."""
    conditions = [Bookmark.borrower_org_id == org_id]
    if provider_id is not None:
        conditions.append(Bookmark.provider_id == provider_id)
    if item_type_id is not None:
        conditions.append(Bookmark.item_type_id == item_type_id)
    rows = db.execute(
        select(Bookmark, ItemType, Organization)
        .join(ItemType, ItemType.id == Bookmark.item_type_id)
        .join(Organization, Organization.id == Bookmark.provider_id)
        .where(*conditions)
        .order_by(Bookmark.created_at.desc(), Bookmark.id.desc())
        .offset((page - 1) * BOOKMARK_PAGE_SIZE)
        .limit(BOOKMARK_PAGE_SIZE)
    ).all()
    photos: dict[int, int] = {}
    for pid in {b.provider_id for b, _, _ in rows}:
        photos |= representative_ids(db, pid, [b.item_type_id for b, _, _ in rows])
    items = []
    for b, item, provider in rows:
        available = _available(provider, item)
        items.append(
            BookmarkOut(
                id=b.id,
                provider_id=provider.id,
                provider_name=provider.name,
                item_type_id=item.id,
                item_name=item.name,
                lending_target=item.lending_target,
                available=available,
                photo_url=representative_thumbnail_url(provider.id, item.id, photos.get(item.id))
                if available
                else None,
                created_at=b.created_at,
            )
        )
    total = db.scalar(select(func.count()).select_from(Bookmark).where(*conditions)) or 0
    return BookmarkPage(
        items=items,
        page=page,
        page_size=BOOKMARK_PAGE_SIZE,
        total=total,
        count=_count(db, org_id),
        limit=BOOKMARK_LIMIT,
    )


def add_bookmark(db: Session, org_id: int, user: User, item_type_id: int) -> BookmarkOut:
    """Does not commit. 404 unless the item is currently public; 409 for a duplicate or when
    the organization already has 200."""
    # Lock the organization so two members can't both add the 200th bookmark.
    db.execute(select(Organization.id).where(Organization.id == org_id).with_for_update())
    row = db.execute(
        select(ItemType, Organization)
        .join(Organization, Organization.id == ItemType.provider_id)
        .where(ItemType.id == item_type_id)
    ).first()
    if row is None or not _available(row[1], row[0]):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Item not found")
    item, provider = row
    exists = db.scalar(
        select(Bookmark.id).where(
            Bookmark.borrower_org_id == org_id, Bookmark.item_type_id == item_type_id
        )
    )
    if exists is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "This item is already bookmarked.")
    if _count(db, org_id) >= BOOKMARK_LIMIT:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"This organization already has {BOOKMARK_LIMIT} bookmarks, the most allowed. "
            "Remove one first.",
        )
    b = Bookmark(
        borrower_org_id=org_id,
        provider_id=provider.id,
        item_type_id=item.id,
        created_by_id=user.id,
    )
    db.add(b)
    try:
        db.flush()
    except IntegrityError:  # the same item added at the same moment by another member
        raise HTTPException(status.HTTP_409_CONFLICT, "This item is already bookmarked.") from None
    photo = representative_ids(db, provider.id, [item.id]).get(item.id)
    return BookmarkOut(
        id=b.id,
        provider_id=provider.id,
        provider_name=provider.name,
        item_type_id=item.id,
        item_name=item.name,
        lending_target=item.lending_target,
        available=True,
        photo_url=representative_thumbnail_url(provider.id, item.id, photo),
        created_at=b.created_at,
    )


def delete_bookmark(db: Session, org_id: int, bookmark_id: int) -> None:
    """Does not commit. Unavailable entries can be deleted too (ORG-BOOKMARK-05)."""
    b = db.get(Bookmark, bookmark_id)
    if b is None or b.borrower_org_id != org_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Bookmark not found")
    db.delete(b)
    db.flush()
