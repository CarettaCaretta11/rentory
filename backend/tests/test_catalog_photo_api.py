"""Catalog photo API, access, and transactional consistency tests."""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Barrier

import pytest
from PIL import Image
from sqlalchemy import delete, event, select
from sqlalchemy.orm import Session

from app.auth.models import AccountState
from app.catalog import photo_service
from app.catalog.models import Asset, Category, ItemType, ItemTypePhoto
from app.core import storage
from app.orgs.models import Membership, Organization, OrgStatus, Role
from app.reservations.models import Reservation
from tests.conftest import login
from tests.test_catalog_api import _asset, _item_type, _reservation
from tests.test_catalog_api import catalog_api_data as catalog_api_data
from tests.test_catalog_models import _category, _provider
from tests.test_storage import _image, _jpeg_at_size, _png_at_resolution


@pytest.fixture(autouse=True)
def private_storage(tmp_path, monkeypatch):
    monkeypatch.setattr(storage.settings, "storage_root", tmp_path)
    return tmp_path


@pytest.fixture
def catalog_photos(db, catalog_api_data):
    data = catalog_api_data
    item = _item_type(data)
    other = _item_type(
        data, provider_id=data["other_provider"].id, category_id=data["other_category"].id
    )
    db.add_all([item, other])
    db.flush()
    return data, item, other


def _path(item):
    return f"/api/v1/providers/{item.provider_id}/item-types/{item.id}/photos"


def _upload(client, item, data=None):
    return client.post(_path(item), files={"file": ("upload.gif", data or _image(), "text/plain")})


def test_photo_lifecycle_preserves_catalog_assets_and_reservations(
    client, db, catalog_photos, private_storage
):
    data, item, _ = catalog_photos
    operator = data["users"]["operator"]
    login(client, operator)
    asset = _asset(item, "TENT-01")
    db.add(asset)
    reservation = _reservation(db, data, item, operator)
    db.flush()
    assert client.get(_path(item)).json() == []

    image = _image("WEBP")
    first = _upload(client, item, image)
    second = _upload(client, item)
    third = _upload(client, item)
    assert [first.status_code, second.status_code, third.status_code] == [201, 201, 201]
    first, second, third = (response.json() for response in (first, second, third))
    assert first["is_representative"] and not second["is_representative"]
    assert set(first) == {"id", "sort_order", "is_representative", "content_url"}
    content = client.get(first["content_url"])
    assert content.status_code == 200
    assert content.headers["content-type"] == "image/webp"
    assert content.headers["cache-control"] == "private, no-store"
    assert content.content == image

    assert client.patch(third["content_url"] + "/representative").json()["is_representative"]
    assert client.delete(first["content_url"]).status_code == 204
    fourth = _upload(client, item).json()  # Reuses a position, but is newest by ID.
    assert fourth["sort_order"] == first["sort_order"]
    assert client.delete(third["content_url"]).status_code == 204
    rows = client.get(_path(item)).json()
    assert [r["id"] for r in rows if r["is_representative"]] == [second["id"]]
    assert client.delete(second["content_url"]).status_code == 204
    assert client.delete(fourth["content_url"]).status_code == 204
    assert client.get(_path(item)).json() == []
    assert client.get(first["content_url"]).status_code == 404
    assert list(private_storage.iterdir()) == []
    assert db.get(Asset, asset.id).asset_number == "TENT-01"
    assert db.get(Reservation, reservation.id).item_type_id == item.id


def test_five_photo_limit_and_invalid_upload(client, catalog_photos, private_storage):
    data, item, _ = catalog_photos
    login(client, data["users"]["admin"])
    invalid = _upload(client, item, b"not an image")
    assert invalid.status_code == 422
    assert isinstance(invalid.json()["detail"], str)
    multiple = client.post(
        _path(item), files=[("file", ("one.png", _image())), ("file", ("two.png", _image()))]
    )
    assert multiple.status_code == 422
    assert not list(private_storage.iterdir())
    for _ in range(5):
        assert _upload(client, item).status_code == 201
    assert _upload(client, item).status_code == 409
    assert len(list(private_storage.iterdir())) == 5


