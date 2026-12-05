"""Provider impact actions and privacy-safe borrower warnings."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.loans.state import TransactionStatus

ImpactKind = Literal["delayed", "non_fulfillment", "readiness_unconfirmed"]
ImpactReason = Literal[
    "pickup_closure",
    "return_closure",
    "asset_unavailable",
    "overdue",
    "awaiting_inspection",
    "relending_buffer",
    "assignment_conflict",
]


class ImpactWarning(BaseModel):
    kind: ImpactKind
    earliest_handover_at: datetime | None
    reasons: list[ImpactReason]


class ImpactTask(BaseModel):
    reservation_id: int
    reservation_number: str
    item_name: str
    quantity: int
    status: TransactionStatus
    start_at: datetime
    end_at: datetime
    pickup_deadline: datetime
    warning: ImpactWarning


class ReplacementOption(BaseModel):
    asset_id: int
    asset_number: str


class ReservationImpactView(BaseModel):
    reservation_id: int
    reservation_number: str
    status: TransactionStatus
    quantity: int
    start_at: datetime
    end_at: datetime
    pickup_deadline: datetime
    warning: ImpactWarning | None
    affected_units: list[ReplacementOption]
    replacement_count: int
    replacement_options: list[ReplacementOption]
    can_reassign: bool
    can_cancel: bool
    can_cancel_impact: bool


class OperatorCancellationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    intent: Literal["general", "impact_resolution"] = "general"


class ReassignIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    replacement_asset_ids: Annotated[
        list[Annotated[int, Field(strict=True, gt=0, le=2147483647)]], Field(min_length=1)
    ]

    @field_validator("replacement_asset_ids")
    @classmethod
    def distinct_assets(cls, asset_ids: list[int]) -> list[int]:
        if len(set(asset_ids)) != len(asset_ids):
            raise ValueError("Select distinct replacement units.")
        return asset_ids
