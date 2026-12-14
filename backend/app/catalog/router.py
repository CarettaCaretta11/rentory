"""Provider-scoped catalog endpoints. Owner: Lull."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status

from app.auth.deps import CurrentSession, CurrentUser
from app.catalog import service
from app.catalog.models import Category, Tag
from app.catalog.photo_router import router as photo_router
from app.catalog.schemas import (
    AssetBatch,
    AssetConflictDetail,
    AssetConflictResponse,
    AssetHistoryOut,
    AssetOut,
    AssetPatch,
    AssetStatusOut,
    AssetStatusPatch,
    CatalogPage,
    CategoryCreate,
    CategoryOut,
    CategoryUsageOut,
    InventoryItem,
    ItemTypeCreate,
    ItemTypeOut,
    ItemTypePage,
    ItemTypePatch,
    PublicationUpdate,
    TagCreate,
    TagOut,
    TaxonomyConflictDetail,
    TaxonomyConflictResponse,
)
from app.core.db import DbSession
from app.orgs.deps import require_provider_role
from app.orgs.models import Membership

router = APIRouter(prefix="/providers", tags=["catalog"])
router.include_router(photo_router)
ProviderAccess = Annotated[Membership, Depends(require_provider_role())]
PositivePathId = Annotated[int, Path(gt=0)]
PageNumber = Annotated[int, Query(ge=1)]
VERSION_CONFLICT = {409: {"model": AssetConflictResponse, "description": "Stale asset version"}}
TAXONOMY_CONFLICT = {
    409: {"model": TaxonomyConflictResponse, "description": "Category or tag conflict"}
}


def _raise_catalog_error(error: Exception) -> None:
    if isinstance(error, service.CatalogNotFound):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found") from None
    if isinstance(error, service.AssetVersionConflict):
        detail = AssetConflictDetail(current=error.current).model_dump(mode="json")
        raise HTTPException(status.HTTP_409_CONFLICT, detail) from None
    if isinstance(error, service.TaxonomyConflict):
        detail = TaxonomyConflictDetail(
            code=error.code, message=str(error), item_type_count=error.item_type_count
        )
        raise HTTPException(409, detail.model_dump(exclude_none=True)) from None
    if isinstance(error, service.InvalidCategoryReplacement):
        raise HTTPException(
            422,
            [
                {
                    "loc": ["query", "replacement_category_id"],
                    "msg": str(error),
                    "type": "value_error",
                }
            ],
        ) from None
    if isinstance(error, service.CatalogConflict):
        raise HTTPException(status.HTTP_409_CONFLICT, "Catalog data conflict") from None
    raise error


@router.get("/{provider_id}/item-types", response_model=ItemTypePage)
def list_item_types(
    provider_id: PositivePathId,
    _access: ProviderAccess,
    db: DbSession,
    page: Annotated[int, Query(ge=1)] = 1,
) -> ItemTypePage:
    return service.list_item_types(db, provider_id=provider_id, page=page)


@router.get("/{provider_id}/item-types/{item_type_id}", response_model=ItemTypeOut)
def get_item_type(
    provider_id: PositivePathId,
    item_type_id: PositivePathId,
    _access: ProviderAccess,
    db: DbSession,
) -> ItemTypeOut:
    try:
        return service.get_item_type(db, provider_id=provider_id, item_type_id=item_type_id)
    except (service.CatalogNotFound, service.CatalogConflict) as error:
        _raise_catalog_error(error)


@router.post(
    "/{provider_id}/item-types",
    response_model=ItemTypeOut,
    status_code=status.HTTP_201_CREATED,
)
def create_item_type(
    provider_id: PositivePathId,
    body: ItemTypeCreate,
    _access: ProviderAccess,
    db: DbSession,
) -> ItemTypeOut:
    try:
        return service.create_item_type(db, provider_id=provider_id, body=body)
    except (service.CatalogNotFound, service.CatalogConflict) as error:
        _raise_catalog_error(error)


@router.patch("/{provider_id}/item-types/{item_type_id}", response_model=ItemTypeOut)
def update_item_type(
    provider_id: PositivePathId,
    item_type_id: PositivePathId,
    body: ItemTypePatch,
    _access: ProviderAccess,
    db: DbSession,
) -> ItemTypeOut:
    try:
        return service.update_item_type(
            db,
            provider_id=provider_id,
            item_type_id=item_type_id,
            changes=body.model_dump(exclude_unset=True),
        )
    except (service.CatalogNotFound, service.CatalogConflict) as error:
        _raise_catalog_error(error)


@router.patch(
    "/{provider_id}/item-types/{item_type_id}/publication",
    response_model=ItemTypeOut,
)
def update_item_type_publication(
    provider_id: PositivePathId,
    item_type_id: PositivePathId,
    body: PublicationUpdate,
    _access: ProviderAccess,
    db: DbSession,
) -> ItemTypeOut:
    try:
        return service.set_item_type_publication(
            db,
            provider_id=provider_id,
            item_type_id=item_type_id,
            is_public=body.is_public,
        )
    except (service.CatalogNotFound, service.CatalogConflict) as error:
        _raise_catalog_error(error)


@router.get("/{provider_id}/categories", response_model=list[CategoryUsageOut])
def list_categories(
    provider_id: PositivePathId,
    _access: ProviderAccess,
    db: DbSession,
) -> list[CategoryUsageOut]:
    return service.list_categories(db, provider_id=provider_id)


@router.post(
    "/{provider_id}/categories",
    response_model=CategoryOut,
    status_code=status.HTTP_201_CREATED,
)
def create_category(
    provider_id: PositivePathId,
    body: CategoryCreate,
    _access: ProviderAccess,
    db: DbSession,
) -> CategoryOut:
    try:
        return service.create_category(db, provider_id=provider_id, name=body.name)
    except (service.CatalogNotFound, service.CatalogConflict) as error:
        _raise_catalog_error(error)


@router.patch(
    "/{provider_id}/categories/{category_id}",
    response_model=CategoryOut,
    responses=TAXONOMY_CONFLICT,
)
def rename_category(
    provider_id: PositivePathId,
    category_id: PositivePathId,
    body: CategoryCreate,
    _access: ProviderAccess,
    db: DbSession,
):
    try:
        return service.rename_label(db, Category, provider_id, category_id, body.name)
    except (service.CatalogNotFound, service.CatalogConflict) as error:
        _raise_catalog_error(error)


@router.delete(
    "/{provider_id}/categories/{category_id}", status_code=204, responses=TAXONOMY_CONFLICT
)
def delete_category(
    provider_id: PositivePathId,
    category_id: PositivePathId,
    _access: ProviderAccess,
    db: DbSession,
    replacement_category_id: Annotated[int | None, Query(gt=0)] = None,
) -> None:
    try:
        service.delete_category(
            db,
            provider_id=provider_id,
            category_id=category_id,
            replacement_category_id=replacement_category_id,
        )
    except (
        service.CatalogNotFound,
        service.CatalogConflict,
        service.InvalidCategoryReplacement,
    ) as error:
        _raise_catalog_error(error)


@router.get("/{provider_id}/tags", response_model=list[TagOut])
def list_tags(
    provider_id: PositivePathId,
    _access: ProviderAccess,
    db: DbSession,
) -> list[TagOut]:
    return service.list_tags(db, provider_id=provider_id)


@router.post(
    "/{provider_id}/tags",
    response_model=TagOut,
    status_code=status.HTTP_201_CREATED,
)
def create_tag(
    provider_id: PositivePathId,
    body: TagCreate,
    _access: ProviderAccess,
    db: DbSession,
) -> TagOut:
    try:
        return service.create_tag(db, provider_id=provider_id, name=body.name)
    except (service.CatalogNotFound, service.CatalogConflict) as error:
        _raise_catalog_error(error)


@router.patch("/{provider_id}/tags/{tag_id}", response_model=TagOut, responses=TAXONOMY_CONFLICT)
def rename_tag(
    provider_id: PositivePathId,
    tag_id: PositivePathId,
    body: TagCreate,
    _access: ProviderAccess,
    db: DbSession,
):
    try:
        return service.rename_label(db, Tag, provider_id, tag_id, body.name)
    except (service.CatalogNotFound, service.CatalogConflict) as error:
        _raise_catalog_error(error)


@router.delete("/{provider_id}/tags/{tag_id}", status_code=204, responses=TAXONOMY_CONFLICT)
def delete_tag(
    provider_id: PositivePathId,
    tag_id: PositivePathId,
    _access: ProviderAccess,
    db: DbSession,
) -> None:
    try:
        service.delete_tag(db, provider_id=provider_id, tag_id=tag_id)
    except (service.CatalogNotFound, service.CatalogConflict) as error:
        _raise_catalog_error(error)


@router.get("/{provider_id}/item-types/{item_type_id}/assets")
def list_assets(
    provider_id: PositivePathId,
    item_type_id: PositivePathId,
    _access: ProviderAccess,
    db: DbSession,
    page: PageNumber = 1,
) -> CatalogPage[AssetOut]:
    try:
        return service.list_assets(
            db, provider_id=provider_id, item_type_id=item_type_id, page=page
        )
    except service.CatalogNotFound as error:
        _raise_catalog_error(error)


@router.post(
    "/{provider_id}/item-types/{item_type_id}/assets",
    status_code=status.HTTP_201_CREATED,
)
def register_assets(
    provider_id: PositivePathId,
    item_type_id: PositivePathId,
    body: AssetBatch,
    _access: ProviderAccess,
    db: DbSession,
) -> list[AssetOut]:
    try:
        return service.register_assets(
            db, provider_id=provider_id, item_type_id=item_type_id, entries=body
        )
    except (service.CatalogNotFound, service.CatalogConflict) as error:
        _raise_catalog_error(error)


@router.patch("/{provider_id}/assets/{asset_id}", responses=VERSION_CONFLICT)
def update_asset(
    provider_id: PositivePathId,
    asset_id: PositivePathId,
    body: AssetPatch,
    _access: ProviderAccess,
    db: DbSession,
) -> AssetOut:
    try:
        return service.update_asset(db, provider_id=provider_id, asset_id=asset_id, body=body)
    except (service.CatalogNotFound, service.AssetVersionConflict) as error:
        _raise_catalog_error(error)


@router.patch("/{provider_id}/assets/{asset_id}/status", responses=VERSION_CONFLICT)
def update_asset_status(
    provider_id: PositivePathId,
    asset_id: PositivePathId,
    body: AssetStatusPatch,
    _access: ProviderAccess,
    actor: CurrentUser,
    sess: CurrentSession,
    db: DbSession,
) -> AssetStatusOut:
    """M10 (Minh): Lost needs re-auth (action `asset.lose`, target the asset id); leaving
    Under repair, Lost or Retired needs `inspected`. See app/loans/lifecycle.py."""
    try:
        return service.update_asset_status(
            db, provider_id=provider_id, asset_id=asset_id, body=body, actor=actor, sess=sess
        )
    except (service.CatalogNotFound, service.AssetVersionConflict) as error:
        _raise_catalog_error(error)


@router.get("/{provider_id}/assets/{asset_id}/history")
def list_asset_history(
    provider_id: PositivePathId,
    asset_id: PositivePathId,
    _access: ProviderAccess,
    db: DbSession,
    page: PageNumber = 1,
) -> CatalogPage[AssetHistoryOut]:
    try:
        return service.list_asset_history(db, provider_id=provider_id, asset_id=asset_id, page=page)
    except service.CatalogNotFound as error:
        _raise_catalog_error(error)


@router.get("/{provider_id}/inventory")
def list_inventory(
    provider_id: PositivePathId,
    _access: ProviderAccess,
    db: DbSession,
    page: PageNumber = 1,
) -> CatalogPage[InventoryItem]:
    return service.list_inventory(db, provider_id=provider_id, page=page)
