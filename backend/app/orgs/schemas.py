"""Request/response shapes and shared value objects for organizations. Owner: Son."""

from datetime import date, time, timedelta

from pydantic import BaseModel, ConfigDict

from app.orgs.models import OrgKind, Role


class OrgOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    kind: OrgKind


class MyOrgOut(BaseModel):
    """One of the current user's memberships: the org and the user's role in it."""

    org: OrgOut
    role: Role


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
