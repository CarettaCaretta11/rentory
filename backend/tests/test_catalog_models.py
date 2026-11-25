"""Database constraint tests for catalog models."""

from uuid import uuid4

import pytest
from sqlalchemy import delete
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app.catalog.models import (
    Asset,
    AssetOperatingStatus,
    AssetStatusHistory,
    Category,
    ItemType,
    ItemTypePhoto,
    ItemTypeTag,
    LendingTarget,
    Tag,
)
from app.orgs.models import Organization, OrgKind, OrgStatus


def _provider(db: Session, name: str) -> Organization:
    provider = Organization(
        kind=OrgKind.PROVIDER,
        name=name,
        status=OrgStatus.ACTIVE,
        is_public=True,
    )
    db.add(provider)
    db.flush()
    return provider


def _category(db: Session, provider: Organization, name: str = "Equipment") -> Category:
    category = Category(provider_id=provider.id, name=name)
    db.add(category)
    db.flush()
    return category


def _item_type(db: Session, provider: Organization, category: Category, **overrides) -> ItemType:
    values = {
        "provider_id": provider.id,
        "category_id": category.id,
        "name": "Tent",
        "description": "A camping tent.",
        "lending_target": LendingTarget.BOTH,
    }
    values.update(overrides)
    item_type = ItemType(**values)
    db.add(item_type)
    db.flush()
    return item_type


def _asset(
    db: Session,
    provider: Organization,
    item_type: ItemType,
    asset_number: str = "TENT-001",
    **overrides,
) -> Asset:
    asset = Asset(
        provider_id=provider.id,
        item_type_id=item_type.id,
        asset_number=asset_number,
        **overrides,
    )
    db.add(asset)
    db.flush()
    return asset


def _assert_database_rejects(db: Session, row) -> None:
    """Assert a database constraint rejects this row, without discarding fixture setup."""
    with pytest.raises((DataError, IntegrityError)), db.begin_nested():
        db.add(row)
        db.flush()


def test_item_type_and_asset_create_with_database_defaults(db):
    provider = _provider(db, "Clubs Union")
    category = _category(db, provider)

    item_type = _item_type(db, provider, category)
    asset = _asset(db, provider, item_type)
    db.refresh(asset)

    assert item_type.provider_id == provider.id
    assert asset.operating_status == AssetOperatingStatus.NORMAL
    assert asset.version == 1


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("name", ""),
        ("name", "n" * 101),
        ("description", ""),
        ("description", "d" * 5001),
        ("precautions", "p" * 3001),
    ],
)
def test_item_type_length_constraints_are_enforced_by_database(db, field, value):
    provider = _provider(db, "Clubs Union")
    category = _category(db, provider)
    _assert_database_rejects(db, _item_type_row(provider, category, **{field: value}))


def _item_type_row(provider: Organization, category: Category, **overrides) -> ItemType:
    values = {
        "provider_id": provider.id,
        "category_id": category.id,
        "name": "Tent",
        "description": "A camping tent.",
        "lending_target": LendingTarget.BOTH,
    }
    values.update(overrides)
    return ItemType(**values)


@pytest.mark.parametrize("model", [Category, Tag])
@pytest.mark.parametrize("name", ["", "x" * 31])
def test_category_and_tag_name_lengths_are_enforced_by_database(db, model, name):
    provider = _provider(db, "Clubs Union")
    _assert_database_rejects(db, model(provider_id=provider.id, name=name))


@pytest.mark.parametrize(("field", "value"), [("serial", "s" * 101), ("remarks", "r" * 1001)])
def test_asset_optional_text_length_limits_are_enforced_by_database(db, field, value):
    provider = _provider(db, "Clubs Union")
    category = _category(db, provider)
    item_type = _item_type(db, provider, category)
    _assert_database_rejects(db, _asset_row(provider, item_type, **{field: value}))


def _asset_row(
    provider: Organization, item_type: ItemType, asset_number: str = "TENT-001", **overrides
) -> Asset:
    values = {
        "provider_id": provider.id,
        "item_type_id": item_type.id,
        "asset_number": asset_number,
    }
    values.update(overrides)
    return Asset(**values)


@pytest.mark.parametrize("model", [Category, Tag])
def test_normalized_category_and_tag_names_are_unique_per_provider(db, model):
    provider = _provider(db, "Clubs Union")
    db.add(model(provider_id=provider.id, name="  Gear  "))
    db.flush()

    _assert_database_rejects(db, model(provider_id=provider.id, name="gear"))


def test_categories_and_tags_with_same_name_are_allowed_for_different_providers(db):
    first = _provider(db, "Provider One")
    second = _provider(db, "Provider Two")

    db.add_all(
        [
            Category(provider_id=first.id, name="Gear"),
            Category(provider_id=second.id, name="gear"),
            Tag(provider_id=first.id, name="Outdoor"),
            Tag(provider_id=second.id, name="outdoor"),
        ]
    )
    db.flush()


