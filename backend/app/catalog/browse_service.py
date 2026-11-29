"""Read-only catalog queries scoped to active public providers and public items."""

from collections import defaultdict

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.catalog.browse_schemas import (
    BrowseItem,
    BrowseItemDetail,
    BrowseLabel,
    BrowseProvider,
    BrowseProviderDetail,
    BrowseTarget,
    ItemDetailSearch,
    ItemSearch,
    ProviderSearch,
)
from app.catalog.models import Category, ItemType, ItemTypeTag, LendingTarget, Tag
from app.catalog.schemas import CatalogPage
from app.catalog.service import (
    PAGE_SIZE,
    CatalogNotFound,
    normal_quantities,
    representative_ids,
    representative_thumbnail_url,
)
from app.orgs.models import Organization, OrgKind, OrgStatus
from app.orgs.service import get_lending_policy
from app.reservations.service import availability_by_item_type

_PUBLIC_PROVIDER = (
    Organization.kind == OrgKind.PROVIDER,
    Organization.status == OrgStatus.ACTIVE,
    Organization.is_public.is_(True),
)


def _provider_out(db: Session, provider: Organization) -> BrowseProvider:
    return BrowseProvider(
        id=provider.id,
        name=provider.name,
        description=provider.description,
        counter=get_lending_policy(db, provider.id).counter,
    )


def _public_provider(db: Session, provider_id: int) -> Organization:
    provider = db.scalar(
        select(Organization).where(Organization.id == provider_id, *_PUBLIC_PROVIDER)
    )
    if provider is None:
        raise CatalogNotFound
    return provider


def list_providers(db: Session, search: ProviderSearch) -> CatalogPage[BrowseProvider]:
    conditions = list(_PUBLIC_PROVIDER)
    if search.q:
        conditions.append(
            or_(
                Organization.name.icontains(search.q, autoescape=True),
                Organization.description.icontains(search.q, autoescape=True),
            )
        )
    providers = db.scalars(
        select(Organization)
        .where(*conditions)
        .order_by(func.lower(Organization.name), Organization.id)
        .offset((search.page - 1) * PAGE_SIZE)
        .limit(PAGE_SIZE)
    ).all()
    total = db.scalar(select(func.count()).select_from(Organization).where(*conditions))
    return CatalogPage[BrowseProvider](
        items=[_provider_out(db, provider) for provider in providers],
        page=search.page,
        page_size=PAGE_SIZE,
        total=total or 0,
    )


def _visible_tags(db: Session, provider_id: int) -> list[BrowseLabel]:
    tagged_items = (
        select(ItemTypeTag.tag_id)
        .join(ItemType, ItemType.id == ItemTypeTag.item_type_id)
        .where(
            ItemTypeTag.provider_id == provider_id,
            ItemTypeTag.tag_id == Tag.id,
            ItemType.is_public.is_(True),
        )
    )
    query = (
        select(Tag.id, Tag.name)
        .where(Tag.provider_id == provider_id, tagged_items.exists())
        .order_by(func.lower(Tag.name), Tag.id)
    )
    return [BrowseLabel(id=id_, name=name) for id_, name in db.execute(query)]


def _tags_by_item(
    db: Session, provider_id: int, item_ids: list[int]
) -> dict[int, list[BrowseLabel]]:
    if not item_ids:
        return {}
    rows = db.execute(
        select(ItemTypeTag.item_type_id, Tag.id, Tag.name)
        .join(Tag, Tag.id == ItemTypeTag.tag_id)
        .where(ItemTypeTag.provider_id == provider_id, ItemTypeTag.item_type_id.in_(item_ids))
        .order_by(ItemTypeTag.item_type_id, func.lower(Tag.name), Tag.id)
    )
    tags: dict[int, list[BrowseLabel]] = defaultdict(list)
    for item_id, tag_id, name in rows:
        tags[item_id].append(BrowseLabel(id=tag_id, name=name))
    return tags


def get_provider(db: Session, provider_id: int) -> BrowseProviderDetail:
    provider = _public_provider(db, provider_id)
    categories = db.execute(
        select(Category.id, Category.name)
        .where(
            Category.provider_id == provider_id,
            select(ItemType.id)
            .where(
                ItemType.category_id == Category.id,
                ItemType.provider_id == provider_id,
                ItemType.is_public.is_(True),
            )
            .exists(),
        )
        .order_by(func.lower(Category.name), Category.id)
    )
    return BrowseProviderDetail(
        **_provider_out(db, provider).model_dump(),
        categories=[BrowseLabel(id=id_, name=name) for id_, name in categories],
        tags=_visible_tags(db, provider_id),
    )


