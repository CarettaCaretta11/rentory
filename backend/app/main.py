"""FastAPI entrypoint. Every area mounts its router(s) here under /api/v1."""

from fastapi import APIRouter, FastAPI

import app.models  # noqa: F401  (registers all tables)
from app.auth.router import dev_router as auth_dev_router
from app.auth.router import router as auth_router
from app.catalog.browse_router import router as browse_router
from app.catalog.router import router as catalog_router
from app.core.csrf import CSRFMiddleware
from app.loans.router import router as loans_router
from app.notifications.router import router as notifications_router
from app.orgs.router import admin_router as orgs_admin_router
from app.orgs.router import provider_router as orgs_provider_router
from app.orgs.router import router as orgs_router
from app.reservations.router import router as reservations_router

app = FastAPI(title="Rentory API", version="0.1.0")
app.add_middleware(CSRFMiddleware)

api = APIRouter(prefix="/api/v1")


@api.get("/health", tags=["meta"])
def health() -> dict[str, str]:
    return {"status": "ok"}


for r in (
    auth_router,
    auth_dev_router,
    orgs_router,
    orgs_provider_router,
    orgs_admin_router,
    catalog_router,
    browse_router,
    reservations_router,
    loans_router,
    notifications_router,
):
    api.include_router(r)

app.include_router(api)
