"""Organization logic other areas may call. Owner: Son."""

from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, selectinload

from app.auth.models import AccountState, User, UserSession
from app.core.time import utcnow
from app.notifications.service import notify
from app.orgs.models import (
    ApplicationStatus,
    LendingPolicyVersion,
    Membership,
    Organization,
    OrgApplication,
    OrgKind,
    OrgStatus,
    Role,
)
from app.orgs.schemas import ApplicationIn, LendingPolicy

DEFAULT_POLICY_VERSION = 0
POLICY_FIELDS = (
    "max_period_minutes",
    "min_lead_minutes",
    "advance_limit_minutes",
    "max_quantity_per_reservation",
    "max_active_reservations_per_org",
    "extension_minutes",
    "extension_total_minutes",
    "operating_weekdays",
    "opening_time",
    "closing_time",
)


def _latest_policy_row(db: Session, provider_id: int) -> LendingPolicyVersion | None:
    return db.scalar(
        select(LendingPolicyVersion)
        .where(LendingPolicyVersion.provider_id == provider_id)
        .order_by(LendingPolicyVersion.version.desc())
        .options(selectinload(LendingPolicyVersion.created_by))
        .limit(1)
    )


def _policy_values(row: LendingPolicyVersion) -> dict[str, object]:
    return {f: getattr(row, f) for f in POLICY_FIELDS}


def get_lending_policy(db: Session, provider_id: int) -> LendingPolicy:
    """The provider's current lending policy (BR-RES-08). Contract: signature and return type are
    final; Lull snapshots the result into each new reservation.

    Returns the latest saved version, or the BR-RES-08 defaults as version 0 if the Provider
    Admin never saved one. `closure_dates` and `counter` are not part of the saved policy yet.

    Raises LookupError if `provider_id` is not a provider organization; callers map it to 404.
    Status (active/public) is NOT checked here: existing transactions of a non-public or
    terminated provider still need their policy (BR-ORG-01). Check status where it matters.
    """
    org = db.get(Organization, provider_id)
    if org is None or org.kind != OrgKind.PROVIDER:
        raise LookupError(f"No provider organization with id {provider_id}")
    row = _latest_policy_row(db, provider_id)
    if row is None:
        return LendingPolicy(provider_id=provider_id, version=DEFAULT_POLICY_VERSION)
    return LendingPolicy(provider_id=provider_id, version=row.version, **_policy_values(row))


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


FOUNDER_ROLE = {OrgKind.GROUP: Role.OWNER, OrgKind.PROVIDER: Role.PROVIDER_ADMIN}


def submit_application(db: Session, applicant: User, data: ApplicationIn) -> OrgApplication:
    same_pending_application = db.scalar(
        select(OrgApplication.id).where(
            OrgApplication.applicant_id == applicant.id,
            OrgApplication.status == ApplicationStatus.PENDING,
            OrgApplication.kind == data.kind,
            func.lower(OrgApplication.name) == data.name.lower(),
        )
    )
    if same_pending_application is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "You already have a pending application with this name."
        )
    application = OrgApplication(
        kind=data.kind, name=data.name, description=data.description, applicant_id=applicant.id
    )
    db.add(application)
    db.flush()
    return application


def list_my_applications(db: Session, applicant_id: int) -> list[OrgApplication]:
    return list(
        db.scalars(
            select(OrgApplication)
            .where(OrgApplication.applicant_id == applicant_id)
            .order_by(OrgApplication.created_at.desc(), OrgApplication.id.desc())
        )
    )


def list_applications_for_review(
    db: Session, status_filter: ApplicationStatus
) -> list[OrgApplication]:
    return list(
        db.scalars(
            select(OrgApplication)
            .where(OrgApplication.status == status_filter)
            .options(selectinload(OrgApplication.applicant))
            .order_by(OrgApplication.created_at, OrgApplication.id)
        )
    )


def _lock_application(db: Session, application_id: int) -> OrgApplication:
    application = db.scalar(
        select(OrgApplication)
        .where(OrgApplication.id == application_id)
        .options(selectinload(OrgApplication.applicant))
        .with_for_update(of=OrgApplication)
    )
    if application is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    return application


def _require_pending(application: OrgApplication) -> None:
    if application.status != ApplicationStatus.PENDING:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"This application is already {application.status}."
        )


def _revoke_all_sessions(db: Session, user_id: int) -> None:
    db.execute(
        update(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )


def _require_reviewable(application: OrgApplication) -> None:
    _require_pending(application)
    if application.applicant.account_state != AccountState.ACTIVE:
        raise HTTPException(status.HTTP_409_CONFLICT, "The applicant's account is not active.")


def cancel_application(db: Session, applicant_id: int, application_id: int) -> OrgApplication:
    application = _lock_application(db, application_id)
    if application.applicant_id != applicant_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    if application.status == ApplicationStatus.CANCELLED:
        return application
    _require_pending(application)
    application.status = ApplicationStatus.CANCELLED
    application.cancelled_at = utcnow()
    return application


def approve_application(db: Session, reviewer: User, application_id: int) -> OrgApplication:
    """Approving an already-approved application returns it unchanged (ORG-MANAGE-04)."""
    application = _lock_application(db, application_id)
    if application.status == ApplicationStatus.APPROVED:
        return application
    _require_reviewable(application)

    org = Organization(
        kind=application.kind,
        name=application.name,
        description=application.description,
        status=OrgStatus.ACTIVE,
        is_public=False,
    )
    db.add(org)
    db.flush()
    db.add(
        Membership(
            user_id=application.applicant_id,
            organization_id=org.id,
            role=FOUNDER_ROLE[application.kind],
        )
    )
    if application.kind == OrgKind.PROVIDER:  # new Provider role needs a fresh login
        _revoke_all_sessions(db, application.applicant_id)
    application.status = ApplicationStatus.APPROVED
    application.organization_id = org.id
    application.reviewed_by_id = reviewer.id
    application.reviewed_at = utcnow()
    notify(
        db,
        user_id=application.applicant_id,
        event_type="org_application.approved",
        event_key=f"org_application:{application.id}:approved",
        title=f"Your application for {application.name} was approved",
        link="/orgs",
    )
    return application


def reject_application(
    db: Session, reviewer: User, application_id: int, reason: str
) -> OrgApplication:
    application = _lock_application(db, application_id)
    if application.status == ApplicationStatus.REJECTED:
        return application
    _require_reviewable(application)
    application.status = ApplicationStatus.REJECTED
    application.rejection_reason = reason
    application.reviewed_by_id = reviewer.id
    application.reviewed_at = utcnow()
    notify(
        db,
        user_id=application.applicant_id,
        event_type="org_application.rejected",
        event_key=f"org_application:{application.id}:rejected",
        title=f"Your application for {application.name} was not approved",
        link="/orgs",
    )
    return application


def cancel_pending_applications(db: Session, applicant_id: int) -> None:
    """For account withdrawal (AUTH-USER-17). Does not commit."""
    db.execute(
        update(OrgApplication)
        .where(
            OrgApplication.applicant_id == applicant_id,
            OrgApplication.status == ApplicationStatus.PENDING,
        )
        .values(status=ApplicationStatus.CANCELLED, cancelled_at=utcnow())
    )
