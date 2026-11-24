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

from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, str_enum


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
