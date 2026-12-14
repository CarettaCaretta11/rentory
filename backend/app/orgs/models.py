"""Organizations and memberships. Owner: Son.

One table for all three kinds (personal / group / provider). DECIDED (Son, Nov 24): providers
stay in this table, so foreign keys to a provider point at `organizations.id`.
- Separation (ORG-PROVIDER-01, BR-01) comes from `kind`, which never changes, and from the role
  checks: require_provider_role only resolves kind=provider, require_org_role only personal/group.
  A provider id used on a borrower route is a 404 (tested), and one record can never be both
  (SRS 1.4.4).
- Provider-only data (counter, calendar, closure days, lending policy versions) goes in its own
  tables keyed by `organizations.id`, not in new nullable columns here.
"""

from datetime import date, datetime, time
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    String,
    Time,
    UniqueConstraint,
    false,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base, str_enum

if TYPE_CHECKING:
    from app.auth.models import User


class OrgKind(StrEnum):
    PERSONAL = "personal"  # created automatically at signup, owner only (BR-02)
    GROUP = "group"  # club / lab; needs Platform Admin approval
    PROVIDER = "provider"  # lending organization; needs Platform Admin approval


class OrgStatus(StrEnum):  # BR-ORG-01
    PENDING_APPROVAL = "pending_approval"
    ACTIVE = "active"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    TERMINATED = "terminated"


class Role(StrEnum):
    # Borrower-organization roles (BR-ACCESS-01)
    OWNER = "owner"
    ADMIN = "admin"
    EDITOR = "editor"
    VIEWER = "viewer"
    # Provider roles (BR-ACCESS-02)
    PROVIDER_ADMIN = "provider_admin"
    PROVIDER_OPERATOR = "provider_operator"