def _item_out(
    item: ItemType,
    provider: Organization,
    category: Category,
    *,
    quantity: int,
    has_period: bool,
    representative_id: int | None,
    tags: list[BrowseLabel],
) -> BrowseItem:
    return BrowseItem(
        id=item.id,
        name=item.name,
        provider_id=provider.id,
        provider_name=provider.name,
        category=BrowseLabel(id=category.id, name=category.name),
        tags=tags,
        lending_target=item.lending_target,
        representative_thumbnail_url=representative_thumbnail_url(
            provider.id, item.id, representative_id
        ),
        quantity=quantity,
        quantity_basis="period_available" if has_period else "normal",
    )


def list_items(db: Session, provider_id: int, search: ItemSearch) -> CatalogPage[BrowseItem]:
    provider = _public_provider(db, provider_id)
    conditions = [ItemType.provider_id == provider.id, ItemType.is_public.is_(True)]
    tagged = select(ItemTypeTag.tag_id).where(
        ItemTypeTag.provider_id == provider.id,
        ItemTypeTag.item_type_id == ItemType.id,
    )
    if search.q:
        matching_tag = (
            tagged.join(Tag, Tag.id == ItemTypeTag.tag_id)
            .where(Tag.name.icontains(search.q, autoescape=True))
            .exists()
        )
        conditions.append(
            or_(
                ItemType.name.icontains(search.q, autoescape=True),
                ItemType.description.icontains(search.q, autoescape=True),
                matching_tag,
            )
        )
    if search.category is not None:
        conditions.append(ItemType.category_id == search.category)
    conditions.extend(
        tagged.where(ItemTypeTag.tag_id == tag_id).exists() for tag_id in dict.fromkeys(search.tag)
    )
    if search.target is not None:
        specific_target = (
            LendingTarget.INDIVIDUALS_ONLY
            if search.target == BrowseTarget.INDIVIDUAL
            else LendingTarget.ORGANIZATIONS_ONLY
        )
        conditions.append(ItemType.lending_target.in_((LendingTarget.BOTH, specific_target)))

    quantities = {}
    has_period = search.start is not None and search.end is not None
    if search.start is not None and search.end is not None:
        candidates = list(db.scalars(select(ItemType.id).where(*conditions)))
        quantities = availability_by_item_type(
            db, item_type_ids=candidates, start=search.start, end=search.end
        )
        conditions.append(ItemType.id.in_([id_ for id_, count in quantities.items() if count]))

    order = ItemType.created_at.desc() if search.sort == "newest" else func.lower(ItemType.name)
    rows = db.execute(
        select(ItemType, Category)
        .join(Category, Category.id == ItemType.category_id)
        .where(*conditions)
        .order_by(order, ItemType.id)
        .offset((search.page - 1) * PAGE_SIZE)
        .limit(PAGE_SIZE)
    ).all()
    total = db.scalar(select(func.count()).select_from(ItemType).where(*conditions))
    ids = [item.id for item, _ in rows]
    if not has_period:
        quantities = normal_quantities(db, provider_id=provider.id, item_type_ids=ids)
    representatives = representative_ids(db, provider.id, ids)
    tags = _tags_by_item(db, provider.id, ids)
    return CatalogPage[BrowseItem](
        items=[
            _item_out(
                item,
                provider,
                category,
                quantity=quantities.get(item.id, 0),
                has_period=has_period,
                representative_id=representatives.get(item.id),
                tags=tags.get(item.id, []),
            )
            for item, category in rows
        ],
        page=search.page,
        page_size=PAGE_SIZE,
        total=total or 0,
    )


def get_item(db: Session, item_id: int, search: ItemDetailSearch) -> BrowseItemDetail:
    query = (
        select(ItemType, Organization, Category)
        .join(Organization, Organization.id == ItemType.provider_id)
        .join(Category, Category.id == ItemType.category_id)
        .where(ItemType.id == item_id, ItemType.is_public.is_(True), *_PUBLIC_PROVIDER)
    )
    if search.provider_id is not None:
        query = query.where(ItemType.provider_id == search.provider_id)
    row = db.execute(query).one_or_none()
    if row is None:
        raise CatalogNotFound
    item, provider, category = row
    if search.start is not None and search.end is not None:
        quantities = availability_by_item_type(
            db, item_type_ids=[item.id], start=search.start, end=search.end
        )
    else:
        quantities = normal_quantities(db, provider_id=provider.id, item_type_ids=[item.id])
    representative_id = representative_ids(db, provider.id, [item.id]).get(item.id)
    summary = _item_out(
        item,
        provider,
        category,
        quantity=quantities.get(item.id, 0),
        has_period=search.start is not None,
        representative_id=representative_id,
        tags=_tags_by_item(db, provider.id, [item.id]).get(item.id, []),
    )
    return BrowseItemDetail(
        **summary.model_dump(),
        description=item.description,
        precautions=item.precautions,
        counter=get_lending_policy(db, provider.id).counter,
    )
