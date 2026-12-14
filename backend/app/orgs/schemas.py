"""Request/response shapes and shared value objects for organizations. Owner: Son."""

from datetime import date, datetime, time, timedelta
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationInfo,
    field_validator,
)
from pydantic_core import PydanticCustomError

from app.orgs.models import ApplicationStatus, OrgKind, Role


def _trimmed_text(max_length: int):
    return Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=max_length)
    ]


OrgName = _trimmed_text(50)
OrgDescription = _trimmed_text(1000)
ReviewReason = _trimmed_text(500)


class OrgOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    kind: OrgKind


class MyOrgOut(BaseModel):
    """One of the current user's memberships: the org and the user's role in it."""

    org: OrgOut
    role: Role


class ApplicationIn(BaseModel):
    kind: Literal[OrgKind.GROUP, OrgKind.PROVIDER]
    name: OrgName
    description: OrgDescription


class ApplicationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: OrgKind
    name: str
    description: str
    status: ApplicationStatus
    rejection_reason: str | None
    organization_id: int | None
    created_at: datetime
    reviewed_at: datetime | None


class ApplicantOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    email: str


class ApplicationForReviewOut(ApplicationOut):
    applicant: ApplicantOut


class RejectApplicationIn(BaseModel):
    reason: ReviewReason


# BR-RES-08 / BR-RES-01 / BR-RES-02 / BR-LOAN-02 / BR-RES-03 / BR-RES-04 defaults.
DEFAULT_MAX_PERIOD_MINUTES = 168 * 60
DEFAULT_MIN_LEAD_MINUTES = 60
DEFAULT_ADVANCE_LIMIT_MINUTES = 720 * 60
DEFAULT_MAX_QUANTITY_PER_RESERVATION = 5
DEFAULT_MAX_ACTIVE_RESERVATIONS_PER_ORG = 5
DEFAULT_EXTENSION_MINUTES = 168 * 60
DEFAULT_EXTENSION_TOTAL_MINUTES = 336 * 60
DEFAULT_OPERATING_WEEKDAYS: tuple[int, ...] = (0, 1, 2, 3, 4)  # Mon-Fri (date.weekday())
DEFAULT_OPENING_TIME = time(12, 0)  # KST
DEFAULT_CLOSING_TIME = time(18, 0)  # KST


class Counter(BaseModel):
    """The provider's single handover/collection place (BR-RES-02)."""

    model_config = ConfigDict(frozen=True)

    place_name: str  # 1-100
    location_guidance: str  # 1-200


# --- Closure days and visibility (S4: RES-POLICY-04, BR-RES-02, BR-ORG-01) ---------------------

CLOSURE_DAYS_AHEAD = 365  # how far ahead a closure day can be set


class ClosureDayIn(BaseModel):
    day: date  # a KST date

    @field_validator("day")
    @classmethod
    def _in_range(cls, day: date) -> date:
        from app.core.time import to_kst, utcnow  # local: keeps this module free of app imports

        today = to_kst(utcnow()).date()
        if day < today:
            raise PydanticCustomError("closure_day_past", "Pick today or a later day.")
        if day > today + timedelta(days=CLOSURE_DAYS_AHEAD):
            raise PydanticCustomError("closure_day_far", "Pick a day within the next year.")
        return day


class ClosureDayAdded(BaseModel):
    day: date
    # Reservations not yet picked up that start or end on this day. Their person in charge was
    # notified; they need to cancel and apply again (BR-RES-02).
    affected_reservations: list[str]


class ProviderVisibility(BaseModel):
    is_public: bool


class ProviderVisibilityOut(ProviderVisibility):
    # Why the provider can't be published right now; empty when it can (BR-ORG-01, BR-RES-02).
    publish_blockers: list[str]


class ProviderTwoFactor(BaseModel):
    require: bool


class ProviderTwoFactorOut(ProviderTwoFactor):
    # Staff without two-factor authentication: blocked while it is required, and the ones who
    # would be if the admin switched it on (S6).
    staff_without_two_factor: list[str]


# --- Provider staff (S5: ORG-ADMIN-03..05, BR-ORG-02) ---------------------------------------

ProviderRole = Literal[Role.PROVIDER_ADMIN, Role.PROVIDER_OPERATOR]


class StaffMember(BaseModel):
    user_id: int
    name: str
    email: str
    role: Role
    since: datetime


