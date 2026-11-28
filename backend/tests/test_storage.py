"""Tests for the shared private image-storage contract."""

import errno
from binascii import crc32
from io import BytesIO
from pathlib import Path
from random import Random

import pytest
from PIL import Image
from starlette.datastructures import Headers, UploadFile

from app.core import storage
from app.core.config import Settings


@pytest.fixture(autouse=True)
def storage_root(tmp_path, monkeypatch):
    root = tmp_path / "private"
    monkeypatch.setattr(storage.settings, "storage_root", root)
    return root


def _image(fmt="PNG"):
    file = BytesIO()
    with Image.new("RGB", (32, 32), "blue") as image:
        image.save(file, format=fmt)
    return file.getvalue()


def _jpeg_at_size(size):
    data = _image("JPEG")
    remaining = size - len(data)
    segments = []
    while remaining:
        length = min(remaining, 65537)
        if 0 < remaining - length < 4:
            length -= 4
        segments.append(b"\xff\xef" + (length - 2).to_bytes(2, "big") + bytes(length - 4))
        remaining -= length
    return b"".join([data[:2], *segments, data[2:]])


@pytest.mark.parametrize(
    ("fmt", "extension", "mime"),
    [("JPEG", "jpg", "image/jpeg"), ("PNG", "png", "image/png"), ("WEBP", "webp", "image/webp")],
)
def test_save_and_open_detect_content(storage_root, fmt, extension, mime):
    data = _image(fmt)
    file = UploadFile(
        BytesIO(data), filename="misleading.gif", headers=Headers({"content-type": "text/plain"})
    )
    ref = storage.save_upload(file)

    assert ref.endswith(f".{extension}")
    assert len(ref) <= 255
    assert not file.file.closed
    assert list(storage_root.iterdir()) == [storage_root / ref]
    with storage.open(ref) as stored:
        assert (stored.media_type, stored.size, stored.stream.read()) == (mime, len(data), data)
    assert stored.stream.closed


@pytest.mark.parametrize(
    "data",
    [b"", b"renamed text", b"\xff\xd8\xffbroken", b"\x89PNG\r\n\x1a\n", b"RIFFabcdWEBPbad"],
)
def test_invalid_upload_leaves_no_file(storage_root, data):
    with pytest.raises(storage.InvalidUploadError):
        storage.save_upload(UploadFile(BytesIO(data), filename="photo.jpg"))
    assert not list(storage_root.iterdir())


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_truncated_images_are_rejected(storage_root, fmt):
    with pytest.raises(storage.InvalidUploadError):
        storage.save_upload(BytesIO(_image(fmt)[:-20]))
    assert not list(storage_root.iterdir())


@pytest.mark.parametrize("tail", [b"", b"\xae", b"\xaeB`"])
def test_png_requires_complete_iend_checksum(storage_root, tail):
    data = _image()[:-4] + tail
    with pytest.raises(storage.InvalidUploadError, match="corrupt or incomplete"):
        storage.save_upload(BytesIO(data))
    assert not list(storage_root.iterdir())


def test_png_full_decode_rejects_invalid_compressed_pixels(storage_root):
    data = _image()
    start = data.index(b"IDAT")
    length = int.from_bytes(data[start - 4 : start], "big")
    chunk = b"IDAT" + bytes(length)
    corrupted = data[:start] + chunk + crc32(chunk).to_bytes(4, "big") + data[start + length + 8 :]
    # Valid chunk boundaries/checksums can still contain undecodable pixel data.
    with Image.open(BytesIO(corrupted)) as image:
        image.verify()
    with pytest.raises(storage.InvalidUploadError, match="corrupt or incomplete"):
        storage.save_upload(BytesIO(corrupted))
    assert not list(storage_root.iterdir())


@pytest.mark.parametrize(
    "pixels",
    [bytes(32 * 32 * 3), Random(35).randbytes(32 * 32 * 3), bytes(range(256)) * 12],
    ids=["blank", "noise", "bands"],
)
def test_technically_valid_unusual_pixels_are_accepted(pixels):
    file = BytesIO()
    with Image.frombytes("RGB", (32, 32), pixels) as image:
        image.save(file, format="PNG")
    data = file.getvalue()
    with storage.open(storage.save_upload(BytesIO(data))) as stored:
        assert stored.stream.read() == data


def test_default_storage_root_is_independent_of_working_directory(tmp_path, monkeypatch):
    monkeypatch.delenv("STORAGE_ROOT", raising=False)
    monkeypatch.chdir(tmp_path)
    assert Settings(_env_file=None).storage_root == Path(__file__).resolve().parents[1] / "storage"


def test_decoding_pixel_limit(storage_root, monkeypatch):
    data = _image()
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 200)
    with pytest.raises(storage.InvalidUploadError, match="decode safely"):
        storage.save_upload(BytesIO(data))
    assert not list(storage_root.iterdir())


def test_exact_byte_limit_and_one_byte_over(storage_root):
    data = _jpeg_at_size(storage.MAX_UPLOAD_BYTES)
    ref = storage.save_upload(BytesIO(data))
    with storage.open(ref) as stored:
        assert stored.size == storage.MAX_UPLOAD_BYTES
    with pytest.raises(storage.InvalidUploadError, match="16 MiB"):
        storage.save_upload(BytesIO(data + b"x"))
    assert list(storage_root.iterdir()) == [storage_root / ref]


def test_identical_uploads_get_separate_refs_and_delete_is_idempotent():
    data = _image()
    first = storage.save_upload(BytesIO(data))
    second = storage.save_upload(BytesIO(data))
    assert first != second
    storage.delete(first)
    storage.delete(first)
    with pytest.raises(FileNotFoundError), storage.open(first):
        pytest.fail("Deleted file should not open")
    with storage.open(second) as stored:
        assert stored.stream.read() == data


@pytest.mark.parametrize("ref", ["../photo.jpg", "/photo.png", r"..\photo.webp", "abc.svg", ""])
def test_invalid_refs_are_rejected(ref):
    with pytest.raises(ValueError, match="Invalid stored-file reference"), storage.open(ref):
        pytest.fail("Invalid reference should not open")
    with pytest.raises(ValueError, match="Invalid stored-file reference"):
        storage.delete(ref)


def test_publish_failure_is_an_io_error_and_cleans_staging(storage_root, monkeypatch):
    def fail_link(*args):
        raise OSError(errno.ENOSPC, "No space")

    monkeypatch.setattr(storage.os, "link", fail_link)
    with pytest.raises(OSError, match="No space"):
        storage.save_upload(BytesIO(_image()))
    assert not list(storage_root.iterdir())
