"""Signed-in browse API visibility, filtering, availability and L3 photo integration."""

from datetime import UTC, datetime, timedelta
from io import BytesIO

import pytest
from sqlalchemy import event

from app.catalog.models import AssetOperatingStatus, Category, ItemTypeTag, LendingTarget, Tag
from app.catalog.photo_service import upload_photo
from app.core import storage
from app.orgs.models import Organization, OrgKind, OrgStatus
from app.orgs.schemas import Counter, LendingPolicy
from app.reservations.models import ReservationAsset
from tests.conftest import login
from tests.test_catalog_api import _asset, _item_type, _reservation
from tests.test_catalog_api import catalog_api_data as catalog_api_data
from tests.test_storage import _image

PROVIDERS = "/api/v1/providers"
ITEMS = "/api/v1/items"
PERIOD = {"start": "2026-12-01T18:00:00+09:00", "end": "2026-12-01T20:00:00+09:00"}


@pytest.fixture
def public_catalog(db, catalog_api_data):
    data = catalog_api_data
    provider = data["provider"]
    provider.is_public = True
    provider.name = "Camping Equipment"
    provider.description = "Loan office with 100% reusable gear."
    item = _item_type(data, name="Canvas Tent", is_public=True)
    db.add(item)
    db.flush()
    return data, item


def _provider_items(provider_id):
    return f"{PROVIDERS}/{provider_id}/items"


def _tag(db, item, *tags):
    db.add_all(
        ItemTypeTag(provider_id=item.provider_id, item_type_id=item.id, tag_id=tag.id)
        for tag in tags
    )
    db.flush()


def test_visibility_and_counter(client, db, public_catalog, monkeypatch):
    data, item = public_catalog
    provider = data["provider"]
    other = data["other_provider"]
    other.status = OrgStatus.TERMINATED
    data["borrower"].is_public = True
    hidden = _item_type(data, name="Hidden item")
    hidden_category = Category(provider_id=provider.id, name="Hidden category")
    hidden_tag = Tag(provider_id=provider.id, name="Hidden tag")
    db.add_all([hidden_category, hidden_tag])
    db.flush()
    hidden.category_id = hidden_category.id
    db.add(hidden)
    db.flush()
    _tag(db, hidden, hidden_tag)

    for path in (
        PROVIDERS,
        f"{PROVIDERS}/{provider.id}",
        _provider_items(provider.id),
        f"{ITEMS}/{item.id}",
    ):
        assert client.get(path).status_code == 401
    login(client, data["users"]["outsider"])
    counter = Counter(place_name="Loan desk", location_guidance="Main entrance")
    monkeypatch.setattr(
        "app.catalog.browse_service.get_lending_policy",
        lambda db, provider_id: LendingPolicy(provider_id=provider_id, version=1, counter=counter),
    )
    result = client.get(PROVIDERS, params={"q": "  100% rEUSABLE  "}).json()
    assert result["total"] == 1
    assert result["items"][0]["counter"] == counter.model_dump()
    assert client.get(PROVIDERS, params={"q": "% reusable"}).json()["total"] == 1
    assert client.get(PROVIDERS, params={"q": "%never"}).json()["total"] == 0
    detail = client.get(f"{PROVIDERS}/{provider.id}").json()
    assert detail["categories"] == [{"id": item.category_id, "name": "Camping"}]
    assert detail["tags"] == []
    assert client.get(f"{ITEMS}/{item.id}").json()["counter"] == counter.model_dump()
    assert client.get(f"{ITEMS}/{item.id}", params={"provider_id": provider.id}).status_code == 200
    assert client.get(f"{ITEMS}/{item.id}", params={"provider_id": other.id}).status_code == 404
    assert client.get(f"{ITEMS}/{hidden.id}", params={"reservation_id": 1}).status_code == 404
    for invalid in (other.id, data["borrower"].id, 999999):
        assert client.get(f"{PROVIDERS}/{invalid}").status_code == 404
        assert client.get(_provider_items(invalid)).status_code == 404
    provider.is_public = False
    db.flush()
    login(client, data["users"]["admin"])
    assert client.get(f"{ITEMS}/{item.id}").status_code == 404
    assert client.get(PROVIDERS).json()["total"] == 0
    assert client.get(f"{ITEMS}/999999").status_code == 404