class StaffAdd(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    role: ProviderRole


class StaffRoleChange(BaseModel):
    role: ProviderRole


# --- Members and invitations (S3: ORG-MEMBER-01..04/06/09, BR-ORG-03, BR-ACCESS-01) -----------

# Owner is only gained by an ownership transfer (S7), never by invitation or role change.
MemberRole = Literal[Role.ADMIN, Role.EDITOR, Role.VIEWER]


class Member(BaseModel):
    user_id: int
    name: str
    email: str
    role: Role
    since: datetime


class MemberRoleChange(BaseModel):
    role: MemberRole


class InvitationCreate(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    role: MemberRole


class InvitationOut(BaseModel):
    """A pending invitation, as the organization's Owner and Admins see it."""

    id: int
    email: str
    role: Role
    invited_by: str | None  # None if the inviter's account was deleted
    created_at: datetime
    expires_at: datetime


class InvitationForMe(BaseModel):
    """A pending invitation for the logged-in account's email."""

    id: int
    org: OrgOut
    role: Role
    invited_by: str | None
    expires_at: datetime


# --- Ownership transfer (S7: ORG-MEMBER-05) ---------------------------------------------------


class OwnershipOffer(BaseModel):
    user_id: int


class OwnershipTransferOut(BaseModel):
    """The organization's pending offer, as its Owner and Admins see it."""

    id: int
    to_user_id: int
    to_name: str
    created_at: datetime
    expires_at: datetime


class OwnershipOfferForMe(BaseModel):
    """A pending offer to make the logged-in user the Owner."""

    id: int
    org: OrgOut
    from_name: str | None
    expires_at: datetime


# --- Bookmarks (S9: ORG-BOOKMARK-01..06, BR-BOOKMARK-01) ------------------------------------

BOOKMARK_LIMIT = 200  # per borrower organization, across all providers
BOOKMARK_PAGE_SIZE = 20  # BR-LIST-01


class BookmarkIn(BaseModel):
    item_type_id: int = Field(gt=0)


class BookmarkOut(BaseModel):
    id: int
    provider_id: int
    provider_name: str
    item_type_id: int
    item_name: str
    lending_target: str
    # False when the provider or the item is no longer public or active (BR-BOOKMARK-01):
    # shown as unavailable, without a photo or a link to the detail page.
    available: bool
    photo_url: str | None
    created_at: datetime


class BookmarkPage(BaseModel):
    items: list[BookmarkOut]
    page: int
    page_size: int
    total: int  # matching the provider filter
    count: int  # all of this organization's bookmarks, for the limit
    limit: int


# --- Termination (S8: BR-ORG-01, ORG-MANAGE-07, ORG-PROVIDER-07) -----------------------------


class TerminationCheck(BaseModel):
    # Loans unresolved after pickup: termination is refused while any is listed (BR-ORG-01).
    blocking: list[str]
    # Reservations before pickup that termination cancels, releasing their units.
    will_cancel: list[str]


class TerminationIn(BaseModel):
    reason: str = Field(min_length=1, max_length=500)
    confirm_name: str = Field(max_length=50)  # must match the organization's name

    @field_validator("reason")
    @classmethod
    def _reason(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise PydanticCustomError("reason_blank", "Give a reason (1-500 characters).")
        return v


class TerminationOut(BaseModel):
    cancelled: list[str]


class CounterUpdate(BaseModel):
    place_name: _trimmed_text(100)
    location_guidance: _trimmed_text(200)


class LendingPolicy(BaseModel):
    """A provider's lending policy at one version (BR-RES-08). Contract: Lull + Minh read it.

    Snapshot into a reservation with `policy.model_dump(mode="json")` and restore it with
    `LendingPolicy.model_validate(snapshot)`. Existing transactions keep their snapshot, EXCEPT
    `closure_dates` and `counter`, which always follow the provider's current values (BR-RES-08).

    Durations are whole minutes (30-minute units); `*_` timedelta properties are for arithmetic.
    Times of day are KST. Rules that are NOT settings and therefore not here: approval/pickup
    deadlines (BR-RES-05), the 60-min re-lending buffer (BR-RES-06), one approved extension.
    """

    model_config = ConfigDict(frozen=True)

    provider_id: int
    version: int  # 0 = built-in defaults, never saved by a Provider Admin

    max_period_minutes: int = DEFAULT_MAX_PERIOD_MINUTES  # BR-RES-01 initial period
    min_lead_minutes: int = DEFAULT_MIN_LEAD_MINUTES  # BR-RES-01 start >= now + lead
    advance_limit_minutes: int = DEFAULT_ADVANCE_LIMIT_MINUTES  # BR-RES-01 start <= now + limit
    max_quantity_per_reservation: int = DEFAULT_MAX_QUANTITY_PER_RESERVATION  # BR-RES-03
    max_active_reservations_per_org: int = DEFAULT_MAX_ACTIVE_RESERVATIONS_PER_ORG  # BR-RES-04
    extension_minutes: int = DEFAULT_EXTENSION_MINUTES  # BR-LOAN-02: new end <= old end + this
    extension_total_minutes: int = DEFAULT_EXTENSION_TOTAL_MINUTES  # BR-LOAN-02: <= start + this

    operating_weekdays: tuple[int, ...] = DEFAULT_OPERATING_WEEKDAYS  # BR-RES-02, 0 = Monday
    opening_time: time = DEFAULT_OPENING_TIME
    closing_time: time = DEFAULT_CLOSING_TIME
    closure_dates: tuple[date, ...] = ()  # KST dates; current values apply, not the snapshot
    counter: Counter | None = None  # None = not configured yet: provider can't publish/take intake

    @property
    def max_period(self) -> timedelta:
        return timedelta(minutes=self.max_period_minutes)

    @property
    def min_lead(self) -> timedelta:
        return timedelta(minutes=self.min_lead_minutes)

    @property
    def advance_limit(self) -> timedelta:
        return timedelta(minutes=self.advance_limit_minutes)

    @property
    def extension(self) -> timedelta:
        return timedelta(minutes=self.extension_minutes)

    @property
    def extension_total(self) -> timedelta:
        return timedelta(minutes=self.extension_total_minutes)


# BR-RES-08 sets no upper limit; these only keep reservation date arithmetic from overflowing.
MAX_POLICY_MINUTES = 876_000 * 60  # 100 years
MAX_POLICY_COUNT = 2_147_483_647  # the DB integer


class LendingPolicySettings(BaseModel):
    """The values a Provider Admin sets (BR-RES-08). Same names and units as LendingPolicy."""

    max_period_minutes: int
    min_lead_minutes: int
    advance_limit_minutes: int
    max_quantity_per_reservation: int
    max_active_reservations_per_org: int
    extension_minutes: int
    extension_total_minutes: int
    operating_weekdays: list[int]
    opening_time: time
    closing_time: time


def _invalid(message: str) -> PydanticCustomError:
    return PydanticCustomError("lending_policy", message)


class LendingPolicyUpdate(LendingPolicySettings):
    """A save from the settings form. Messages are in hours because the form is (BR-RES-08)."""

    base_version: int  # the version the form was loaded from (optimistic concurrency)

    @field_validator(
        "max_period_minutes",
        "min_lead_minutes",
        "advance_limit_minutes",
        "extension_minutes",
        "extension_total_minutes",
    )
    @classmethod
    def _period(cls, minutes: int) -> int:
        if minutes <= 0 or minutes % 30:
            raise _invalid("Enter a positive number of hours in 30-minute steps, e.g. 1.5.")
        if minutes > MAX_POLICY_MINUTES:
            raise _invalid(f"Enter at most {MAX_POLICY_MINUTES // 60:,} hours.")
        return minutes

    @field_validator("min_lead_minutes")
    @classmethod
    def _lead(cls, minutes: int) -> int:
        if minutes < 60:
            raise _invalid("The minimum lead time must be at least 1 hour.")
        return minutes

    @field_validator("advance_limit_minutes")
    @classmethod
    def _advance(cls, minutes: int, info: ValidationInfo) -> int:
        lead = info.data.get("min_lead_minutes")
        if lead is not None and minutes < lead:
            raise _invalid("The advance-reservation limit must be at least the minimum lead time.")
        return minutes

    @field_validator("max_quantity_per_reservation", "max_active_reservations_per_org")
    @classmethod
    def _count(cls, n: int) -> int:
        if n < 1:
            raise _invalid("Enter a whole number of at least 1.")
        if n > MAX_POLICY_COUNT:
            raise _invalid(f"Enter at most {MAX_POLICY_COUNT:,}.")
        return n

    @field_validator("extension_total_minutes")
    @classmethod
    def _extension_total(cls, minutes: int, info: ValidationInfo) -> int:
        max_period = info.data.get("max_period_minutes")
        if max_period is not None and minutes <= max_period:
            raise _invalid(
                "The total period with extension must be longer than the maximum initial period."
            )
        return minutes

    @field_validator("operating_weekdays")
    @classmethod
    def _weekdays(cls, days: list[int]) -> list[int]:
        if not days:
            raise _invalid("Pick at least one operating day.")
        if any(d not in range(7) for d in days):
            raise _invalid("Weekdays are 0 (Monday) to 6 (Sunday).")
        return sorted(set(days))

    @field_validator("opening_time", "closing_time")
    @classmethod
    def _half_hour(cls, t: time) -> time:
        if t.tzinfo is not None or t.minute not in (0, 30) or t.second or t.microsecond:
            raise _invalid("Use a KST time on the hour or half hour, e.g. 12:00 or 12:30.")
        return t

    @field_validator("closing_time")
    @classmethod
    def _closes_after_opening(cls, t: time, info: ValidationInfo) -> time:
        opening = info.data.get("opening_time")
        if opening is not None and t <= opening:
            raise _invalid("Closing must be later than opening on the same day.")
        return t


class LendingPolicyVersionOut(LendingPolicySettings):
    version: int  # 0 = built-in defaults
    saved_at: datetime | None  # None for version 0
    saved_by: str | None  # the Provider Admin's name; None for version 0 or a deleted account


class LendingPolicyConflictDetail(BaseModel):
    code: Literal["policy_version_conflict"] = "policy_version_conflict"
    message: str
    current: LendingPolicyVersionOut


class LendingPolicyConflictResponse(BaseModel):
    detail: LendingPolicyConflictDetail
