"""Catalog item type and asset operations. Owner: Lull."""

from collections import defaultdict

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.models import User
from app.catalog.models import (
    Asset,
    AssetOperatingStatus,
    AssetStatusHistory,
    Category,
    ItemType,
    ItemTypeTag,
    Tag,
)
from app.catalog.schemas import (
    CategoryOut,
    ItemTypeCreate,
    ItemTypeOut,
    ItemTypePage,
    TagOut,
)

PAGE_SIZE = 20


class CatalogNotFound(LookupError):
    """A provider-scoped catalog resource or reference was not found."""


class CatalogConflict(Exception):
    """A catalog uniqueness or relational constraint conflict occurred."""


def set_asset_status(
    db: Session, asset: Asset, status: AssetOperatingStatus, reason: str, actor: User
) -> Asset:
    """Stage an operating status change and its audit row in the caller's transaction.

    The asset must be persisted and attached to db, and the actor must have a persisted
    user ID. The caller authorizes the operation and flushes or commits, handling any
    stale write and rollback. For reactivation, repair completion, or loss recovery,
    the caller must verify the physical condition and record it in the reason.
    """
    reason = reason.strip()
    if not 1 <= len(reason) <= 1000:
        raise ValueError("Status change reason must be 1 to 1000 characters")

    status = AssetOperatingStatus(status)
    previous = asset.operating_status
    if previous == status:
        return asset

    db.add(
        AssetStatusHistory(
            asset_id=asset.id,
            before_status=previous,
            after_status=status,
            actor_id=actor.id,
            reason=reason,
        )
    )
    asset.operating_status = status
    return asset


def _commit_change(db: Session) -> None:
    try:
        db.flush()
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise CatalogConflict from error


def _tag_ids_by_type(
    db: Session, provider_id: int, item_type_ids: list[int]
) -> dict[int, list[int]]:
    result: dict[int, list[int]] = defaultdict(list)
    if item_type_ids:
        rows = db.execute(
            select(ItemTypeTag.item_type_id, ItemTypeTag.tag_id)
            .where(
                ItemTypeTag.provider_id == provider_id,
                ItemTypeTag.item_type_id.in_(item_type_ids),
            )
            .order_by(ItemTypeTag.item_type_id, ItemTypeTag.tag_id)
        )
        for item_type_id, tag_id in rows:
            result[item_type_id].append(tag_id)
    return result


def _normal_quantities(
    db: Session, *, provider_id: int, item_type_ids: list[int]
) -> dict[int, int]:
    if not item_type_ids:
        return {}
    rows = db.execute(
        select(Asset.item_type_id, func.count(Asset.id))
        .where(
            Asset.provider_id == provider_id,
            Asset.item_type_id.in_(item_type_ids),
            Asset.operating_status == AssetOperatingStatus.NORMAL,
        )
        .group_by(Asset.item_type_id)
    )
    return {item_type_id: quantity for item_type_id, quantity in rows}


def _item_type_out(item_type: ItemType, tag_ids: list[int], normal_quantity: int) -> ItemTypeOut:
    return ItemTypeOut(
        id=item_type.id,
        name=item_type.name,
        description=item_type.description,
        precautions=item_type.precautions,
        category_id=item_type.category_id,
        tag_ids=tag_ids,
        lending_target=item_type.lending_target,
        is_public=item_type.is_public,
        normal_quantity=normal_quantity,
    )


def list_item_types(db: Session, *, provider_id: int, page: int) -> ItemTypePage:
    total = db.scalar(
        select(func.count()).select_from(ItemType).where(ItemType.provider_id == provider_id)
    )
    rows = db.scalars(
        select(ItemType)
        .where(ItemType.provider_id == provider_id)
        .order_by(func.lower(ItemType.name), ItemType.id)
        .offset((page - 1) * PAGE_SIZE)
        .limit(PAGE_SIZE)
    ).all()
    tags_by_type = _tag_ids_by_type(db, provider_id, [row.id for row in rows])
    quantities_by_type = _normal_quantities(
        db, provider_id=provider_id, item_type_ids=[row.id for row in rows]
    )
    return ItemTypePage(
        items=[
            _item_type_out(row, tags_by_type[row.id], quantities_by_type.get(row.id, 0))
            for row in rows
        ],
        page=page,
        page_size=PAGE_SIZE,
        total=total or 0,
    )


def get_item_type(db: Session, *, provider_id: int, item_type_id: int) -> ItemTypeOut:
    item_type = db.scalar(
        select(ItemType).where(
            ItemType.provider_id == provider_id,
            ItemType.id == item_type_id,
        )
    )
    if item_type is None:
        raise CatalogNotFound
    tag_ids = _tag_ids_by_type(db, provider_id, [item_type.id])[item_type.id]
    quantity = _normal_quantities(db, provider_id=provider_id, item_type_ids=[item_type.id])
    return _item_type_out(item_type, tag_ids, quantity.get(item_type.id, 0))


