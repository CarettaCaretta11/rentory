"""Catalog item types, physical assets, and asset status history. Owner: Lull."""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, str_enum


class LendingTarget(StrEnum):
    BOTH = "both"
    INDIVIDUALS_ONLY = "individuals_only"
    ORGANIZATIONS_ONLY = "organizations_only"


class AssetOperatingStatus(StrEnum):
    NORMAL = "normal"
    UNDER_REPAIR = "under_repair"
    LOST = "lost"
    RETIRED = "retired"


class Category(Base):
    """A provider-owned category. Rename/replace categories before deleting one in use."""

    __tablename__ = "categories"
    __table_args__ = (
        CheckConstraint("length(trim(name)) BETWEEN 1 AND 30", name="name_length"),
        UniqueConstraint("provider_id", "id"),
        Index(
            "uq_categories_provider_name_normalized",
            "provider_id",
            text("lower(TRIM(BOTH FROM name))"),
            unique=True,
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    provider_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )
    name: Mapped[str] = mapped_column(String(30))


class Tag(Base):
    """A provider-owned tag. Deleting a tag removes its type links, not the types."""

    __tablename__ = "tags"
    __table_args__ = (
        CheckConstraint("length(trim(name)) BETWEEN 1 AND 30", name="name_length"),
        UniqueConstraint("provider_id", "id"),
        Index(
            "uq_tags_provider_name_normalized",
            "provider_id",
            text("lower(TRIM(BOTH FROM name))"),
            unique=True,
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    provider_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )
    name: Mapped[str] = mapped_column(String(30))


class ItemType(Base):
    """A provider's public or private description of one kind of lendable item."""

    __tablename__ = "item_types"
    __table_args__ = (
        CheckConstraint("length(trim(name)) BETWEEN 1 AND 100", name="name_length"),
        CheckConstraint("length(trim(description)) BETWEEN 1 AND 5000", name="description_length"),
        CheckConstraint(
            "precautions IS NULL OR length(precautions) <= 3000", name="precautions_length"
        ),
        ForeignKeyConstraint(
            ["provider_id", "category_id"],
            ["categories.provider_id", "categories.id"],
            ondelete="RESTRICT",
        ),
        # The pair is referenced by Asset to ensure its provider matches its item type.
        UniqueConstraint("provider_id", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    provider_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )
    category_id: Mapped[int] = mapped_column(index=True)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(String(5000))
    precautions: Mapped[str | None] = mapped_column(String(3000))
    lending_target: Mapped[LendingTarget] = mapped_column(str_enum(LendingTarget))
    is_public: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ItemTypeTag(Base):
    """Link a provider's tag to one of that provider's item types."""

    __tablename__ = "item_type_tags"
    __table_args__ = (
        ForeignKeyConstraint(
            ["provider_id", "item_type_id"],
            ["item_types.provider_id", "item_types.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["provider_id", "tag_id"],
            ["tags.provider_id", "tags.id"],
            ondelete="CASCADE",
        ),
    )

    provider_id: Mapped[int] = mapped_column(primary_key=True)
    item_type_id: Mapped[int] = mapped_column(primary_key=True)
    tag_id: Mapped[int] = mapped_column(primary_key=True)


class ItemTypePhoto(Base):
    """Reference one stored photo; the file bytes live in the shared storage module."""

    __tablename__ = "item_type_photos"
    __table_args__ = (
        ForeignKeyConstraint(
            ["provider_id", "item_type_id"],
            ["item_types.provider_id", "item_types.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("sort_order BETWEEN 0 AND 4", name="sort_order_range"),
        CheckConstraint("length(trim(file_ref)) BETWEEN 1 AND 255", name="file_ref_length"),
        UniqueConstraint("item_type_id", "sort_order"),
        Index(
            "uq_item_type_photos_one_representative",
            "item_type_id",
            unique=True,
            postgresql_where=text("is_representative"),
            sqlite_where=text("is_representative"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    provider_id: Mapped[int] = mapped_column(index=True)
    item_type_id: Mapped[int] = mapped_column(index=True)
    file_ref: Mapped[str] = mapped_column(String(255), unique=True)
    sort_order: Mapped[int] = mapped_column(Integer)
    is_representative: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Asset(Base):
    """One physical unit. Retire it instead of deleting it so its number stays reserved."""

    __tablename__ = "assets"
    __table_args__ = (
        UniqueConstraint("provider_id", "asset_number"),
        ForeignKeyConstraint(
            ["provider_id", "item_type_id"],
            ["item_types.provider_id", "item_types.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("length(trim(asset_number)) BETWEEN 1 AND 50", name="asset_number_length"),
        CheckConstraint("version >= 1", name="positive_version"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    provider_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )
    item_type_id: Mapped[int] = mapped_column(index=True)
    asset_number: Mapped[str] = mapped_column(String(50))
    serial: Mapped[str | None] = mapped_column(String(100))
    remarks: Mapped[str | None] = mapped_column(String(1000))
    operating_status: Mapped[AssetOperatingStatus] = mapped_column(
        str_enum(AssetOperatingStatus), default=AssetOperatingStatus.NORMAL, index=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))

    # SQLAlchemy includes the current version in UPDATEs and raises StaleDataError on a stale write.
    __mapper_args__ = {"version_id_col": version}


class AssetStatusHistory(Base):
    """Audit record for each asset status change, including who made it and why."""

    __tablename__ = "asset_status_history"
    __table_args__ = (
        CheckConstraint("length(trim(reason)) BETWEEN 1 AND 1000", name="reason_length"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"), index=True)
    before_status: Mapped[AssetOperatingStatus | None] = mapped_column(
        str_enum(AssetOperatingStatus)
    )
    after_status: Mapped[AssetOperatingStatus] = mapped_column(str_enum(AssetOperatingStatus))
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    reason: Mapped[str] = mapped_column(String(1000))
