"""Request/response shapes for loan endpoints. Owner: Minh."""

from datetime import date, datetime
from typing import Annotated

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.loans.models import CorrectionField, ExtensionStatus, ReturnOutcome
from app.loans.state import AssetProgress, TransactionStatus
from app.reservations.impact_schemas import ImpactTask
from app.reservations.models import InspectionResult

Comment = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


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
    borrower_name: str | None
    window_error: str | None  # why it can't be handed over right now; None = go ahead
    units: list[UnitOut]  # assigned units, or the handed-over ones after pickup
    swap_candidates: list[UnitOut]
    recipients: list[RecipientOut]


class PickupIn(BaseModel):
    recipient_id: int
    asset_ids: Annotated[set[int], Field(min_length=1)]  # the units actually handed over
    comment: Comment = ""


class ReturnPhotoOut(BaseModel):
    id: int
    asset_ids: list[int]  # the assets this photo shows
    url: str


class ReturnUnitOut(BaseModel):
    asset_id: int
    asset_number: str
    state: AssetProgress
    collected_at: datetime | None = None
    inspected_at: datetime | None = None
    inspection_result: InspectionResult | None = None
    inspection_reason: str | None = None  # why it was judged damaged
    inspection_photos: list[ReturnPhotoOut] = []


class ReturnRequestAssetOut(BaseModel):
    asset_id: int
    outcome: ReturnOutcome | None  # None = still open


class ReturnRequestOut(BaseModel):
    id: int
    requester_id: int | None
    description: str | None
    rejection_reason: str | None
    created_at: datetime
    assets: list[ReturnRequestAssetOut]
    photos: list[ReturnPhotoOut]


class ReturnView(BaseModel):
    """The return screen (M4 borrower, M5 operator): handed-over units and every return request
    so far."""

    reservation_id: int
    number: str
    status: TransactionStatus
    item_name: str
    return_by: datetime
    units: list[ReturnUnitOut]
    requests: list[ReturnRequestOut]  # newest first
    returners: list[RecipientOut] = []  # operator view only: who may hand items back
    corrections: list["CorrectionOut"] = []  # M11, newest first


class CancelReturnIn(BaseModel):
    asset_ids: Annotated[set[int], Field(min_length=1)]


class CollectIn(BaseModel):
    asset_ids: Annotated[set[int], Field(min_length=1)]
    collected_at: datetime | None = None  # when it actually came back; default now
    returned_by_id: int | None = None  # who brought it, if known
    comment: Comment = ""


class RejectReturnIn(BaseModel):
    reason: Reason


class TaskOut(BaseModel):
    """One row of the operator task list; links to the reservation's operator page."""

    reservation_id: int
    number: str
    borrower: str  # borrower organization name
    item_name: str
    units: int  # reserved quantity, or the units at this stage
    at: datetime  # approval deadline, start, oldest request/collection, or return deadline
    late: bool  # waiting more than 24 h (BR-MAIL-01), or overdue


class OperatorTasks(BaseModel):
    impacts: list[ImpactTask]
    reviews: list[TaskOut]  # pending approval, earliest deadline first
    pickups: list[TaskOut]  # confirmed, starting today (KST), window still open
    online_returns: list[TaskOut]  # online return requests waiting for collection
    inspections: list[TaskOut]  # collected, waiting for inspection
    overdue: list[TaskOut]  # past the return deadline with units still out
    extensions: list[TaskOut]  # pending extension requests, decide by the return deadline (M9)


# --- M8: history ---------------------------------------------------------------------------


class HistoryFilter(BaseModel):
    """Query filters (LOAN-HISTORY-02). `start`..`end` are KST days, both inclusive: a
    reservation matches when its period overlaps them."""

    status: TransactionStatus | None = None
    start: date | None = None
    end: date | None = None
    item: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = ""
    page: Annotated[int, Field(ge=1)] = 1


class HistoryRow(BaseModel):
    id: int
    number: str
    org: str  # the provider (borrower side) or the borrower organization (operator side)
    item_name: str
    quantity: int
    start_at: datetime
    end_at: datetime
    status: TransactionStatus
    # a unit was collected after end_at, or is still out past it. Awaiting inspection after an
    # on-time collection is not overdue.
    overdue: bool


class HistoryEvent(BaseModel):
    kind: str  # "requested" or a LoanEventKind
    at: datetime
    actor: str | None = None  # None for system actions (expiry) or deleted users
    comment: str | None = None  # reason, operator comment or the borrower's return note


class HistoryDetail(BaseModel):
    events: list[HistoryEvent]  # oldest first
    units: list[ReturnUnitOut]  # handed-over units with their collection and inspection


# --- M9: loan extension --------------------------------------------------------------------


class ExtensionIn(BaseModel):
    new_end_at: AwareDatetime


class ExtensionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    status: ExtensionStatus
    old_end_at: datetime
    new_end_at: datetime
    rejection_reason: str | None
    created_at: datetime


class ExtensionView(BaseModel):
    """The extension part of a loan, for the borrower and the operator."""

    end_at: datetime  # the current return deadline
    latest_end_at: datetime  # the latest deadline a request may ask for (BR-LOAN-02)
    why_not: str | None  # why a new request can't be sent now; None = it can
    requests: list[ExtensionOut]  # newest first


# --- M11: factual corrections (RETURN-INSPECT-08, BR-06) -------------------------------------


class CorrectionIn(BaseModel):
    """Correct one returned unit: either its collection time or its inspection result."""

    asset_id: int = Field(gt=0)
    collected_at: AwareDatetime | None = None
    inspection_result: InspectionResult | None = None
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]

    @model_validator(mode="after")
    def _one_change(self):
        if (self.collected_at is None) == (self.inspection_result is None):
            raise ValueError("Correct either the collection time or the inspection result")
        if self.inspection_result not in (None, InspectionResult.NORMAL, InspectionResult.DAMAGED):
            raise ValueError("The inspection result is normal or damaged")
        return self


class CorrectionOut(BaseModel):
    id: int
    asset_id: int
    asset_number: str
    field: CorrectionField
    old_value: str
    new_value: str
    reason: str
    actor_name: str | None
    created_at: datetime


ReturnView.model_rebuild()  # resolves the "CorrectionOut" forward reference
