"""Signed-in browsing endpoints for provider directory and catalog search."""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query

from app.auth.deps import CurrentUser
from app.catalog import browse_service
from app.catalog.browse_schemas import (
    BrowseItem,
    BrowseItemDetail,
    BrowseProvider,
    BrowseProviderDetail,
    ItemDetailSearch,
    ItemSearch,
    ProviderSearch,
)
from app.catalog.schemas import CatalogPage
from app.catalog.service import CatalogNotFound
from app.core.db import DbSession

router = APIRouter(tags=["catalog browsing"])
PathId = Annotated[int, Path(gt=0)]


@router.get("/providers")
def list_providers(
    _user: CurrentUser, db: DbSession, search: Annotated[ProviderSearch, Query()]
) -> CatalogPage[BrowseProvider]:
    return browse_service.list_providers(db, search)


@router.get("/providers/{provider_id}")
def get_provider(provider_id: PathId, _user: CurrentUser, db: DbSession) -> BrowseProviderDetail:
    try:
        return browse_service.get_provider(db, provider_id)
    except CatalogNotFound:
        raise HTTPException(404, "Not found") from None


@router.get("/providers/{provider_id}/items")
def list_items(
    provider_id: PathId, _user: CurrentUser, db: DbSession, search: Annotated[ItemSearch, Query()]
) -> CatalogPage[BrowseItem]:
    try:
        return browse_service.list_items(db, provider_id, search)
    except CatalogNotFound:
        raise HTTPException(404, "Not found") from None


@router.get("/items/{item_id}")
def get_item(
    item_id: PathId, _user: CurrentUser, db: DbSession, search: Annotated[ItemDetailSearch, Query()]
) -> BrowseItemDetail:
    try:
        return browse_service.get_item(db, item_id, search)
    except CatalogNotFound:
        raise HTTPException(404, "Not found") from None
