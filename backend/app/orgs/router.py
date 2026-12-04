"""Organization endpoints. Owner: Son. See docs/tasks/son.md."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.auth.deps import CurrentUser
from app.core.db import DbSession
from app.orgs.deps import require_platform_admin, require_provider_role
from app.orgs.models import ApplicationStatus, OrgApplication, Role
from app.orgs.schemas import (
    ApplicationForReviewOut,
    ApplicationIn,
    ApplicationOut,
    Counter,
    CounterUpdate,
    LendingPolicyConflictResponse,
    LendingPolicyUpdate,
    LendingPolicyVersionOut,
    MyOrgOut,
    OrgOut,
    RejectApplicationIn,
)
from app.orgs.service import (
    approve_application,
    cancel_application,
    current_lending_policy,
    get_counter,
    lending_policy_history,
    list_applications_for_review,
    list_my_applications,
    list_my_memberships,
    reject_application,
    save_counter,
    save_lending_policy,
    submit_application,
)

router = APIRouter(prefix="/orgs", tags=["orgs"])
provider_router = APIRouter(prefix="/providers", tags=["providers"])
admin_router = APIRouter(
    prefix="/admin", tags=["platform admin"], dependencies=[Depends(require_platform_admin)]
)


@router.get("/mine", response_model=list[MyOrgOut])
def my_orgs(user: CurrentUser, db: DbSession) -> list[MyOrgOut]:
    return [
        MyOrgOut(org=OrgOut.model_validate(org), role=role)
        for org, role in list_my_memberships(db, user.id)
    ]


@router.post("/applications", response_model=ApplicationOut, status_code=status.HTTP_201_CREATED)
def apply_for_org(data: ApplicationIn, user: CurrentUser, db: DbSession) -> OrgApplication:
    application = submit_application(db, user, data)
    db.commit()
    return application


@router.get("/applications/mine", response_model=list[ApplicationOut])
def my_applications(user: CurrentUser, db: DbSession) -> list[OrgApplication]:
    return list_my_applications(db, user.id)


@router.post("/applications/{application_id}/cancel", response_model=ApplicationOut)
def cancel_my_application(application_id: int, user: CurrentUser, db: DbSession) -> OrgApplication:
    application = cancel_application(db, user.id, application_id)
    db.commit()
    return application


@admin_router.get("/applications", response_model=list[ApplicationForReviewOut])
def applications_for_review(
    db: DbSession,
    status_filter: Annotated[ApplicationStatus, Query(alias="status")] = ApplicationStatus.PENDING,
) -> list[OrgApplication]:
    return list_applications_for_review(db, status_filter)


# TODO(Son): require D4
@admin_router.post("/applications/{application_id}/approve", response_model=ApplicationForReviewOut)
def approve(application_id: int, user: CurrentUser, db: DbSession) -> OrgApplication:
    application = approve_application(db, user, application_id)
    db.commit()
    return application


@admin_router.post("/applications/{application_id}/reject", response_model=ApplicationForReviewOut)
def reject(
    application_id: int, data: RejectApplicationIn, user: CurrentUser, db: DbSession
) -> OrgApplication:
    application = reject_application(db, user, application_id, data.reason)
    db.commit()
    return application


# Operators read the policy they enforce; only the Provider Admin changes it (BR-ACCESS-02).
@provider_router.get(
    "/{provider_id}/lending-policy",
    response_model=LendingPolicyVersionOut,
    dependencies=[Depends(require_provider_role())],
)
def lending_policy(provider_id: int, db: DbSession) -> LendingPolicyVersionOut:
    return current_lending_policy(db, provider_id)


@provider_router.get(
    "/{provider_id}/lending-policy/history",
    response_model=list[LendingPolicyVersionOut],
    dependencies=[Depends(require_provider_role())],
)
def lending_policy_versions(provider_id: int, db: DbSession) -> list[LendingPolicyVersionOut]:
    return lending_policy_history(db, provider_id)


@provider_router.put(
    "/{provider_id}/lending-policy",
    response_model=LendingPolicyVersionOut,
    dependencies=[Depends(require_provider_role(Role.PROVIDER_ADMIN))],
    responses={409: {"model": LendingPolicyConflictResponse, "description": "Stale version"}},
)
def update_lending_policy(
    provider_id: int, data: LendingPolicyUpdate, user: CurrentUser, db: DbSession
) -> LendingPolicyVersionOut:
    saved = save_lending_policy(db, provider_id, user, data)
    db.commit()
    return saved


@provider_router.get(
    "/{provider_id}/counter",
    response_model=Counter | None,
    dependencies=[Depends(require_provider_role())],
)
def counter(provider_id: int, db: DbSession) -> Counter | None:
    """None until a Provider Admin sets one; until then the provider can't take reservations."""
    return get_counter(db, provider_id)


@provider_router.put(
    "/{provider_id}/counter",
    response_model=Counter,
    dependencies=[Depends(require_provider_role(Role.PROVIDER_ADMIN))],
)
def update_counter(
    provider_id: int, data: CounterUpdate, user: CurrentUser, db: DbSession
) -> Counter:
    saved = save_counter(db, provider_id, user, data)
    db.commit()
    return saved
