"""Catalog item type and asset operations. Owner: Lull."""

from collections import defaultdict

from sqlalchemy import case, delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app.auth.models import User, UserSession
from app.catalog.models import (
    Asset,
    AssetOperatingStatus,
    AssetStatusHistory,
    Category,
    ItemType,
    ItemTypePhoto,
    ItemTypeTag,
    Tag,
)
from app.catalog.schemas import (
    AffectedReservation,
    AssetCreate,
    AssetHistoryOut,
    AssetOut,
    AssetPatch,
    AssetStatusOut,
    AssetStatusPatch,
    CatalogPage,
    CategoryOut,
    CategoryUsageOut,
    InventoryCounts,
    InventoryItem,
    ItemTypeCreate,
    ItemTypeOut,
    ItemTypePage,
    TagOut,
)
from app.loans.state import AssetProgress, TransactionStatus
from app.reservations.models import Reservation, ReservationAsset

PAGE_SIZE = 20
ON_LOAN_STATES = (AssetProgress.ON_LOAN, AssetProgress.AWAITING_ONLINE_CONFIRMATION)
ACTIVE_LOAN_STATES = (*ON_LOAN_STATES, AssetProgress.AWAITING_INSPECTION)


class CatalogNotFound(LookupError):
    """A provider-scoped catalog resource or reference was not found."""


class CatalogConflict(Exception):
    """A catalog uniqueness or relational constraint conflict occurred."""


class TaxonomyConflict(CatalogConflict):
    def __init__(self, code: str, message: str, *, item_type_count: int | None = None):
        super().__init__(message)
        self.code = code
        self.item_type_count = item_type_count


class InvalidCategoryReplacement(ValueError):
    """The source and replacement categories are the same."""


def _lock_taxonomy(db: Session, provider_id: int) -> None:
    # Two-key advisory namespace "L8TX", separate from reservation bigint advisory locks.
    # Acquire before any item row writes; no provider row or asset lock is taken here.
    db.execute(
        text("SELECT pg_advisory_xact_lock(:namespace, :provider_id)"),
        {"namespace": 0x4C385458, "provider_id": provider_id},
    )


class AssetVersionConflict(CatalogConflict):
    def __init__(self, current: AssetOut) -> None:
        self.current = current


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


def normal_quantities(db: Session, *, provider_id: int, item_type_ids: list[int]) -> dict[int, int]:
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


def representative_ids(db: Session, provider_id: int, item_type_ids: list[int]) -> dict[int, int]:
    if not item_type_ids:
        return {}
    rows = db.execute(
        select(ItemTypePhoto.item_type_id, ItemTypePhoto.id).where(
            ItemTypePhoto.provider_id == provider_id,
            ItemTypePhoto.item_type_id.in_(item_type_ids),
            ItemTypePhoto.is_representative.is_(True),
        )
    )
    return {item_type_id: photo_id for item_type_id, photo_id in rows}


def representative_thumbnail_url(
    provider_id: int, item_type_id: int, photo_id: int | None
) -> str | None:
    if photo_id is None:
        return None
    return f"/api/v1/providers/{provider_id}/item-types/{item_type_id}/photos/{photo_id}/thumbnail"


