"""Catalog API request and response schemas. Owner: Lull."""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, StringConstraints, model_validator

from app.catalog.models import AssetOperatingStatus, LendingTarget
from app.loans.state import AssetProgress

ItemTypeName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
Description = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=5000)
]
Precautions = Annotated[str, StringConstraints(max_length=3000)]
ProviderName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)]


class ItemTypeCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: ItemTypeName
    description: Description
    precautions: Precautions | None = None
    category_id: PositiveInt
    tag_ids: list[PositiveInt] = Field(default_factory=list, max_length=10)
    lending_target: LendingTarget

    @model_validator(mode="after")
    def tag_ids_are_unique(self) -> "ItemTypeCreate":
        if len(self.tag_ids) != len(set(self.tag_ids)):
            raise ValueError("tag_ids must not contain duplicates")
        return self


class ItemTypePatch(BaseModel):
    """Partial update. Only precautions is nullable; omitted fields are unchanged."""

    model_config = ConfigDict(extra="forbid")

    name: ItemTypeName = Field(default=None)
    description: Description = Field(default=None)
    precautions: Precautions | None = None
    category_id: PositiveInt = Field(default=None)
    tag_ids: list[PositiveInt] = Field(default=None, max_length=10)
    lending_target: LendingTarget = Field(default=None)

    @model_validator(mode="after")
    def validate_patch(self) -> "ItemTypePatch":
        if not self.model_fields_set:
            raise ValueError("at least one field must be supplied")
        if "tag_ids" in self.model_fields_set and len(self.tag_ids) != len(set(self.tag_ids)):
            raise ValueError("tag_ids must not contain duplicates")
        return self


class PublicationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_public: bool


class CategoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: ProviderName


class TagCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: ProviderName


class ItemTypeOut(BaseModel):
    id: int
    name: str
    description: str
    precautions: str | None
    category_id: int
    tag_ids: list[int]
    lending_target: LendingTarget
    is_public: bool
    normal_quantity: int
    representative_thumbnail_url: str | None


class ItemTypePage(BaseModel):
    items: list[ItemTypeOut]
    page: int
    page_size: int
    total: int


class CategoryOut(BaseModel):
    id: int
    name: str


class CategoryUsageOut(CategoryOut):
    item_type_count: int


class TaxonomyConflictDetail(BaseModel):
    code: str
    message: str
    item_type_count: int | None = None


class TaxonomyConflictResponse(BaseModel):
    detail: TaxonomyConflictDetail


class TagOut(BaseModel):
    id: int
    name: str


class AssetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    serial: Annotated[str, StringConstraints(max_length=100)] | None = None
    remarks: Annotated[str, StringConstraints(max_length=1000)] | None = None


AssetBatch = Annotated[list[AssetCreate], Field(min_length=1, max_length=100)]


class AssetPatch(AssetCreate):
    version: Annotated[int, Field(strict=True, gt=0)]

    @model_validator(mode="after")
    def require_metadata(self) -> "AssetPatch":
        if not self.model_fields_set.intersection({"serial", "remarks"}):
            raise ValueError("at least one metadata field must be supplied")
        return self


class AssetStatusPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Annotated[int, Field(strict=True, gt=0)]
    status: AssetOperatingStatus
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    # M10: the operator inspected the unit (repair completion, recovery, retirement cancellation)
    inspected: Annotated[bool, Field(strict=True)] = False


class AssetOut(BaseModel):
    id: int
    item_type_id: int
    asset_number: str
    serial: str | None
    remarks: str | None
    operating_status: AssetOperatingStatus
    version: int
    loan_progress: AssetProgress | None


class AssetStatusOut(BaseModel):
    asset: AssetOut
    affected_reservations: list["AffectedReservation"]


class AffectedReservation(BaseModel):
    id: int
    number: str


class AssetConflictDetail(BaseModel):
    code: str = "asset_version_conflict"
    current: AssetOut


class AssetConflictResponse(BaseModel):
    detail: AssetConflictDetail


class AssetHistoryOut(BaseModel):
    before_status: AssetOperatingStatus | None
    after_status: AssetOperatingStatus
    actor_id: int
    actor_name: str | None
    changed_at: datetime
    reason: str


class CatalogPage[T](BaseModel):
    items: list[T]
    page: int
    page_size: int
    total: int


class InventoryCounts(BaseModel):
    normal: int = 0
    under_repair: int = 0
    lost: int = 0
    retired: int = 0
    on_loan: int = 0
    awaiting_inspection: int = 0


class InventoryItem(BaseModel):
    item_type_id: int
    name: str
    counts: InventoryCounts


class ItemTypePhotoOut(BaseModel):
    id: int
    sort_order: int
    is_representative: bool
    content_url: str
