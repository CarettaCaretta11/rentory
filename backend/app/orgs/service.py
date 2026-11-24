"""Organization logic other areas may call. Owner: Son."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.models import User
from app.orgs.models import Membership, Organization, OrgKind, OrgStatus, Role
from app.orgs.schemas import LendingPolicy

DEFAULT_POLICY_VERSION = 0


def get_lending_policy(db: Session, provider_id: int) -> LendingPolicy:
    """The provider's current lending policy (BR-RES-08). Contract: signature and return type are
    final; Lull snapshots the result into each new reservation.

    For now every provider gets the BR-RES-08 defaults (version 0, no counter configured). S4
    replaces the body with the latest saved version, keeping this signature.

    Raises LookupError if `provider_id` is not a provider organization; callers map it to 404.
    Status (active/public) is NOT checked here: existing transactions of a non-public or
    terminated provider still need their policy (BR-ORG-01). Check status where it matters.
    """
    org = db.get(Organization, provider_id)
    if org is None or org.kind != OrgKind.PROVIDER:
        raise LookupError(f"No provider organization with id {provider_id}")
    return LendingPolicy(provider_id=provider_id, version=DEFAULT_POLICY_VERSION)


def create_personal_org(db: Session, user: User) -> Organization:
    """Every account gets exactly one personal org at signup (AUTH-USER-09, ORG-MANAGE-01).

    Does not commit: the caller (signup) commits account + personal org together.
    """
    org = Organization(kind=OrgKind.PERSONAL, name=user.name[:50], status=OrgStatus.ACTIVE)
    db.add(org)
    db.flush()
    db.add(Membership(user_id=user.id, organization_id=org.id, role=Role.OWNER))
    return org


_KIND_ORDER = {OrgKind.PERSONAL: 0, OrgKind.GROUP: 1, OrgKind.PROVIDER: 2}


def list_my_memberships(db: Session, user_id: int) -> list[tuple[Organization, Role]]:
    """The user's active orgs with their role: personal first, then groups, then providers,
    each by name then id. Terminated/pending orgs are left out (AUTH-USER-03, UI-ORG-03).
    """
    rows = db.execute(
        select(Organization, Membership.role)
        .join(Membership, Membership.organization_id == Organization.id)
        .where(Membership.user_id == user_id, Organization.status == OrgStatus.ACTIVE)
    ).all()
    pairs = [(org, role) for org, role in rows]
    pairs.sort(key=lambda p: (_KIND_ORDER[p[0].kind], p[0].name.casefold(), p[0].id))
    return pairs


def get_personal_org(db: Session, user_id: int) -> Organization | None:
    return db.scalar(
        select(Organization)
        .join(Membership, Membership.organization_id == Organization.id)
        .where(Membership.user_id == user_id, Organization.kind == OrgKind.PERSONAL)
    )
