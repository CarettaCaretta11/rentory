"""Request/response shapes for loan endpoints. Owner: Minh."""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.loans.state import TransactionStatus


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
    created_at: datetime


class RejectIn(BaseModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
