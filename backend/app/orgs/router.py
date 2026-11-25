"""Organization endpoints. Owner: Son. See docs/tasks/son.md."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.auth.deps import CurrentUser
from app.core.db import DbSession
from app.orgs.deps import require_platform_admin
from app.orgs.models import ApplicationStatus, OrgApplication
from app.orgs.schemas import (
    ApplicationForReviewOut,
    ApplicationIn,
    ApplicationOut,
    MyOrgOut,
    OrgOut,
    RejectApplicationIn,
)
from app.orgs.service import (
    approve_application,
    cancel_application,
    list_applications_for_review,
    list_my_applications,
    list_my_memberships,
    reject_application,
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


# TODO(Son): require Dat's consume_reauth() on approve/reject once it lands (ORG-PROVIDER-03).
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
