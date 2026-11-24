"""Organization endpoints. Owner: Son. See docs/tasks/son.md."""

from fastapi import APIRouter

from app.auth.deps import CurrentUser
from app.core.db import DbSession
from app.orgs.schemas import MyOrgOut, OrgOut
from app.orgs.service import list_my_memberships

router = APIRouter(prefix="/orgs", tags=["orgs"])
provider_router = APIRouter(prefix="/providers", tags=["providers"])
admin_router = APIRouter(prefix="/admin", tags=["platform admin"])


@router.get("/mine", response_model=list[MyOrgOut])
def my_orgs(user: CurrentUser, db: DbSession) -> list[MyOrgOut]:
    """Every active org the current user belongs to, with their role (S1, AUTH-USER-03).

    Personal org first, then groups, then providers. The client picks the active borrower org
    from the personal/group entries; terminated orgs never appear here.
    """
    return [
        MyOrgOut(org=OrgOut.model_validate(org), role=role)
        for org, role in list_my_memberships(db, user.id)
    ]