BORROWER_ROLES = frozenset({Role.OWNER, Role.ADMIN, Role.EDITOR, Role.VIEWER})
PROVIDER_ROLES = frozenset({Role.PROVIDER_ADMIN, Role.PROVIDER_OPERATOR})
# Who may reserve / cancel / pick up / request return for a borrower org (BR-ACCESS-01)
CAN_BORROW = frozenset({Role.OWNER, Role.ADMIN, Role.EDITOR})


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[OrgKind] = mapped_column(str_enum(OrgKind))
    name: Mapped[str] = mapped_column(String(50))
    description: Mapped[str | None] = mapped_column(String(1000))
    status: Mapped[OrgStatus] = mapped_column(str_enum(OrgStatus), default=OrgStatus.ACTIVE)
    is_public: Mapped[bool] = mapped_column(default=False)  # providers only
    # Providers only (S6, BR-ORG-02): staff need two-factor authentication on to use the provider's
    # routes. Off by default: the client asked that operators can work without an authenticator.
    require_totp: Mapped[bool] = mapped_column(default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # S8 termination (BR-ORG-01): when, by whom and why. Never restored (BR-ORG-02).
    terminated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    terminated_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    termination_reason: Mapped[str | None] = mapped_column(String(500))


class Membership(Base):
    """One user's role in one organization. Platform Admin is NOT a membership (it's on User)."""

    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("user_id", "organization_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[Role] = mapped_column(str_enum(Role))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ApplicationStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class OrgApplication(Base):
    """A request to create a group or provider org. The org itself only exists once approved."""

    __tablename__ = "org_applications"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[OrgKind] = mapped_column(str_enum(OrgKind))
    name: Mapped[str] = mapped_column(String(50))
    description: Mapped[str] = mapped_column(String(1000))
    applicant_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[ApplicationStatus] = mapped_column(
        str_enum(ApplicationStatus), default=ApplicationStatus.PENDING, index=True
    )
    rejection_reason: Mapped[str | None] = mapped_column(String(500))
    reviewed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    organization_id: Mapped[int | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL"), unique=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    applicant: Mapped["User"] = relationship(foreign_keys=[applicant_id], lazy="raise")


class LendingPolicyVersion(Base):
    """One saved version of a provider's lending policy (BR-RES-08). Append-only: a change is a
    new row, so reservations that stored an older version number can still be traced to it.
    Version 0 is the built-in defaults and is never stored.
    """

    __tablename__ = "lending_policy_versions"
    __table_args__ = (
        UniqueConstraint("provider_id", "version"),
        CheckConstraint("version > 0", name="saved_version"),
        CheckConstraint("max_period_minutes > 0", name="positive_max_period"),
        CheckConstraint("min_lead_minutes >= 60", name="min_lead_at_least_1h"),
        CheckConstraint("advance_limit_minutes >= min_lead_minutes", name="advance_after_lead"),
        CheckConstraint("max_quantity_per_reservation > 0", name="positive_quantity"),
        CheckConstraint("max_active_reservations_per_org > 0", name="positive_count"),
        CheckConstraint("extension_minutes > 0", name="positive_extension"),
        CheckConstraint(
            "extension_total_minutes > max_period_minutes", name="extension_total_after_period"
        ),
        CheckConstraint("opening_time < closing_time", name="opens_before_closing"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    provider_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    version: Mapped[int]
    max_period_minutes: Mapped[int]
    min_lead_minutes: Mapped[int]
    advance_limit_minutes: Mapped[int]
    max_quantity_per_reservation: Mapped[int]
    max_active_reservations_per_org: Mapped[int]
    extension_minutes: Mapped[int]
    extension_total_minutes: Mapped[int]
    operating_weekdays: Mapped[list[int]] = mapped_column(JSON)  # sorted, 0 = Monday
    opening_time: Mapped[time] = mapped_column(Time)  # KST
    closing_time: Mapped[time] = mapped_column(Time)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    created_by: Mapped["User | None"] = relationship(lazy="raise")


class ProviderCounter(Base):
    """The provider's single handover/collection place (BR-RES-02). Not versioned: BR-RES-08
    applies the current counter to existing reservations too; a reservation's
    `counter_snapshot` only records the counter at submission.
    """

    __tablename__ = "provider_counters"
    __table_args__ = (
        CheckConstraint("length(trim(place_name)) > 0", name="place_name_not_blank"),
        CheckConstraint("length(trim(location_guidance)) > 0", name="guidance_not_blank"),
    )

    provider_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    place_name: Mapped[str] = mapped_column(String(100))
    location_guidance: Mapped[str] = mapped_column(String(200))
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ProviderClosureDay(Base):
    """A day the provider's counter is closed (BR-RES-02, RES-POLICY-04). Not versioned: like the
    counter, current closure days apply to existing reservations too. `day` is a KST date.
    """

    __tablename__ = "provider_closure_days"

    provider_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Bookmark(Base):
    """A borrower organization's saved item (S9, BR-BOOKMARK-01). Shared by the organization's
    members; it stays when the member who added it leaves or withdraws.
    """

    __tablename__ = "bookmarks"
    __table_args__ = (UniqueConstraint("borrower_org_id", "item_type_id"),)  # ORG-BOOKMARK-02

    id: Mapped[int] = mapped_column(primary_key=True)
    borrower_org_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    # Kept next to the item for the provider filter; an item type never changes provider.
    provider_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    item_type_id: Mapped[int] = mapped_column(ForeignKey("item_types.id", ondelete="CASCADE"))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Invitation(Base):
    """An invitation to join a group organization (S3, BR-ORG-03). Tied to an email, an
    organization and a role; accepted once, within 7 days, by the account with that email.
    Reissuing to the same email revokes the previous one.
    """

    __tablename__ = "invitations"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    email: Mapped[str] = mapped_column(String(254), index=True)  # normalized
    role: Mapped[Role] = mapped_column(str_enum(Role))
    invited_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    organization: Mapped[Organization] = relationship(lazy="raise")
    invited_by: Mapped["User | None"] = relationship(foreign_keys=[invited_by_id], lazy="raise")


class OwnershipTransfer(Base):
    """An Owner's offer to make another member the Owner (S7, ORG-MEMBER-05). The member accepts
    within 7 days; the old Owner then becomes an Admin. One pending offer per organization.
    """

    __tablename__ = "ownership_transfers"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    from_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    to_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )  # cancelled/declined

    organization: Mapped[Organization] = relationship(lazy="raise")
    from_user: Mapped["User | None"] = relationship(foreign_keys=[from_user_id], lazy="raise")
    to_user: Mapped["User"] = relationship(foreign_keys=[to_user_id], lazy="raise")
