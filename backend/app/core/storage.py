"""Private uploaded-image storage shared by catalog and loans.

save_upload(file: BinaryIO | UploadFile) -> FileRef validates and stores the
bytes from the input's current position without closing the caller's stream.
FileRef is an opaque string of at most 255 characters. Store it on the feature's
association row and never accept it as proof of permission.

open(ref: FileRef) yields a StoredFile in a context manager. Its attributes are
stream (BinaryIO), media_type (str), and size (int). The context closes the file.
delete(ref: FileRef) -> None removes a file; a missing file is already deleted.

InvalidUploadError (a ValueError) describes invalid uploads and can be mapped to
HTTP 422. Invalid references raise ValueError, missing blobs raise
FileNotFoundError on open, and I/O failures propagate as OSError. These
synchronous functions should run in a worker thread from async routes.

After checking the current caller's access to the parent record, a synchronous
FastAPI route can serve the file with StreamingResponse. Open a new context
inside the body iterator so the stream stays open through the response:

    with storage.open(ref) as stored:
        mime, size = stored.media_type, stored.size

    def chunks():
        with storage.open(ref) as stored:
            yield from iter(lambda: stored.stream.read(1024 * 1024), b"")

    return StreamingResponse(
        chunks(), media_type=mime,
        headers={"Content-Length": str(size), "Cache-Control": "private, no-store"},
    )

If concurrent deletion must be tolerated between opening and sending, transfer
the already-open context to the iterator and close it there in a finally block.
The catalog uses an already-open stream for this reason.

Callers own database associations and transactions. Delete newly saved refs if
a later upload or database write fails. Disk and database commits are separate,
so a crash can leave an orphan. Authorization and retention belong to callers.

STORAGE_ROOT defaults to backend/storage. Compose mounts the same private
volume there for backend and worker via an explicit container path.
"""

import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import BinaryIO
from uuid import uuid4

from PIL import Image, UnidentifiedImageError
from starlette.datastructures import UploadFile

from app.core.config import settings

FileRef = str
MAX_UPLOAD_BYTES = 16 * 1024 * 1024
_CHUNK_SIZE = 1024 * 1024
_REF_PATTERN = re.compile(r"[0-9a-f]{32}\.(jpg|png|webp)")
_FORMATS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}
_MIME_TYPES = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
_PNG_END = b"\x00\x00\x00\x00IEND\xaeB`\x82"


class InvalidUploadError(ValueError):
    """The uploaded body failed common image validation."""


@dataclass
class StoredFile:
    stream: BinaryIO
    media_type: str
    size: int


def _signature(header: bytes) -> str:
    if header.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "WEBP"
    raise InvalidUploadError("Upload a JPEG, PNG, or WebP image.")


def _validate(path: Path) -> str:
    with path.open("rb") as stream:
        expected = _signature(stream.read(12))
        if expected == "PNG":
            # Pillow's verify() can stop at the IEND header without reading its CRC.
            if stream.seek(0, os.SEEK_END) < len(_PNG_END):
                raise InvalidUploadError("The image is corrupt or incomplete.")
            stream.seek(-len(_PNG_END), os.SEEK_END)
            if stream.read(len(_PNG_END)) != _PNG_END:
                raise InvalidUploadError("The image is corrupt or incomplete.")
        stream.seek(0)
        try:
            with Image.open(stream, formats=[expected]) as image:
                image.verify()
            stream.seek(0)
            with Image.open(stream, formats=[expected]) as image:
                # Decode all frames to reject truncated or corrupt animated images too.
                pixels = 0
                for frame in range(getattr(image, "n_frames", 1)):
                    image.seek(frame)
                    pixels += image.width * image.height
                    if Image.MAX_IMAGE_PIXELS is not None and pixels > Image.MAX_IMAGE_PIXELS:
                        raise InvalidUploadError("The image is too large to decode safely.")
                    image.load()
        except Image.DecompressionBombError as error:
            raise InvalidUploadError("The image is too large to decode safely.") from error
        except (UnidentifiedImageError, SyntaxError, EOFError, ValueError, OSError) as error:
            if isinstance(error, InvalidUploadError):
                raise
            # Pillow uses OSError without errno for decoder failures.
            if isinstance(error, OSError) and error.errno is not None:
                raise
            raise InvalidUploadError("The image is corrupt or incomplete.") from error
    return _FORMATS[expected]


def save_upload(file: BinaryIO | UploadFile) -> FileRef:
    source = file.file if isinstance(file, UploadFile) else file
    root = settings.storage_root
    root.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=root, prefix=".upload-", delete=False) as temp:
        path = Path(temp.name)
        try:
            size = 0
            while chunk := source.read(_CHUNK_SIZE):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise InvalidUploadError("Images must be 16 MiB or smaller.")
                temp.write(chunk)
            if not size:
                raise InvalidUploadError("The uploaded file is empty.")
            temp.close()
            extension = _validate(path)
            # A hard link publishes atomically without replacing a destination.
            # The temporary name and final name are on the same filesystem.
            while True:
                ref = f"{uuid4().hex}.{extension}"
                target = root / ref
                try:
                    os.link(path, target)
                    break
                except FileExistsError:
                    continue
            try:
                path.unlink()
            except OSError:
                target.unlink()
                raise
            return ref
        finally:
            temp.close()
            path.unlink(missing_ok=True)


def _resolve(ref: FileRef) -> tuple[Path, str]:
    match = _REF_PATTERN.fullmatch(ref)
    if match is None:
        raise ValueError("Invalid stored-file reference.")
    return settings.storage_root / ref, match[1]


@contextmanager
def open(ref: FileRef) -> Iterator[StoredFile]:
    path, extension = _resolve(ref)
    expected = path.lstat()
    if not stat.S_ISREG(expected.st_mode):
        raise ValueError("Stored-file reference does not point to a regular file.")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        actual = os.fstat(stream.fileno())
        if not os.path.samestat(expected, actual):
            raise ValueError("Stored file changed while opening.")
        yield StoredFile(stream=stream, media_type=_MIME_TYPES[extension], size=actual.st_size)


def delete(ref: FileRef) -> None:
    path, _ = _resolve(ref)
    path.unlink(missing_ok=True)