def test_public_visibility_and_transaction_access_are_rechecked(client, db, catalog_photos):
    data, item, other = catalog_photos
    borrower = data["users"]["outsider"]
    operator = data["users"]["operator"]
    assert client.get(_path(item)).status_code == 401
    login(client, operator)
    photo = _upload(client, item).json()
    assert client.get(f"{_path(other)}/{photo['id']}").status_code == 404
    assert _upload(client, other).status_code == 404

    login(client, data["users"]["wrong_role"])
    assert _upload(client, item).status_code == 403
    login(client, borrower)
    assert client.get(photo["content_url"]).status_code == 404
    assert _upload(client, item).status_code == 404
    assert client.delete(photo["content_url"]).status_code == 404

    item.is_public = True
    db.flush()
    assert client.get(photo["content_url"]).status_code == 404
    data["provider"].is_public = True
    db.flush()
    assert client.get(photo["content_url"]).status_code == 200
    item.is_public = False
    db.flush()
    assert client.get(photo["content_url"]).status_code == 404

    reservation = _reservation(db, data, item, borrower)
    membership = Membership(
        user_id=borrower.id, organization_id=data["borrower"].id, role=Role.EDITOR
    )
    db.add(membership)
    db.flush()
    scoped = f"?reservation_id={reservation.id}"
    assert client.get(photo["content_url"] + scoped).status_code == 200
    assert client.get(_path(item) + scoped).json()[0]["content_url"].endswith(scoped)
    assert client.get(photo["content_url"]).status_code == 404
    db.delete(membership)
    db.flush()
    assert client.get(photo["content_url"] + scoped).status_code == 404


@pytest.mark.parametrize("status", [OrgStatus.PENDING_APPROVAL, OrgStatus.TERMINATED])
def test_retained_photo_reads_require_current_provider_staff_or_transaction(
    client, db, catalog_photos, status
):
    data, item, other = catalog_photos
    provider = data["provider"]
    admin = data["users"]["admin"]
    operator = data["users"]["operator"]
    unrelated = data["users"]["wrong_role"]
    borrower = data["users"]["outsider"]
    db.add_all(
        [
            Membership(
                user_id=unrelated.id, organization_id=other.provider_id, role=Role.PROVIDER_ADMIN
            ),
            Membership(user_id=borrower.id, organization_id=data["borrower"].id, role=Role.EDITOR),
        ]
    )
    reservation = _reservation(db, data, item, borrower)
    login(client, admin)
    response = _upload(client, item)
    assert response.status_code == 201
    original = response.json()["content_url"]
    reads = (_path(item), original, original + "/thumbnail")

    for user in (admin, operator):
        login(client, user)
        assert [client.get(url).status_code for url in reads] == [200, 200, 200]
    for user in (unrelated, borrower):
        login(client, user)
        assert [client.get(url).status_code for url in reads] == [404, 404, 404]

    # Stale publication flags cannot make an inactive provider's photos public.
    provider.status = status
    provider.is_public = item.is_public = True
    db.flush()
    for user in (admin, operator):
        login(client, user)
        assert [client.get(url).status_code for url in reads] == [200, 200, 200]
        assert _upload(client, item).status_code == 404
        assert client.patch(original + "/representative").status_code == 404
        assert client.delete(original).status_code == 404
    for user in (unrelated, borrower):
        login(client, user)
        assert [client.get(url).status_code for url in reads] == [404, 404, 404]
    assert [
        client.get(url, params={"reservation_id": reservation.id}).status_code for url in reads
    ] == [200, 200, 200]

    login(client, operator)
    operator.account_state = AccountState.WITHDRAWAL_PENDING
    db.flush()
    assert [client.get(url).status_code for url in reads] == [401, 401, 401]


def test_oversized_photo_upload_and_legacy_thumbnail_are_rejected(
    client, db, catalog_photos, private_storage, monkeypatch
):
    data, item, _ = catalog_photos
    login(client, data["users"]["operator"])
    oversized = _png_at_resolution((9400, 9400))
    assert len(oversized) < storage.MAX_UPLOAD_BYTES
    rejected = _upload(client, item, oversized)
    assert rejected.status_code == 422
    assert "40,000,000 pixels" in rejected.json()["detail"]
    assert client.get(_path(item)).json() == []
    assert not list(private_storage.iterdir())

    saved = _upload(client, item).json()
    photo = db.get(ItemTypePhoto, saved["id"])
    (private_storage / photo.file_ref).write_bytes(oversized)

    def fail_decode(*_args, **_kwargs):
        pytest.fail("An oversized legacy thumbnail must be rejected before decoding")

    monkeypatch.setattr("app.catalog.photo_router.ImageOps.exif_transpose", fail_decode)
    assert client.get(saved["content_url"] + "/thumbnail").status_code == 404
    assert client.get(saved["content_url"]).content == oversized


