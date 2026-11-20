"""Organization logic other areas may call. Owner: Son."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.models import User
from app.orgs.models import Membership, Organization, OrgKind, OrgStatus, Role


def create_personal_org(db: Session, user: User) -> Organization:
    """Every account gets exactly one personal org at signup (AUTH-USER-09, ORG-MANAGE-01).

    Does not commit: the caller (signup) commits account + personal org together.
    """
    org = Organization(kind=OrgKind.PERSONAL, name=user.name[:50], status=OrgStatus.ACTIVE)
    db.add(org)
    db.flush()
    db.add(Membership(user_id=user.id, organization_id=org.id, role=Role.OWNER))
    return org


def get_personal_org(db: Session, user_id: int) -> Organization | None:
    return db.scalar(
        select(Organization)
        .join(Membership, Membership.organization_id == Organization.id)
        .where(Membership.user_id == user_id, Organization.kind == OrgKind.PERSONAL)
    )
