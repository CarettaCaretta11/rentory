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

from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint, func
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
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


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
