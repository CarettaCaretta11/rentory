"""Request and response contracts for signed-in public catalog browsing."""

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    Field,
    PositiveInt,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.catalog.models import LendingTarget
from app.core.time import is_half_hour_step
from app.orgs.schemas import Counter

SearchTerm = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]


class BrowseTarget(StrEnum):
    INDIVIDUAL = "individual"
    ORGANIZATION = "organization"


class ProviderSearch(BaseModel):
    q: SearchTerm = ""
    page: PositiveInt = 1


class BrowsePeriod(BaseModel):
    start: AwareDatetime | None = None
    end: AwareDatetime | None = None

    @field_validator("start", "end", mode="before")
    @classmethod
    def require_iso_timestamp(cls, value: object) -> object:
        if isinstance(value, str) and "T" not in value:
            raise ValueError("Use an ISO 8601 timestamp with a time zone offset")
        return value

    @model_validator(mode="after")
    def validate_period(self) -> Self:
        if (self.start is None) != (self.end is None):
            raise ValueError("Provide both start and end")
        if self.start is not None and self.end is not None:
            if self.start >= self.end:
                raise ValueError("Start must be before end")
            if not all(map(is_half_hour_step, (self.start, self.end))):
                raise ValueError("Use 30-minute boundaries in KST")
        return self


class ItemSearch(BrowsePeriod):
    q: SearchTerm = ""
    category: PositiveInt | None = None
    tag: list[PositiveInt] = Field(default_factory=list, max_length=10)
    target: BrowseTarget | None = None
    sort: Literal["name", "newest"] = "name"
    page: PositiveInt = 1


class ItemDetailSearch(BrowsePeriod):
    provider_id: PositiveInt | None = None


class BrowseLabel(BaseModel):
    id: int
    name: str


class BrowseProvider(BrowseLabel):
    description: str | None
    counter: Counter | None


class BrowseProviderDetail(BrowseProvider):
    categories: list[BrowseLabel]
    tags: list[BrowseLabel]


class BrowseItem(BrowseLabel):
    provider_id: int
    provider_name: str
    category: BrowseLabel
    tags: list[BrowseLabel]
    lending_target: LendingTarget
    representative_thumbnail_url: str | None
    quantity: int
    quantity_basis: Literal["normal", "period_available"]


class BrowseItemDetail(BrowseItem):
    description: str
    precautions: str | None
    counter: Counter | None
