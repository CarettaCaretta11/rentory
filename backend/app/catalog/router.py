"""Provider-scoped catalog item type endpoints. Owner: Lull."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status

from app.catalog import service
from app.catalog.schemas import (
    CategoryCreate,
    CategoryOut,
    ItemTypeCreate,
    ItemTypeOut,
    ItemTypePage,
    ItemTypePatch,
    PublicationUpdate,
    TagCreate,
    TagOut,
)
from app.core.db import DbSession
from app.orgs.deps import require_provider_role
from app.orgs.models import Membership

router = APIRouter(prefix="/providers", tags=["catalog"])
ProviderAccess = Annotated[Membership, Depends(require_provider_role())]
PositivePathId = Annotated[int, Path(gt=0)]


def _raise_catalog_error(error: Exception) -> None:
    if isinstance(error, service.CatalogNotFound):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found") from None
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


@router.get("/{provider_id}/categories", response_model=list[CategoryOut])
def list_categories(
    provider_id: PositivePathId,
    _access: ProviderAccess,
    db: DbSession,
) -> list[CategoryOut]:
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
