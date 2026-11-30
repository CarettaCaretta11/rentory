"""Request/response shapes for loan endpoints. Owner: Minh."""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.loans.models import ReturnOutcome
from app.loans.state import AssetProgress, TransactionStatus


class ReservationForOperator(BaseModel):
    """What a provider operator sees in the review list (no emails or student IDs)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    number: str
    status: TransactionStatus
    borrower_org_id: int
    person_in_charge_id: int
    item_name_snapshot: str
    quantity: int
    start_at: datetime
    end_at: datetime
    purpose: str
    approval_deadline: datetime
    pickup_deadline: datetime
    created_at: datetime
    recipient_id: int | None
    picked_up_at: datetime | None


class RejectIn(BaseModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class UnitOut(BaseModel):
    asset_id: int
    asset_number: str
    problem: str | None = None  # a warning, never a block (client QA #4)


class RecipientOut(BaseModel):
    user_id: int
    name: str  # no student ID or phone (LOAN-PICKUP-03)


class PickupView(BaseModel):
    """What the operator sees at the counter (LOAN-PICKUP-01)."""

    reservation: ReservationForOperator
    window_error: str | None  # why it can't be handed over right now; None = go ahead
    units: list[UnitOut]  # assigned units, or the handed-over ones after pickup
    swap_candidates: list[UnitOut]
    recipients: list[RecipientOut]


class PickupIn(BaseModel):
    recipient_id: int
    asset_ids: Annotated[set[int], Field(min_length=1)]  # the units actually handed over
    comment: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ""


class ReturnUnitOut(BaseModel):
    asset_id: int
    asset_number: str
    state: AssetProgress


class ReturnPhotoOut(BaseModel):
    id: int
    asset_ids: list[int]  # the assets this photo shows
    url: str


class ReturnRequestAssetOut(BaseModel):
    asset_id: int
    outcome: ReturnOutcome | None  # None = still open


class ReturnRequestOut(BaseModel):
    id: int
    requester_id: int | None
    description: str | None
    created_at: datetime
    assets: list[ReturnRequestAssetOut]
    photos: list[ReturnPhotoOut]


class ReturnView(BaseModel):
    """The borrower's return screen (M4): handed-over units and every return request so far."""

    reservation_id: int
    number: str
    status: TransactionStatus
    item_name: str
    return_by: datetime
    units: list[ReturnUnitOut]
    requests: list[ReturnRequestOut]  # newest first


class CancelReturnIn(BaseModel):
    asset_ids: Annotated[set[int], Field(min_length=1)]