def _validate_references(
    db: Session,
    *,
    provider_id: int,
    category_id: int,
    tag_ids: list[int] | None = None,
) -> None:
    category_exists = db.scalar(
        select(Category.id).where(
            Category.provider_id == provider_id,
            Category.id == category_id,
        )
    )
    if category_exists is None:
        raise CatalogNotFound

    if tag_ids is not None and tag_ids:
        existing_ids = set(
            db.scalars(
                select(Tag.id).where(
                    Tag.provider_id == provider_id,
                    Tag.id.in_(tag_ids),
                )
            ).all()
        )
        if existing_ids != set(tag_ids):
            raise CatalogNotFound


def create_item_type(db: Session, *, provider_id: int, body: ItemTypeCreate) -> ItemTypeOut:
    _validate_references(
        db,
        provider_id=provider_id,
        category_id=body.category_id,
        tag_ids=body.tag_ids,
    )
    item_type = ItemType(
        provider_id=provider_id,
        category_id=body.category_id,
        name=body.name,
        description=body.description,
        precautions=body.precautions,
        lending_target=body.lending_target,
        is_public=False,
    )
    db.add(item_type)
    try:
        db.flush()
    except IntegrityError as error:
        db.rollback()
        raise CatalogConflict from error
    db.add_all(
        ItemTypeTag(provider_id=provider_id, item_type_id=item_type.id, tag_id=tag_id)
        for tag_id in body.tag_ids
    )
    _commit_change(db)
    db.refresh(item_type)
    tag_ids = _tag_ids_by_type(db, provider_id, [item_type.id])[item_type.id]
    return _item_type_out(item_type, tag_ids, 0)


def update_item_type(
    db: Session,
    *,
    provider_id: int,
    item_type_id: int,
    changes: dict[str, object],
) -> ItemTypeOut:
    item_type = db.scalar(
        select(ItemType).where(
            ItemType.provider_id == provider_id,
            ItemType.id == item_type_id,
        )
    )
    if item_type is None:
        raise CatalogNotFound

    category_id = changes.get("category_id", item_type.category_id)
    tag_ids = changes.get("tag_ids")
    if not isinstance(category_id, int):
        raise CatalogNotFound
    if tag_ids is not None and (
        not isinstance(tag_ids, list) or any(not isinstance(tag_id, int) for tag_id in tag_ids)
    ):
        raise CatalogNotFound
    _validate_references(
        db,
        provider_id=provider_id,
        category_id=category_id,
        tag_ids=tag_ids,
    )

    if tag_ids is not None:
        db.execute(
            delete(ItemTypeTag).where(
                ItemTypeTag.provider_id == provider_id,
                ItemTypeTag.item_type_id == item_type_id,
            )
        )
        db.add_all(
            ItemTypeTag(provider_id=provider_id, item_type_id=item_type_id, tag_id=tag_id)
            for tag_id in tag_ids
        )
    for field, value in changes.items():
        if field != "tag_ids":
            setattr(item_type, field, value)

    _commit_change(db)
    db.refresh(item_type)
    tag_ids_out = _tag_ids_by_type(db, provider_id, [item_type.id])[item_type.id]
    quantity = _normal_quantities(db, provider_id=provider_id, item_type_ids=[item_type.id])
    return _item_type_out(item_type, tag_ids_out, quantity.get(item_type.id, 0))


def set_item_type_publication(
    db: Session,
    *,
    provider_id: int,
    item_type_id: int,
    is_public: bool,
) -> ItemTypeOut:
    item_type = db.scalar(
        select(ItemType).where(
            ItemType.provider_id == provider_id,
            ItemType.id == item_type_id,
        )
    )
    if item_type is None:
        raise CatalogNotFound

    # ITEM-CATALOG-04/05: item visibility is independent of provider visibility. BR-RES-02's
    # counter requirement applies to provider publication and intake, not this item-level flag.
    item_type.is_public = is_public
    _commit_change(db)
    db.refresh(item_type)
    tag_ids = _tag_ids_by_type(db, provider_id, [item_type.id])[item_type.id]
    quantity = _normal_quantities(db, provider_id=provider_id, item_type_ids=[item_type.id])
    return _item_type_out(item_type, tag_ids, quantity.get(item_type.id, 0))


def list_categories(db: Session, *, provider_id: int) -> list[CategoryOut]:
    rows = db.scalars(
        select(Category)
        .where(Category.provider_id == provider_id)
        .order_by(func.lower(Category.name), Category.id)
    ).all()
    return [CategoryOut(id=row.id, name=row.name) for row in rows]


def create_category(db: Session, *, provider_id: int, name: str) -> CategoryOut:
    category = Category(provider_id=provider_id, name=name)
    db.add(category)
    _commit_change(db)
    db.refresh(category)
    return CategoryOut(id=category.id, name=category.name)


def list_tags(db: Session, *, provider_id: int) -> list[TagOut]:
    rows = db.scalars(
        select(Tag).where(Tag.provider_id == provider_id).order_by(func.lower(Tag.name), Tag.id)
    ).all()
    return [TagOut(id=row.id, name=row.name) for row in rows]


def create_tag(db: Session, *, provider_id: int, name: str) -> TagOut:
    tag = Tag(provider_id=provider_id, name=name)
    db.add(tag)
    _commit_change(db)
    db.refresh(tag)
    return TagOut(id=tag.id, name=tag.name)