def test_item_search_filters_tag_and_sort(client, db, public_catalog):
    data, item = public_catalog
    older = datetime(2026, 11, 25, tzinfo=UTC)
    item.created_at = older
    another = _item_type(
        data,
        name="canvas TENT",
        description="Has a literal _ underscore.",
        is_public=True,
        lending_target=LendingTarget.ORGANIZATIONS_ONLY,
        created_at=older + timedelta(days=1),
    )
    other = _item_type(
        data,
        name="Canvas Tent",
        is_public=True,
        provider_id=data["other_provider"].id,
        category_id=data["other_category"].id,
    )
    db.add_all([another, other])
    db.flush()
    _tag(db, item, data["tag_a"], data["tag_b"])
    _tag(db, another, data["tag_a"])
    login(client, data["users"]["outsider"])
    path = _provider_items(item.provider_id)

    def search(**params):
        response = client.get(path, params=params)
        assert response.status_code == 200, response.text
        return [row["id"] for row in response.json()["items"]]

    assert search(q="  CANVAS ") == [item.id, another.id]
    assert search(q=" ") == [item.id, another.id]
    assert search(q="ALPINE") == [item.id, another.id]
    assert search(q="family") == [item.id]
    assert search(q="_") == [another.id]
    assert search(q="%") == []
    assert search(q="four-person") == [item.id]
    assert search(sort="newest") == [another.id, item.id]
    assert search(category=item.category_id, tag=[data["tag_a"].id, data["tag_b"].id]) == [item.id]
    assert search(category=data["other_category"].id) == []
    assert search(tag=[data["other_tag"].id]) == []
    assert search(target="individual") == [item.id]
    assert search(target="organization") == [item.id, another.id]
    db.add_all([_asset(item, "L5-filter-1"), _asset(another, "L5-filter-2")])
    db.flush()
    assert search(
        q="CANVAS",
        category=item.category_id,
        tag=[data["tag_a"].id, data["tag_b"].id],
        target="individual",
        **PERIOD,
    ) == [item.id]


def test_provider_search_paginates_after_filtering_and_name_order(client, db, public_catalog):
    data, _ = public_catalog
    providers = [
        Organization(
            kind=OrgKind.PROVIDER,
            status=OrgStatus.ACTIVE,
            is_public=True,
            name="Shared name" if i % 2 else "shared NAME",
            description="Equipment counter",
        )
        for i in range(21)
    ]
    db.add_all(providers)
    db.flush()
    login(client, data["users"]["outsider"])
    query = {"q": "  EQUIPMENT COuNTER "}
    first = client.get(PROVIDERS, params=query).json()
    second = client.get(PROVIDERS, params={**query, "page": 2}).json()
    assert first["total"] == second["total"] == 21
    assert first["page_size"] == second["page_size"] == 20
    assert [row["id"] for row in first["items"]] == sorted(row.id for row in providers)[:20]
    assert [row["id"] for row in second["items"]] == [max(row.id for row in providers)]


def test_item_tags_are_batched_and_match_detail(client, db, public_catalog):
    data, item = public_catalog
    another = _item_type(data, name="Sleeping bag", is_public=True)
    db.add(another)
    db.flush()
    _tag(db, item, data["tag_a"], data["tag_b"])
    connection = db.connection()
    tag_queries = []

    def record_queries(_conn, _cursor, sql, _params, _ctx, _many):
        if "FROM item_type_tags" in sql:
            tag_queries.append(sql)

    login(client, data["users"]["outsider"])
    event.listen(connection, "before_cursor_execute", record_queries)
    try:
        response = client.get(_provider_items(item.provider_id))
    finally:
        event.remove(connection, "before_cursor_execute", record_queries)
    assert response.status_code == 200
    assert len(tag_queries) == 1
    rows = {row["id"]: row for row in response.json()["items"]}
    assert rows[another.id]["tags"] == []
    assert rows[item.id]["tags"] == [
        {"id": tag.id, "name": tag.name} for tag in (data["tag_a"], data["tag_b"])
    ]
    assert client.get(f"{ITEMS}/{item.id}").json()["tags"] == rows[item.id]["tags"]