def test_thumbnail_tracks_representative_and_handles_missing_file(
    client, db, catalog_photos, private_storage
):
    data, item, other = catalog_photos
    list_path = _path(item).split(f"/{item.id}/photos")[0]

    def thumbnail_url():
        return client.get(list_path).json()["items"][0]["representative_thumbnail_url"]

    login(client, data["users"]["operator"])
    assert thumbnail_url() is None
    with BytesIO() as image_bytes, Image.new("RGBA", (1024, 768), "#367fc080") as image:
        image.save(image_bytes, format="PNG")
        original = image_bytes.getvalue()
    first = _upload(client, item, original).json()
    second = _upload(client, item).json()
    url = first["content_url"] + "/thumbnail"
    assert thumbnail_url() == url
    assert client.get(f"{_path(other)}/{first['id']}/thumbnail").status_code == 404
    response = client.get(url)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    with Image.open(BytesIO(response.content)) as thumbnail:
        assert thumbnail.size == (256, 192)
        thumbnail.load()
    assert client.get(first["content_url"]).content == original

    login(client, data["users"]["outsider"])
    assert client.get(url).status_code == 404
    borrower = data["users"]["outsider"]
    reservation = _reservation(db, data, item, borrower)
    db.add(Membership(user_id=borrower.id, organization_id=data["borrower"].id, role=Role.EDITOR))
    db.flush()
    assert client.get(url, params={"reservation_id": reservation.id}).status_code == 200

    login(client, data["users"]["operator"])
    assert client.patch(second["content_url"] + "/representative").status_code == 200
    assert thumbnail_url() == second["content_url"] + "/thumbnail"
    assert client.delete(second["content_url"]).status_code == 204
    assert thumbnail_url() == url
    photo = db.get(ItemTypePhoto, first["id"])
    (private_storage / photo.file_ref).unlink()
    assert client.get(url).status_code == 404
    assert client.delete(first["content_url"]).status_code == 204
    assert thumbnail_url() is None


def test_representative_lookup_is_batched_and_limited_to_the_item_page(client, db, catalog_photos):
    data, item, _ = catalog_photos
    item.name = "Z – second page"
    db.add_all([_item_type(data, name=f"Item {i:02d}") for i in range(20)])
    db.flush()
    login(client, data["users"]["operator"])
    photo = _upload(client, item).json()
    list_path = f"/api/v1/providers/{item.provider_id}/item-types"
    connection = db.connection()
    queries = []

    def count_representative_queries(_conn, _cursor, statement, _params, _ctx, _many):
        if statement.lstrip().upper().startswith("SELECT") and "item_type_photos" in statement:
            queries.append(statement)

    event.listen(connection, "before_cursor_execute", count_representative_queries)
    try:
        page = client.get(list_path, params={"page": 1}).json()
        assert len(page["items"]) == 20
        assert all(row["representative_thumbnail_url"] is None for row in page["items"])
        assert len(queries) == 1
        page = client.get(list_path, params={"page": 2}).json()
        assert (
            page["items"][0]["representative_thumbnail_url"] == photo["content_url"] + "/thumbnail"
        )
        assert len(queries) == 2
    finally:
        event.remove(connection, "before_cursor_execute", count_representative_queries)


def test_upload_accepts_exact_limit_and_rejects_oversize(client, catalog_photos):
    data, item, _ = catalog_photos
    login(client, data["users"]["operator"])
    image = _jpeg_at_size(storage.MAX_UPLOAD_BYTES)
    assert _upload(client, item, image).status_code == 201
    assert _upload(client, item, image + b"x").status_code == 422


def test_failed_commit_removes_unlinked_bytes(db, catalog_photos, private_storage, monkeypatch):
    _, item, _ = catalog_photos
    provider_id, item_id = item.provider_id, item.id
    db.commit()

    def fail_commit():
        raise RuntimeError("Commit failed")

    monkeypatch.setattr(db, "commit", fail_commit)
    with pytest.raises(RuntimeError, match="Commit failed"):
        photo_service.upload_photo(db, provider_id, item_id, BytesIO(_image()))
    assert not list(private_storage.iterdir())
    assert db.scalar(select(ItemTypePhoto.id).where(ItemTypePhoto.item_type_id == item_id)) is None


def test_concurrent_uploads_at_last_position(engine, private_storage):
    with Session(engine, expire_on_commit=False) as setup:
        provider = _provider(setup, "Concurrent photo provider")
        category = _category(setup, provider)
        item = _item_type({"provider": provider, "category": category})
        setup.add(item)
        setup.commit()
        provider_id, item_id, category_id = provider.id, item.id, category.id
        for _ in range(4):
            photo_service.upload_photo(setup, provider_id, item_id, BytesIO(_image()))

    barrier = Barrier(2)

    def upload():
        with Session(engine) as session:
            barrier.wait(timeout=10)
            try:
                photo_service.upload_photo(session, provider_id, item_id, BytesIO(_image()))
            except photo_service.PhotoLimitReached:
                return False
            return True

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(lambda _: upload(), range(2))) == [False, True]
        with Session(engine) as session:
            photos = photo_service.list_photos(session, provider_id, item_id)
            assert len(photos) == len(list(private_storage.iterdir())) == 5
            assert sum(photo.is_representative for photo in photos) == 1
    finally:
        with Session(engine) as cleanup:
            cleanup.execute(delete(ItemTypePhoto).where(ItemTypePhoto.item_type_id == item_id))
            cleanup.execute(delete(ItemType).where(ItemType.id == item_id))
            cleanup.execute(delete(Category).where(Category.id == category_id))
            cleanup.execute(delete(Organization).where(Organization.id == provider_id))
            cleanup.commit()