def _item_type_out(
    item_type: ItemType,
    tag_ids: list[int],
    normal_quantity: int,
    representative_id: int | None = None,
) -> ItemTypeOut:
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
        representative_thumbnail_url=representative_thumbnail_url(
            item_type.provider_id, item_type.id, representative_id
        ),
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
    item_type_ids = [row.id for row in rows]
    tags_by_type = _tag_ids_by_type(db, provider_id, item_type_ids)
    quantities_by_type = normal_quantities(db, provider_id=provider_id, item_type_ids=item_type_ids)
    representatives = representative_ids(db, provider_id, item_type_ids)
    return ItemTypePage(
        items=[
            _item_type_out(
                row,
                tags_by_type[row.id],
                quantities_by_type.get(row.id, 0),
                representatives.get(row.id),
            )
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
    quantity = normal_quantities(db, provider_id=provider_id, item_type_ids=[item_type.id])
    representative_id = representative_ids(db, provider_id, [item_type.id]).get(item_type.id)
    return _item_type_out(item_type, tag_ids, quantity.get(item_type.id, 0), representative_id)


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
    _lock_taxonomy(db, provider_id)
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
    _lock_taxonomy(db, provider_id)
    item_type = db.scalar(
        select(ItemType)
        .where(
            ItemType.provider_id == provider_id,
            ItemType.id == item_type_id,
        )
        .execution_options(populate_existing=True)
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
    quantity = normal_quantities(db, provider_id=provider_id, item_type_ids=[item_type.id])
    representative_id = representative_ids(db, provider_id, [item_type.id]).get(item_type.id)
    return _item_type_out(item_type, tag_ids_out, quantity.get(item_type.id, 0), representative_id)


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
    quantity = normal_quantities(db, provider_id=provider_id, item_type_ids=[item_type.id])
    representative_id = representative_ids(db, provider_id, [item_type.id]).get(item_type.id)
    return _item_type_out(item_type, tag_ids, quantity.get(item_type.id, 0), representative_id)


def list_categories(db: Session, *, provider_id: int) -> list[CategoryUsageOut]:
    usage = (
        select(ItemType.category_id, func.count().label("item_type_count"))
        .where(ItemType.provider_id == provider_id)
        .group_by(ItemType.category_id)
        .subquery()
    )
    rows = db.execute(
        select(Category, func.coalesce(usage.c.item_type_count, 0))
        .outerjoin(usage, usage.c.category_id == Category.id)
        .where(Category.provider_id == provider_id)
        .order_by(func.lower(Category.name), Category.id)
    )
    return [
        CategoryUsageOut(id=row.id, name=row.name, item_type_count=count) for row, count in rows
    ]


def create_category(db: Session, *, provider_id: int, name: str) -> CategoryOut:
    _lock_taxonomy(db, provider_id)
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
    _lock_taxonomy(db, provider_id)
    tag = Tag(provider_id=provider_id, name=name)
    db.add(tag)
    _commit_change(db)
    db.refresh(tag)
    return TagOut(id=tag.id, name=tag.name)


def _taxonomy_row[T: (Category, Tag)](
    db: Session, model: type[T], provider_id: int, label_id: int
) -> T:
    row = db.scalar(
        select(model)
        .where(model.provider_id == provider_id, model.id == label_id)
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise CatalogNotFound
    return row


def rename_label(
    db: Session, model: type[Category] | type[Tag], provider_id: int, label_id: int, name: str
) -> CategoryOut | TagOut:
    _lock_taxonomy(db, provider_id)
    row = _taxonomy_row(db, model, provider_id, label_id)
    row.name = name
    try:
        _commit_change(db)
    except CatalogConflict as error:
        raise TaxonomyConflict("duplicate_name", "This name is already in use.") from error
    response = CategoryOut if isinstance(row, Category) else TagOut
    return response(id=row.id, name=row.name)


def delete_category(
    db: Session, *, provider_id: int, category_id: int, replacement_category_id: int | None
) -> None:
    _lock_taxonomy(db, provider_id)
    category = _taxonomy_row(db, Category, provider_id, category_id)
    if replacement_category_id == category_id:
        raise InvalidCategoryReplacement("Choose a different replacement category.")
    matches = (ItemType.provider_id == provider_id, ItemType.category_id == category_id)
    if replacement_category_id is None:
        count = db.scalar(select(func.count()).select_from(ItemType).where(*matches))
        if count:
            raise TaxonomyConflict(
                "category_in_use",
                "Choose a replacement category before deleting this category.",
                item_type_count=count,
            )
    else:
        replacement = _taxonomy_row(db, Category, provider_id, replacement_category_id)
        try:
            db.execute(update(ItemType).where(*matches).values(category_id=replacement.id))
        except IntegrityError as error:
            db.rollback()
            raise CatalogConflict from error
    db.delete(category)
    _commit_change(db)


def delete_tag(db: Session, *, provider_id: int, tag_id: int) -> None:
    _lock_taxonomy(db, provider_id)
    db.delete(_taxonomy_row(db, Tag, provider_id, tag_id))
    _commit_change(db)


def _asset_loan_progress():
    return (
        select(ReservationAsset.asset_state)
        .join(Reservation, Reservation.id == ReservationAsset.reservation_id)
        .where(
            ReservationAsset.asset_id == Asset.id,
            Reservation.provider_id == Asset.provider_id,
            ReservationAsset.released_at.is_(None),
            ReservationAsset.asset_state.in_(ACTIVE_LOAN_STATES),
        )
        .order_by(
            case((ReservationAsset.asset_state.in_(ON_LOAN_STATES), 0), else_=1),
            ReservationAsset.reservation_id.desc(),
        )
        .limit(1)
        .correlate(Asset)
        .scalar_subquery()
    )


def _asset_out(asset: Asset, loan_progress: AssetProgress | None) -> AssetOut:
    return AssetOut(
        id=asset.id,
        item_type_id=asset.item_type_id,
        asset_number=asset.asset_number,
        serial=asset.serial,
        remarks=asset.remarks,
        operating_status=asset.operating_status,
        version=asset.version,
        loan_progress=loan_progress,
    )


def _scoped_asset(db: Session, provider_id: int, asset_id: int):
    row = db.execute(
        select(Asset, _asset_loan_progress())
        .where(Asset.provider_id == provider_id, Asset.id == asset_id)
        .execution_options(populate_existing=True)
    ).one_or_none()
    if row is None:
        raise CatalogNotFound
    return row


def list_assets(
    db: Session, *, provider_id: int, item_type_id: int, page: int
) -> CatalogPage[AssetOut]:
    _require_asset_item_type(db, provider_id, item_type_id)
    scope = (Asset.provider_id == provider_id, Asset.item_type_id == item_type_id)
    total = db.scalar(select(func.count()).select_from(Asset).where(*scope))
    rows = db.execute(
        select(Asset, _asset_loan_progress())
        .where(*scope)
        .order_by(Asset.id)
        .offset((page - 1) * PAGE_SIZE)
        .limit(PAGE_SIZE)
    )
    return CatalogPage[AssetOut](
        items=[_asset_out(asset, progress) for asset, progress in rows],
        page=page,
        page_size=PAGE_SIZE,
        total=total or 0,
    )


def _require_asset_item_type(db: Session, provider_id: int, item_type_id: int) -> None:
    if (
        db.scalar(
            select(ItemType.id).where(
                ItemType.provider_id == provider_id, ItemType.id == item_type_id
            )
        )
        is None
    ):
        raise CatalogNotFound


def register_assets(
    db: Session, *, provider_id: int, item_type_id: int, entries: list[AssetCreate]
) -> list[AssetOut]:
    # Sequence allocations survive rollback. Retry only collisions with pre-existing labels.
    _require_asset_item_type(db, provider_id, item_type_id)
    for _ in range(3):
        ids = db.scalars(
            text(
                "SELECT nextval(pg_get_serial_sequence('assets', 'id')) "
                "FROM generate_series(1, :quantity)"
            ),
            {"quantity": len(entries)},
        )
        assets = [
            Asset(
                id=asset_id,
                provider_id=provider_id,
                item_type_id=item_type_id,
                asset_number=f"A-{asset_id}",
                serial=entry.serial,
                remarks=entry.remarks,
            )
            for asset_id, entry in zip(ids, entries, strict=True)
        ]
        try:
            with db.begin_nested():
                db.add_all(assets)
                db.flush()
                result = [_asset_out(asset, None) for asset in assets]
        except IntegrityError as error:
            if getattr(getattr(error.orig, "diag", None), "constraint_name", None) != (
                "uq_assets_provider_id_asset_number"
            ):
                raise
        else:
            db.commit()
            return result
    raise CatalogConflict("Could not allocate unique asset numbers")


def _versioned_asset(db: Session, provider_id: int, asset_id: int, version: int):
    asset, progress = _scoped_asset(db, provider_id, asset_id)
    if asset.version != version:
        raise AssetVersionConflict(_asset_out(asset, progress))
    return asset, progress


def _flush_asset_edit(db: Session, provider_id: int, asset_id: int) -> None:
    try:
        db.flush()
    except StaleDataError:
        db.rollback()
        raise AssetVersionConflict(_asset_out(*_scoped_asset(db, provider_id, asset_id))) from None


def update_asset(db: Session, *, provider_id: int, asset_id: int, body: AssetPatch) -> AssetOut:
    asset, progress = _versioned_asset(db, provider_id, asset_id, body.version)
    for field, value in body.model_dump(exclude={"version"}, exclude_unset=True).items():
        setattr(asset, field, value)
    _flush_asset_edit(db, provider_id, asset_id)
    result = _asset_out(asset, progress)
    db.commit()
    return result


def update_asset_status(
    db: Session,
    *,
    provider_id: int,
    asset_id: int,
    body: AssetStatusPatch,
    actor: User,
    sess: UserSession,
) -> AssetStatusOut:
    from app.loans.lifecycle import check_status_change  # here: app.loans imports this module

    asset, progress = _versioned_asset(db, provider_id, asset_id, body.version)
    changed = asset.operating_status != body.status
    check_status_change(db, sess, asset, body.status, body.inspected, body.reason, actor)  # M10
    set_asset_status(db, asset, body.status, body.reason, actor)
    _flush_asset_edit(db, provider_id, asset_id)
    affected = []
    if changed:  # back to Normal too: ITEM-LIFECYCLE-02 shows the later reservations
        rows = db.execute(
            select(Reservation.id, Reservation.number)
            .join(ReservationAsset, ReservationAsset.reservation_id == Reservation.id)
            .where(
                ReservationAsset.asset_id == asset_id,
                ReservationAsset.released_at.is_(None),
                ReservationAsset.asset_state.is_(None),
                Reservation.provider_id == provider_id,
                Reservation.picked_up_at.is_(None),
                Reservation.status.in_(
                    (TransactionStatus.PENDING_APPROVAL, TransactionStatus.CONFIRMED)
                ),
            )
            .order_by(Reservation.start_at, Reservation.id)
        )
        affected = [AffectedReservation(id=row.id, number=row.number) for row in rows]
    result = AssetStatusOut(asset=_asset_out(asset, progress), affected_reservations=affected)
    db.commit()
    return result


def list_asset_history(
    db: Session, *, provider_id: int, asset_id: int, page: int
) -> CatalogPage[AssetHistoryOut]:
    _scoped_asset(db, provider_id, asset_id)
    scope = AssetStatusHistory.asset_id == asset_id
    total = db.scalar(select(func.count()).select_from(AssetStatusHistory).where(scope))
    rows = db.execute(
        select(AssetStatusHistory, User.name)
        .outerjoin(User, User.id == AssetStatusHistory.actor_id)
        .where(scope)
        .order_by(AssetStatusHistory.changed_at.desc(), AssetStatusHistory.id.desc())
        .offset((page - 1) * PAGE_SIZE)
        .limit(PAGE_SIZE)
    )
    return CatalogPage[AssetHistoryOut](
        items=[
            AssetHistoryOut(
                before_status=entry.before_status,
                after_status=entry.after_status,
                actor_id=entry.actor_id,
                actor_name=name.strip() or None if name else None,
                changed_at=entry.changed_at,
                reason=entry.reason,
            )
            for entry, name in rows
        ],
        page=page,
        page_size=PAGE_SIZE,
        total=total or 0,
    )


def list_inventory(db: Session, *, provider_id: int, page: int) -> CatalogPage[InventoryItem]:
    scope = ItemType.provider_id == provider_id
    total = db.scalar(select(func.count()).select_from(ItemType).where(scope))
    types = db.execute(
        select(ItemType.id, ItemType.name)
        .where(scope)
        .order_by(func.lower(ItemType.name), ItemType.id)
        .offset((page - 1) * PAGE_SIZE)
        .limit(PAGE_SIZE)
    ).all()
    counts = {item.id: InventoryCounts() for item in types}
    if types:
        assets = (
            select(Asset.item_type_id, Asset.operating_status, _asset_loan_progress().label("loan"))
            .where(Asset.provider_id == provider_id, Asset.item_type_id.in_(counts))
            .subquery()
        )
        for item_id, operating, loan, quantity in db.execute(
            select(
                assets.c.item_type_id, assets.c.operating_status, assets.c.loan, func.count()
            ).group_by(assets.c.item_type_id, assets.c.operating_status, assets.c.loan)
        ):
            item_counts = counts[item_id]
            setattr(item_counts, operating.value, getattr(item_counts, operating.value) + quantity)
            if loan in ON_LOAN_STATES:
                item_counts.on_loan += quantity
            elif loan == AssetProgress.AWAITING_INSPECTION:
                item_counts.awaiting_inspection += quantity
    return CatalogPage[InventoryItem](
        items=[
            InventoryItem(item_type_id=item.id, name=item.name, counts=counts[item.id])
            for item in types
        ],
        page=page,
        page_size=PAGE_SIZE,
        total=total or 0,
    )
