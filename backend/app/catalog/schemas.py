"""Catalog API request and response schemas. Owner: Lull."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, StringConstraints, model_validator

from app.catalog.models import LendingTarget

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


class ItemTypePage(BaseModel):
    items: list[ItemTypeOut]
    page: int
    page_size: int
    total: int


class CategoryOut(BaseModel):
    id: int
    name: str


class TagOut(BaseModel):
    id: int
    name: str