def test_item_type_cannot_use_another_providers_category(db):
    first = _provider(db, "Provider One")
    second = _provider(db, "Provider Two")
    category = _category(db, first)

    _assert_database_rejects(db, _item_type_row(second, category))


def test_item_type_cannot_link_to_another_providers_tag(db):
    first = _provider(db, "Provider One")
    second = _provider(db, "Provider Two")
    first_category = _category(db, first)
    item_type = _item_type(db, first, first_category)
    tag = Tag(provider_id=second.id, name="Outdoor")
    db.add(tag)
    db.flush()

    _assert_database_rejects(
        db, ItemTypeTag(provider_id=first.id, item_type_id=item_type.id, tag_id=tag.id)
    )


def test_asset_cannot_belong_to_another_providers_item_type(db):
    first = _provider(db, "Provider One")
    second = _provider(db, "Provider Two")
    category = _category(db, first)
    item_type = _item_type(db, first, category)

    _assert_database_rejects(db, _asset_row(second, item_type))


def test_asset_number_is_unique_within_provider_but_not_globally(db):
    first = _provider(db, "Provider One")
    second = _provider(db, "Provider Two")
    first_type = _item_type(db, first, _category(db, first))
    second_type = _item_type(db, second, _category(db, second))
    _asset(db, first, first_type, "SHARED-001")

    _assert_database_rejects(db, _asset_row(first, first_type, "SHARED-001"))
    _asset(db, second, second_type, "SHARED-001")


def test_photo_positions_allow_five_photos_and_reject_a_sixth(db):
    provider = _provider(db, "Clubs Union")
    item_type = _item_type(db, provider, _category(db, provider))
    photos = [
        ItemTypePhoto(
            provider_id=provider.id,
            item_type_id=item_type.id,
            file_ref=f"{uuid4()}.jpg",
            sort_order=position,
            is_representative=position == 0,
        )
        for position in range(5)
    ]
    db.add_all(photos)
    db.flush()

    _assert_database_rejects(
        db,
        ItemTypePhoto(
            provider_id=provider.id,
            item_type_id=item_type.id,
            file_ref=f"{uuid4()}.png",
            sort_order=5,
        ),
    )


def test_item_type_allows_at_most_one_representative_photo(db):
    provider = _provider(db, "Clubs Union")
    item_type = _item_type(db, provider, _category(db, provider))
    db.add(
        ItemTypePhoto(
            provider_id=provider.id,
            item_type_id=item_type.id,
            file_ref=f"{uuid4()}.jpg",
            sort_order=0,
            is_representative=True,
        )
    )
    db.flush()

    _assert_database_rejects(
        db,
        ItemTypePhoto(
            provider_id=provider.id,
            item_type_id=item_type.id,
            file_ref=f"{uuid4()}.jpg",
            sort_order=1,
            is_representative=True,
        ),
    )


def test_duplicate_item_type_tag_association_is_rejected(db):
    provider = _provider(db, "Clubs Union")
    item_type = _item_type(db, provider, _category(db, provider))
    tag = Tag(provider_id=provider.id, name="Outdoor")
    db.add(tag)
    db.flush()
    link = ItemTypeTag(provider_id=provider.id, item_type_id=item_type.id, tag_id=tag.id)
    db.add(link)
    db.flush()

    _assert_database_rejects(
        db, ItemTypeTag(provider_id=provider.id, item_type_id=item_type.id, tag_id=tag.id)
    )


def test_asset_optimistic_concurrency_rejects_stale_update(engine):
    token = uuid4().hex[:8]
    with Session(engine) as creator:
        provider = _provider(creator, f"P-{token}")
        category = _category(creator, provider)
        item_type = _item_type(creator, provider, category)
        asset = _asset(creator, provider, item_type, f"A-{token}")
        asset_id = asset.id
        provider_id = provider.id
        category_id = category.id
        item_type_id = item_type.id
        creator.commit()

    try:
        with Session(engine) as current, Session(engine) as stale:
            current_asset = current.get(Asset, asset_id)
            stale_asset = stale.get(Asset, asset_id)
            assert current_asset is not None and stale_asset is not None

            current_asset.remarks = "updated first"
            current.commit()

            stale_asset.remarks = "outdated edit"
            with pytest.raises(StaleDataError):
                stale.commit()
            stale.rollback()
    finally:
        with Session(engine) as cleanup:
            cleanup.execute(
                delete(AssetStatusHistory).where(AssetStatusHistory.asset_id == asset_id)
            )
            cleanup.execute(delete(Asset).where(Asset.id == asset_id))
            cleanup.execute(delete(ItemType).where(ItemType.id == item_type_id))
            cleanup.execute(delete(Category).where(Category.id == category_id))
            cleanup.execute(delete(Organization).where(Organization.id == provider_id))
            cleanup.commit()