@pytest.mark.parametrize(
    "params",
    [
        {"q": "a" * 101},
        {"page": 0},
        {"category": -1},
        {"tag": 0},
        {"target": "both"},
        {"sort": "invalid"},
        {"start": PERIOD["start"]},
        {**PERIOD, "start": "2026-12-01T18:00:00"},
        {**PERIOD, "start": "2026-12-01T18:15:00+09:00"},
        {**PERIOD, "start": PERIOD["end"]},
        {**PERIOD, "start": "1796115600"},
    ],
)
def test_validation(client, public_catalog, params):
    data, item = public_catalog
    login(client, data["users"]["outsider"])
    response = client.get(_provider_items(item.provider_id), params=params)
    assert response.status_code == 422, response.text


def test_period_filters_before_paging_and_does_not_expose_assignments(
    client, db, public_catalog, monkeypatch
):
    data, item = public_catalog
    item.name = "A blocked item"
    reserved = _asset(item, "L5-blocked")
    db.add(reserved)
    db.flush()
    reservation = _reservation(db, data, item, data["users"]["outsider"])
    monkeypatch.setattr(
        "app.reservations.service.utcnow", lambda: reservation.start_at - timedelta(minutes=30)
    )
    db.add(
        ReservationAsset(
            reservation_id=reservation.id,
            asset_id=reserved.id,
            blocked_from=reservation.start_at,
            blocked_until=reservation.end_at + timedelta(hours=1),
        )
    )
    candidates = [_item_type(data, name=f"Available {i:02}", is_public=True) for i in range(21)]
    db.add_all(candidates)
    db.flush()
    db.add_all(_asset(row, f"L5-{i}") for i, row in enumerate(candidates))
    db.add(_asset(item, "L5-repair", AssetOperatingStatus.UNDER_REPAIR))
    db.flush()
    login(client, data["users"]["outsider"])
    path = _provider_items(item.provider_id)
    assert client.get(path).json()["items"][0]["quantity"] == 1
    assert client.get(path).json()["items"][0]["quantity_basis"] == "normal"
    connection = db.connection()
    availability_reads = []

    def record_queries(_conn, _cursor, sql, _params, _ctx, _many):
        if "FROM assets" in sql or "FROM reservation_assets" in sql:
            availability_reads.append(sql)

    event.listen(connection, "before_cursor_execute", record_queries)
    try:
        response = client.get(path, params=PERIOD)
        assert response.status_code == 200, response.text
    finally:
        event.remove(connection, "before_cursor_execute", record_queries)
    assert len(availability_reads) == 3
    payload = response.json()
    assert payload["total"] == 21 and payload["page_size"] == 20 and len(payload["items"]) == 20
    assert all(row["quantity"] == 1 for row in payload["items"])
    assert all(row["quantity_basis"] == "period_available" for row in payload["items"])
    assert set(payload["items"][0]) == {
        "id",
        "name",
        "provider_id",
        "provider_name",
        "category",
        "tags",
        "lending_target",
        "quantity",
        "quantity_basis",
        "representative_thumbnail_url",
    }
    second_page = client.get(path, params={**PERIOD, "page": 2}).json()
    assert [row["id"] for row in second_page["items"]] == [candidates[-1].id]
    assert client.get(f"{ITEMS}/{item.id}", params=PERIOD).json()["quantity"] == 0


def test_browse_uses_l3_photo_routes(client, db, public_catalog, tmp_path, monkeypatch):
    data, item = public_catalog
    monkeypatch.setattr(storage.settings, "storage_root", tmp_path)
    login(client, data["users"]["outsider"])
    path = _provider_items(item.provider_id)
    assert client.get(path).json()["items"][0]["representative_thumbnail_url"] is None
    image = _image()
    photo = upload_photo(db, item.provider_id, item.id, BytesIO(image))
    url = f"{PROVIDERS}/{item.provider_id}/item-types/{item.id}/photos/{photo.id}"
    thumb = url + "/thumbnail"
    assert client.get(path).json()["items"][0]["representative_thumbnail_url"] == thumb
    assert client.get(f"{ITEMS}/{item.id}").json()["representative_thumbnail_url"] == thumb
    response = client.get(thumb)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert client.get(url).content == image
    item.is_public = False
    db.flush()
    assert client.get(thumb).status_code == 404
    assert client.get(path).json()["total"] == 0
