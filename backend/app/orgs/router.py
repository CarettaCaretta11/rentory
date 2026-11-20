"""Organization endpoints. Owner: Son. See docs/tasks/son.md."""

from fastapi import APIRouter

router = APIRouter(prefix="/orgs", tags=["orgs"])
provider_router = APIRouter(prefix="/providers", tags=["providers"])
admin_router = APIRouter(prefix="/admin", tags=["platform admin"])
