# Changed by client QA (Nov 20) #1: operators manage inventory without an authenticator app, so
# require_provider_role no longer plans a TOTP check (BR-ORG-02 deviation). See docs/decisions.md.
"""Role checks for routes. Owner: Son. Everyone uses these; don't hand-roll permission checks.

Borrower side - the route must have an `org_id` path parameter:

    from app.orgs.deps import require_org_role
    from app.orgs.models import CAN_BORROW, Membership

    @router.post("/orgs/{org_id}/reservations")
    def create(org_id: int, m: Annotated[Membership, Depends(require_org_role(*CAN_BORROW))]): ...

Provider side - the route must have a `provider_id` path parameter:

    @router.post("/providers/{provider_id}/items")
    def add_item(provider_id: int, m: Annotated[Membership, Depends(require_provider_role())]): ...

Not a member (or org not active)  -> 404, so the org's existence isn't revealed (AUTH-PERM-12).
Member but wrong role             -> 403.
Checks run against the DB on every request, never against client-sent roles (AUTH-PERM-09).
"""

from collections.abc import Callable

from fastapi import HTTPException, status
from sqlalchemy import select

from app.auth.deps import CurrentUser
from app.core.db import DbSession
from app.orgs.models import (
    BORROWER_ROLES,
    PROVIDER_ROLES,
    Membership,
    Organization,
    OrgKind,
    OrgStatus,
    Role,
)


def _membership(db: DbSession, user_id: int, org_id: int, kinds: set[OrgKind]) -> Membership:
    m = db.scalar(
        select(Membership)
        .join(Organization, Organization.id == Membership.organization_id)
        .where(
            Membership.user_id == user_id,
            Membership.organization_id == org_id,
            Organization.status == OrgStatus.ACTIVE,
            Organization.kind.in_(kinds),
        )
    )
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    return m


def require_org_role(*roles: Role) -> Callable[..., Membership]:
    allowed = set(roles) or set(BORROWER_ROLES)

    def dep(org_id: int, user: CurrentUser, db: DbSession) -> Membership:
        m = _membership(db, user.id, org_id, {OrgKind.PERSONAL, OrgKind.GROUP})
        if m.role not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient role")
        return m

    return dep


def require_provider_role(*roles: Role) -> Callable[..., Membership]:
    """Operator/Provider Admin check for routes with a `provider_id` path parameter.

    Client QA (Nov 20): operators manage their inventory without an authenticator app, so TOTP
    is NOT required here by default (deviation from BR-ORG-02 / SEC-POLICY-08, see
    docs/decisions.md). A Provider Admin can switch it on for the whole provider (S6): then every
    staff member without two-factor authentication gets 403 here until they set it up.
    The self-transaction rule (BR-03) is a separate, per-transaction check in loans/.
    """
    allowed = set(roles) or set(PROVIDER_ROLES)

    def dep(provider_id: int, user: CurrentUser, db: DbSession) -> Membership:
        m = _membership(db, user.id, provider_id, {OrgKind.PROVIDER})
        if m.role not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient role")
        if db.scalar(select(Organization.require_totp).where(Organization.id == provider_id)):
            from app.auth.totp import is_enabled  # here: app.auth imports this module's package

            if not is_enabled(db, user.id):
                raise HTTPException(
                    status.HTTP_403_FORBIDDEN,
                    "This provider requires two-factor authentication for its staff. "
                    "Turn it on in your profile first.",
                )
        return m

    return dep


def require_platform_admin(user: CurrentUser) -> None:
    if not user.is_platform_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Platform Admin only")
