"""Borrower reservation request, response, and error shapes."""

import re
from datetime import date, time
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, StrictInt

from app.catalog.schemas import CatalogPage
from app.loans.state import TransactionStatus
from app.orgs.models import Role
from app.orgs.schemas import Counter
from app.reservations.impact_schemas import ImpactWarning

_RFC3339 = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.([0-9]+))?(?:[Zz]|[+-][0-9]{2}:[0-9]{2})"
)


def _require_rfc3339(value: object) -> object:
    match = _RFC3339.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        raise ValueError("Use an RFC 3339 timestamp with an explicit timezone")
    fraction = match.group(1)
    if fraction and fraction[6:].strip("0"):
        raise ValueError("Timestamp cannot be represented exactly at microsecond precision")
    return value


def _require_calendar_date(value: object) -> object:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Use a KST calendar date in YYYY-MM-DD format")
    return value


ReservationTimestamp = Annotated[AwareDatetime, BeforeValidator(_require_rfc3339)]
ReservationDate = Annotated[date, BeforeValidator(_require_calendar_date)]


class ReservationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_type_id: Annotated[StrictInt, Field(gt=0)]
    quantity: StrictInt
    start_at: ReservationTimestamp
    end_at: ReservationTimestamp
    purpose: str


class ReservationOptionsQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_type_id: Annotated[int, Field(gt=0)]
    start_at: ReservationTimestamp | None = None
    return_date: ReservationDate | None = None


class ReservationResource(BaseModel):
    id: int
    name: str


class ReservationPolicySummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    version: int
    max_period_minutes: int
    min_lead_minutes: int
    advance_limit_minutes: int
    max_quantity_per_reservation: int
    max_active_reservations_per_org: int
    operating_weekdays: tuple[int, ...]
    opening_time: time
    closing_time: time
    closure_dates: tuple[date, ...]


class ReservationOptions(BaseModel):
    provider: ReservationResource
    item: ReservationResource
    counter: Counter
    policy: ReservationPolicySummary
    earliest_start_at: AwareDatetime
    latest_start_at: AwareDatetime
    permissible_end_times: list[AwareDatetime]


class ViewerReservation(BaseModel):
    """BR-ACCESS-01 allowlist. The public number also serves as a detail reference."""

    model_config = ConfigDict(extra="forbid")

    number: str
    provider_name: str
    item_name: str
    start_at: AwareDatetime
    end_at: AwareDatetime
    quantity: int
    status: TransactionStatus


class BorrowerReservationSummary(ViewerReservation):
    id: int
    can_cancel: bool


class BorrowerReservationDetail(BorrowerReservationSummary):
    impact: ImpactWarning | None = None
    purpose: str
    person_in_charge_id: int | None
    person_in_charge_name: str | None
    # L10: the Owner, an Admin or the current person in charge, while the reservation is open.
    can_change_person_in_charge: bool
    approval_deadline: AwareDatetime
    pickup_deadline: AwareDatetime
    counter_at_booking: Counter | None


class ViewerReservationPage(CatalogPage[ViewerReservation]):
    pass


class BorrowerReservationPage(CatalogPage[BorrowerReservationSummary]):
    pass


class ReservationErrorDetail(BaseModel):
    code: str
    message: str
    field: str | None = None


class ReservationConflictResponse(BaseModel):
    detail: ReservationErrorDetail


class RequestValidationDetail(BaseModel):
    loc: list[str | int]
    msg: str
    type: str


class ReservationValidationResponse(BaseModel):
    detail: ReservationErrorDetail | list[RequestValidationDetail]


class ReservationAccessErrorResponse(BaseModel):
    detail: str


class ChargeCandidate(BaseModel):
    """An active editing member who can be made person in charge (BR-RES-03)."""

    user_id: int
    name: str
    role: Role
    is_current: bool


class PersonInChargeIn(BaseModel):
    user_id: int = Field(gt=0)
