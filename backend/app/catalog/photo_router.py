"""Provider-scoped catalog photo management and authorized byte serving."""

from collections.abc import Iterator
from contextlib import ExitStack
from io import BytesIO
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Path,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import StreamingResponse
from PIL import Image, ImageOps
from starlette.types import Receive, Scope, Send

from app.auth.deps import CurrentUser
from app.catalog import photo_service
from app.catalog.models import ItemTypePhoto
from app.catalog.schemas import ItemTypePhotoOut
from app.catalog.service import CatalogNotFound
from app.core import storage
from app.core.db import DbSession
from app.orgs.deps import require_provider_role
from app.orgs.models import Membership

router = APIRouter(prefix="/{provider_id}/item-types/{item_type_id}/photos")
PathId = Annotated[int, Path(gt=0)]
ReservationScope = Annotated[int | None, Query(gt=0)]
ProviderAccess = Annotated[Membership, Depends(require_provider_role())]


def _photo_out(photo: ItemTypePhoto, reservation_id: int | None = None) -> ItemTypePhotoOut:
    base = f"/api/v1/providers/{photo.provider_id}/item-types/{photo.item_type_id}/photos"
    scope = f"?reservation_id={reservation_id}" if reservation_id is not None else ""
    return ItemTypePhotoOut(
        id=photo.id,
        sort_order=photo.sort_order,
        is_representative=photo.is_representative,
        content_url=f"{base}/{photo.id}{scope}",
    )


async def _single_upload(request: Request, file: Annotated[UploadFile, File()]) -> UploadFile:
    form = await request.form()
    if len(form.multi_items()) != 1:
        raise HTTPException(422, "Upload exactly one file.")
    return file


class PhotoResponse(StreamingResponse):
    """Hold the open file until sending finishes or the client disconnects."""

    def __init__(self, stored: storage.StoredFile, stack: ExitStack) -> None:
        self.stack = stack

        def chunks() -> Iterator[bytes]:
            yield from iter(lambda: stored.stream.read(1024 * 1024), b"")

        super().__init__(
            chunks(),
            media_type=stored.media_type,
            headers={
                "Content-Length": str(stored.size),
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.stack.close()


@router.get("")
def list_photos(
    provider_id: PathId,
    item_type_id: PathId,
    user: CurrentUser,
    db: DbSession,
    response: Response,
    reservation_id: ReservationScope = None,
) -> list[ItemTypePhotoOut]:
    try:
        photo_service.require_photo_view(db, provider_id, item_type_id, user.id, reservation_id)
    except CatalogNotFound:
        raise HTTPException(404, "Not found") from None
    response.headers["Cache-Control"] = "private, no-store"
    return [
        _photo_out(photo, reservation_id)
        for photo in photo_service.list_photos(db, provider_id, item_type_id)
    ]


@router.post("", status_code=201)
def upload_photo(
    provider_id: PathId,
    item_type_id: PathId,
    _access: ProviderAccess,
    db: DbSession,
    file: Annotated[UploadFile, Depends(_single_upload)],
) -> ItemTypePhotoOut:
    try:
        return _photo_out(photo_service.upload_photo(db, provider_id, item_type_id, file.file))
    except CatalogNotFound:
        raise HTTPException(404, "Not found") from None
    except photo_service.PhotoLimitReached:
        raise HTTPException(409, "An item can have at most five photos.") from None
    except storage.InvalidUploadError as error:
        raise HTTPException(422, str(error)) from None


@router.get(
    "/{photo_id}",
    response_class=StreamingResponse,
    responses={
        200: {
            "content": dict.fromkeys(
                ("image/jpeg", "image/png", "image/webp"),
                {
                    "schema": {"type": "string", "format": "binary"},
                },
            )
        }
    },
)
def serve_photo(
    provider_id: PathId,
    item_type_id: PathId,
    photo_id: PathId,
    user: CurrentUser,
    db: DbSession,
    reservation_id: ReservationScope = None,
) -> StreamingResponse:
    try:
        photo_service.require_photo_view(db, provider_id, item_type_id, user.id, reservation_id)
        photo = photo_service.get_photo(db, provider_id, item_type_id, photo_id)
        with ExitStack() as stack:
            stored = stack.enter_context(storage.open(photo.file_ref))
            response = PhotoResponse(stored, stack)
            response.stack = stack.pop_all()
            return response
    except (CatalogNotFound, FileNotFoundError):
        raise HTTPException(404, "Not found") from None


@router.get(
    "/{photo_id}/thumbnail",
    response_class=Response,
    responses={
        200: {"content": {"image/jpeg": {"schema": {"type": "string", "format": "binary"}}}}
    },
)
def serve_thumbnail(
    provider_id: PathId,
    item_type_id: PathId,
    photo_id: PathId,
    user: CurrentUser,
    db: DbSession,
    reservation_id: ReservationScope = None,
) -> Response:
    try:
        photo_service.require_photo_view(db, provider_id, item_type_id, user.id, reservation_id)
        photo = photo_service.get_photo(db, provider_id, item_type_id, photo_id)
        with storage.open(photo.file_ref) as stored, storage.open_image(stored.stream) as image:
            # JPEG can decode at a reduced scale. EXIF may swap width and height.
            image.draft("RGB", (256, 256))
            ImageOps.exif_transpose(image, in_place=True)
            image.thumbnail((256, 192), Image.Resampling.LANCZOS)
            with image.convert("RGBA") as pixels, Image.new("RGB", pixels.size, "white") as rgb:
                rgb.paste(pixels, mask=pixels.getchannel("A"))
                with BytesIO() as output:
                    rgb.save(output, format="JPEG", quality=82)
                    data = output.getvalue()
    except (CatalogNotFound, ValueError, Image.DecompressionBombError):
        raise HTTPException(404, "Not found") from None
    except OSError as error:
        if isinstance(error, FileNotFoundError) or error.errno is None:
            raise HTTPException(404, "Not found") from None
        raise
    return Response(
        data,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.patch("/{photo_id}/representative")
def set_representative(
    provider_id: PathId,
    item_type_id: PathId,
    photo_id: PathId,
    _access: ProviderAccess,
    db: DbSession,
) -> ItemTypePhotoOut:
    try:
        return _photo_out(
            photo_service.select_representative(db, provider_id, item_type_id, photo_id)
        )
    except CatalogNotFound:
        raise HTTPException(404, "Not found") from None


@router.delete("/{photo_id}", status_code=204)
def delete_photo(
    provider_id: PathId,
    item_type_id: PathId,
    photo_id: PathId,
    _access: ProviderAccess,
    db: DbSession,
) -> None:
    try:
        photo_service.delete_photo(db, provider_id, item_type_id, photo_id)
    except CatalogNotFound:
        raise HTTPException(404, "Not found") from None
