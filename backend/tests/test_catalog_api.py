"""Provider-scoped item type, category, and tag API tests."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.catalog.models import (
    Asset,
    AssetOperatingStatus,
    Category,
    ItemType,
    ItemTypeTag,
    LendingTarget,
    Tag,
)
from app.loans.state import AssetProgress, TransactionStatus
from app.orgs.models import Membership, Organization, OrgKind, OrgStatus, Role
from app.reservations.models import Reservation, ReservationAsset
from tests.conftest import login

API = "/api/v1/providers/{provider_id}"


@pytest.fixture
def catalog_api_data(db, make_user):
    provider = Organization(
        kind=OrgKind.PROVIDER,
        name="Private Provider",
        status=OrgStatus.ACTIVE,
        is_public=False,
    )
    other_provider = Organization(
        kind=OrgKind.PROVIDER,
        name="Other Provider",
        status=OrgStatus.ACTIVE,
        is_public=True,
    )
    borrower = Organization(
        kind=OrgKind.GROUP,
        name="Borrower Club",
        status=OrgStatus.ACTIVE,
    )
    db.add_all([provider, other_provider, borrower])
    db.flush()

    users = {
        "admin": make_user(),
        "operator": make_user(),
        "wrong_role": make_user(),
        "outsider": make_user(),
    }
    for name, role in (
        ("admin", Role.PROVIDER_ADMIN),
        ("operator", Role.PROVIDER_OPERATOR),
        ("wrong_role", Role.OWNER),
    ):
        db.add(
            Membership(
                user_id=users[name].id,
                organization_id=provider.id,
                role=role,
            )
        )

    category = Category(provider_id=provider.id, name="Camping")
    other_category = Category(provider_id=other_provider.id, name="Other category")
    tag_a = Tag(provider_id=provider.id, name="Alpine")
    tag_b = Tag(provider_id=provider.id, name="Family")
    other_tag = Tag(provider_id=other_provider.id, name="Other tag")
    db.add_all([category, other_category, tag_a, tag_b, other_tag])
    db.flush()
    return {
        "provider": provider,
        "other_provider": other_provider,
        "borrower": borrower,
        "users": users,
        "category": category,
        "other_category": other_category,
        "tag_a": tag_a,
        "tag_b": tag_b,
        "other_tag": other_tag,
    }


def _item_type(data, *, name="Tent", is_public=False, **overrides):
    values = {
        "provider_id": data["provider"].id,
        "category_id": data["category"].id,
        "name": name,
        "description": "Four-person camping tent.",
        "lending_target": LendingTarget.BOTH,
        "is_public": is_public,
    }
    values.update(overrides)
    return ItemType(**values)


def _asset(item_type, asset_number, status=AssetOperatingStatus.NORMAL):
    return Asset(
        provider_id=item_type.provider_id,
        item_type_id=item_type.id,
        asset_number=asset_number,
        operating_status=status,
    )


def _payload(data, **overrides):
    values = {
        "name": "Tent",
        "description": "Four-person camping tent.",
        "precautions": "Dry before returning.",
        "category_id": data["category"].id,
        "tag_ids": [data["tag_a"].id, data["tag_b"].id],
        "lending_target": "both",
    }
    values.update(overrides)
    return values


def _reservation(db, data, item_type, applicant):
    start = datetime(2026, 12, 1, 9, tzinfo=UTC)
    reservation = Reservation(
        number=f"R-2026-{uuid4().hex[:8]}",
        provider_id=data["provider"].id,
        provider_name_snapshot=data["provider"].name,
        borrower_org_id=data["borrower"].id,
        applicant_id=applicant.id,
        person_in_charge_id=applicant.id,
        item_type_id=item_type.id,
        quantity=1,
        start_at=start,
        end_at=start + timedelta(hours=2),
        purpose="Preservation test",
        status=TransactionStatus.CONFIRMED,
        approval_deadline=start - timedelta(hours=1),
        pickup_deadline=start + timedelta(hours=1),
        policy_version=1,
        policy_snapshot={"version": 1},
        item_name_snapshot=item_type.name,
        counter_snapshot={"place_name": "Counter"},
        idempotency_key=uuid4().hex,
    )
    db.add(reservation)
    db.flush()
    return reservation


def test_provider_admin_and_operator_can_create_private_types_without_assets(
    client, db, catalog_api_data
):
    data = catalog_api_data
    for role_name in ("admin", "operator"):
        login(client, data["users"][role_name])
        response = client.post(
            f"{API.format(provider_id=data['provider'].id)}/item-types",
            json=_payload(data),
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["is_public"] is False
        assert body["normal_quantity"] == 0
        assert body["tag_ids"] == sorted([data["tag_a"].id, data["tag_b"].id])
        assert db.query(Asset).filter_by(item_type_id=body["id"]).count() == 0


def test_item_type_list_detail_and_pagination_are_provider_scoped(client, db, catalog_api_data):
    data = catalog_api_data
    types = [_item_type(data, name=f"Item {number:02}") for number in range(21)]
    db.add_all(types)
    db.flush()
    login(client, data["users"]["admin"])
    url = f"{API.format(provider_id=data['provider'].id)}/item-types"

    first = client.get(url)
    second = client.get(f"{url}?page=2")
    detail = client.get(f"{url}/{types[0].id}")
    missing = client.get(f"{url}/999999")
    invalid_page = client.get(f"{url}?page=0")

    assert first.status_code == 200
    body = first.json()
    assert (body["page"], body["page_size"], body["total"]) == (1, 20, 21)
    assert [row["name"] for row in body["items"]] == [f"Item {n:02}" for n in range(20)]
    assert len(second.json()["items"]) == 1
    assert detail.status_code == 200
    assert detail.json()["id"] == types[0].id
    assert missing.status_code == 404
    assert invalid_page.status_code == 422


def test_item_type_not_owned_by_provider_is_hidden(client, db, catalog_api_data):
    data = catalog_api_data
    other_type = ItemType(
        provider_id=data["other_provider"].id,
        category_id=data["other_category"].id,
        name="Other tent",
        description="A tent.",
        lending_target=LendingTarget.BOTH,
    )
    db.add(other_type)
    db.flush()
    login(client, data["users"]["admin"])

    response = client.get(
        f"{API.format(provider_id=data['provider'].id)}/item-types/{other_type.id}"
    )

    assert response.status_code == 404


def test_list_normal_quantity_counts_only_assets_for_each_provider_owned_type(
    client, db, catalog_api_data
):
    data = catalog_api_data
    tent = _item_type(data, name="Tent")
    sleeping_bag = _item_type(data, name="Sleeping bag")
    other_provider_type = ItemType(
        provider_id=data["other_provider"].id,
        category_id=data["other_category"].id,
        name="Other provider tent",
        description="A tent.",
        lending_target=LendingTarget.BOTH,
    )
    db.add_all([tent, sleeping_bag, other_provider_type])
    db.flush()
    db.add_all(
        [
            _asset(tent, "TENT-001"),
            _asset(tent, "TENT-002"),
            _asset(tent, "TENT-003", AssetOperatingStatus.UNDER_REPAIR),
            _asset(tent, "TENT-004", AssetOperatingStatus.LOST),
            _asset(tent, "TENT-005", AssetOperatingStatus.RETIRED),
            _asset(sleeping_bag, "BAG-001"),
            _asset(other_provider_type, "OTHER-001"),
        ]
    )
    db.flush()
    login(client, data["users"]["admin"])

    response = client.get(f"{API.format(provider_id=data['provider'].id)}/item-types")

    assert response.status_code == 200
    quantities = {row["name"]: row["normal_quantity"] for row in response.json()["items"]}
    assert quantities == {"Sleeping bag": 1, "Tent": 2}


def test_detail_normal_quantity_is_zero_without_assets(client, db, catalog_api_data):
    data = catalog_api_data
    item_type = _item_type(data)
    db.add(item_type)
    db.flush()
    login(client, data["users"]["admin"])

    response = client.get(
        f"{API.format(provider_id=data['provider'].id)}/item-types/{item_type.id}"
    )

    assert response.status_code == 200
    assert response.json()["normal_quantity"] == 0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("name", "  "),
        ("name", "n" * 101),
        ("description", " "),
        ("description", "d" * 5001),
        ("precautions", "p" * 3001),
        ("lending_target", "everyone"),
        ("category_id", 0),
        ("tag_ids", [0]),
        ("tag_ids", [None]),
    ],
)
def test_item_type_create_validation_returns_422(client, catalog_api_data, field, value):
    data = catalog_api_data
    login(client, data["users"]["admin"])

    response = client.post(
        f"{API.format(provider_id=data['provider'].id)}/item-types",
        json=_payload(data, **{field: value}),
    )

    assert response.status_code == 422
    assert "detail" in response.json()


def test_create_rejects_null_nonnullable_and_provider_fields(client, catalog_api_data):
    data = catalog_api_data
    login(client, data["users"]["admin"])
    url = f"{API.format(provider_id=data['provider'].id)}/item-types"

    for extra in ({"category_id": None}, {"tag_ids": None}, {"provider_id": 999}):
        assert client.post(url, json=_payload(data, **extra)).status_code == 422


def test_create_rejects_duplicate_or_excessive_tag_ids(client, catalog_api_data):
    data = catalog_api_data
    login(client, data["users"]["admin"])
    url = f"{API.format(provider_id=data['provider'].id)}/item-types"

    duplicate = client.post(
        url,
        json=_payload(data, tag_ids=[data["tag_a"].id, data["tag_a"].id]),
    )
    excessive = client.post(url, json=_payload(data, tag_ids=list(range(100, 111))))

    assert duplicate.status_code == 422
    assert excessive.status_code == 422


@pytest.mark.parametrize("reference", ["category_id", "tag_ids"])
def test_create_rejects_cross_provider_references_as_not_found(client, catalog_api_data, reference):
    data = catalog_api_data
    login(client, data["users"]["admin"])
    value = data["other_category"].id if reference == "category_id" else [data["other_tag"].id]

    response = client.post(
        f"{API.format(provider_id=data['provider'].id)}/item-types",
        json=_payload(data, **{reference: value}),
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Not found"


@pytest.mark.parametrize("reference", ["category_id", "tag_ids"])
def test_create_rejects_nonexistent_references_as_not_found(client, catalog_api_data, reference):
    data = catalog_api_data
    login(client, data["users"]["admin"])
    value = 999999 if reference == "category_id" else [999999]

    response = client.post(
        f"{API.format(provider_id=data['provider'].id)}/item-types",
        json=_payload(data, **{reference: value}),
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Not found"


def test_update_omitted_fields_null_precautions_and_empty_tags(client, db, catalog_api_data):
    data = catalog_api_data
    item_type = _item_type(data)
    db.add(item_type)
    db.flush()
    db.add_all(
        [
            ItemTypeTag(
                provider_id=data["provider"].id,
                item_type_id=item_type.id,
                tag_id=tag.id,
            )
            for tag in (data["tag_a"], data["tag_b"])
        ]
    )
    db.flush()
    login(client, data["users"]["admin"])
    url = f"{API.format(provider_id=data['provider'].id)}/item-types/{item_type.id}"

    response = client.patch(url, json={"name": "New tent", "precautions": None})
    body = response.json()
    assert response.status_code == 200
    assert body["description"] == item_type.description
    assert body["category_id"] == data["category"].id
    assert body["precautions"] is None
    assert body["tag_ids"] == sorted([data["tag_a"].id, data["tag_b"].id])

    cleared = client.patch(url, json={"tag_ids": []})
    assert cleared.status_code == 200
    assert cleared.json()["tag_ids"] == []


@pytest.mark.parametrize(
    "patch",
    [
        {},
        {"name": None},
        {"description": None},
        {"category_id": None},
        {"tag_ids": None},
        {"lending_target": None},
        {"provider_id": 9},
    ],
)
def test_patch_rejects_empty_or_prohibited_null_fields(client, db, catalog_api_data, patch):
    data = catalog_api_data
    item_type = _item_type(data)
    db.add(item_type)
    db.flush()
    login(client, data["users"]["admin"])

    response = client.patch(
        f"{API.format(provider_id=data['provider'].id)}/item-types/{item_type.id}",
        json=patch,
    )

    assert response.status_code == 422


def test_patch_cross_provider_references_return_404_without_partial_update(
    client, db, catalog_api_data
):
    data = catalog_api_data
    item_type = _item_type(data)
    db.add(item_type)
    db.flush()
    db.add(
        ItemTypeTag(
            provider_id=data["provider"].id,
            item_type_id=item_type.id,
            tag_id=data["tag_a"].id,
        )
    )
    db.flush()
    login(client, data["users"]["admin"])

    response = client.patch(
        f"{API.format(provider_id=data['provider'].id)}/item-types/{item_type.id}",
        json={"name": "Must not persist", "tag_ids": [data["other_tag"].id]},
    )

    db.refresh(item_type)
    assert response.status_code == 404
    assert item_type.name == "Tent"
    assert db.query(ItemTypeTag).filter_by(item_type_id=item_type.id).count() == 1


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("name", "n" * 101),
        ("description", "d" * 5001),
        ("precautions", "p" * 3001),
        ("lending_target", "everyone"),
        ("tag_ids", [0]),
        ("tag_ids", [None]),
    ],
)
def test_patch_rejects_invalid_values(client, db, catalog_api_data, field, value):
    data = catalog_api_data
    item_type = _item_type(data)
    db.add(item_type)
    db.flush()
    login(client, data["users"]["admin"])

    response = client.patch(
        f"{API.format(provider_id=data['provider'].id)}/item-types/{item_type.id}",
        json={field: value},
    )

    assert response.status_code == 422


@pytest.mark.parametrize(
    ("reference", "value"),
    [("category_id", 999999), ("tag_ids", [999999])],
)
def test_patch_nonexistent_references_return_404(client, db, catalog_api_data, reference, value):
    data = catalog_api_data
    item_type = _item_type(data)
    db.add(item_type)
    db.flush()
    login(client, data["users"]["admin"])

    response = client.patch(
        f"{API.format(provider_id=data['provider'].id)}/item-types/{item_type.id}",
        json={reference: value},
    )

    assert response.status_code == 404


def test_publication_is_independent_of_provider_visibility_and_counter(
    client, db, catalog_api_data
):
    data = catalog_api_data
    item_type = _item_type(data)
    second_type = _item_type(data, name="Sleeping bag")
    db.add_all([item_type, second_type])
    db.flush()
    login(client, data["users"]["operator"])
    url = f"{API.format(provider_id=data['provider'].id)}/item-types"

    published = client.patch(f"{url}/{item_type.id}/publication", json={"is_public": True})
    assert published.status_code == 200
    assert published.json()["is_public"] is True
    assert published.json()["normal_quantity"] == 0
    assert data["provider"].is_public is False

    unpublished = client.patch(f"{url}/{item_type.id}/publication", json={"is_public": False})
    other = client.patch(f"{url}/{second_type.id}/publication", json={"is_public": True})
    assert unpublished.json()["is_public"] is False
    assert other.json()["is_public"] is True
    assert data["provider"].is_public is False


def test_publication_preserves_assets_reservations_and_assignments(client, db, catalog_api_data):
    data = catalog_api_data
    item_type = _item_type(data, is_public=True)
    db.add(item_type)
    db.flush()
    asset = Asset(
        provider_id=data["provider"].id,
        item_type_id=item_type.id,
        asset_number="TENT-001",
    )
    db.add(asset)
    db.flush()
    reservation = _reservation(db, data, item_type, data["users"]["outsider"])
    reservation.status = TransactionStatus.ON_LOAN
    reservation.picked_up_at = reservation.start_at
    assignment = ReservationAsset(
        reservation_id=reservation.id,
        asset_id=asset.id,
        blocked_from=reservation.start_at,
        blocked_until=reservation.end_at + timedelta(minutes=60),
        asset_state=AssetProgress.ON_LOAN,
    )
    assignment_snapshot = (
        assignment.blocked_from,
        assignment.blocked_until,
        assignment.released_at,
        assignment.asset_state,
    )
    reservation_snapshot = (reservation.status, reservation.picked_up_at)
    db.add(assignment)
    db.flush()
    login(client, data["users"]["admin"])

    response = client.patch(
        f"{API.format(provider_id=data['provider'].id)}/item-types/{item_type.id}/publication",
        json={"is_public": False},
    )

    assert response.status_code == 200
    assert response.json()["normal_quantity"] == 1
    db.refresh(reservation)
    db.refresh(assignment)
    assert db.get(Asset, asset.id) is not None
    assert (reservation.status, reservation.picked_up_at) == reservation_snapshot
    assert (
        assignment.blocked_from,
        assignment.blocked_until,
        assignment.released_at,
        assignment.asset_state,
    ) == assignment_snapshot
    assert item_type.is_public is False


def test_category_and_tag_lists_are_scoped_and_deterministic(client, catalog_api_data):
    data = catalog_api_data
    login(client, data["users"]["admin"])
    base = API.format(provider_id=data["provider"].id)

    categories = client.get(f"{base}/categories")
    tags = client.get(f"{base}/tags")

    assert [row["name"] for row in categories.json()] == ["Camping"]
    assert [row["name"] for row in tags.json()] == ["Alpine", "Family"]
    assert "provider_id" not in categories.json()[0]


@pytest.mark.parametrize("resource", ["categories", "tags"])
def test_create_category_and_tag_and_reject_normalized_duplicates(
    client, catalog_api_data, resource
):
    data = catalog_api_data
    login(client, data["users"]["admin"])
    url = f"{API.format(provider_id=data['provider'].id)}/{resource}"
    existing_name = "Camping" if resource == "categories" else "Alpine"

    created = client.post(url, json={"name": "  New label  "})
    duplicate = client.post(url, json={"name": f" {existing_name.lower()} "})
    invalid = client.post(url, json={"name": " "})
    too_long = client.post(url, json={"name": "n" * 31})

    assert created.status_code == 201
    assert created.json()["name"] == "New label"
    assert duplicate.status_code == 409
    assert invalid.status_code == 422
    assert too_long.status_code == 422


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("get", "/item-types", None),
        ("get", "/categories", None),
        ("get", "/tags", None),
        ("post", "/item-types", {}),
        ("post", "/categories", {"name": "Gear"}),
        ("post", "/tags", {"name": "Gear"}),
    ],
)
def test_catalog_routes_require_login(client, catalog_api_data, method, path, body):
    url = f"{API.format(provider_id=catalog_api_data['provider'].id)}{path}"
    response = (
        getattr(client, method)(url, json=body)
        if body is not None
        else getattr(client, method)(url)
    )
    assert response.status_code == 401


def test_wrong_role_gets_403_and_nonmember_gets_404(client, catalog_api_data):
    data = catalog_api_data
    url = f"{API.format(provider_id=data['provider'].id)}/item-types"
    login(client, data["users"]["wrong_role"])
    assert client.get(url).status_code == 403
    login(client, data["users"]["outsider"])
    assert client.get(url).status_code == 404


def test_inactive_provider_is_not_accessible(client, db, catalog_api_data):
    data = catalog_api_data
    data["provider"].status = OrgStatus.TERMINATED
    db.flush()
    login(client, data["users"]["admin"])

    response = client.get(f"{API.format(provider_id=data['provider'].id)}/item-types")

    assert response.status_code == 404


@pytest.mark.parametrize("role", ["admin", "operator"])
@pytest.mark.parametrize("resource", ["categories", "tags"])
def test_manage_taxonomy_labels(client, db, catalog_api_data, role, resource):
    data = catalog_api_data
    label = data["category"] if resource == "categories" else data["tag_a"]
    url = f"{API.format(provider_id=data['provider'].id)}/{resource}/{label.id}"
    assert client.patch(url, json={"name": "Renamed"}).status_code == 401
    login(client, data["users"]["wrong_role"])
    assert client.delete(url).status_code == 403
    login(client, data["users"]["outsider"])
    assert client.delete(url).status_code == 404
    login(client, data["users"][role])
    foreign = data["other_category"] if resource == "categories" else data["other_tag"]
    assert client.delete(url.rsplit("/", 1)[0] + f"/{foreign.id}").status_code == 404
    assert client.patch(url, json={"name": " "}).status_code == 422
    assert client.patch(url, json={"name": "x" * 31}).status_code == 422
    duplicate = client.post(url.rsplit("/", 1)[0], json={"name": "Reserved"})
    assert duplicate.status_code == 201
    assert (
        client.patch(url, json={"name": " reserved "}).json()["detail"]["code"] == "duplicate_name"
    )
    assert client.patch(url, json={"name": "  Renamed  "}).json() == {
        "id": label.id,
        "name": "Renamed",
    }
    model = type(label)
    assert client.delete(url).status_code == 204
    assert db.get(model, label.id) is None


def test_replace_used_category_and_unlink_tag(client, db, catalog_api_data):
    data = catalog_api_data
    provider_id = data["provider"].id
    base = API.format(provider_id=provider_id)
    login(client, data["users"]["admin"])
    item = _item_type(data, is_public=True)
    private_item = _item_type(data, name="Private tent")
    db.add_all([item, private_item])
    db.flush()
    reservation = _reservation(db, data, item, data["users"]["admin"])
    asset = _asset(item, "TENT-001")
    db.add(asset)
    original = data["category"].id
    tag = data["tag_a"].id
    db.add(ItemTypeTag(provider_id=provider_id, item_type_id=item.id, tag_id=tag))
    db.flush()
    [used] = client.get(f"{base}/categories").json()
    assert used["item_type_count"] == 2
    url = f"{base}/categories/{original}"
    conflict = client.delete(url)
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["item_type_count"] == 2
    assert client.delete(url, params={"replacement_category_id": original}).status_code == 422
    foreign = data["other_category"].id
    assert client.delete(url, params={"replacement_category_id": foreign}).status_code == 404
    replacement = client.post(f"{base}/categories", json={"name": "Outdoor"}).json()["id"]
    assert client.delete(url, params={"replacement_category_id": replacement}).status_code == 204
    db.refresh(item)
    db.refresh(private_item)
    assert item.category_id == private_item.category_id == replacement
    assert reservation.item_type_id == item.id
    assert asset.item_type_id == item.id
    browse = f"{base}/items"
    data["provider"].is_public = True
    db.flush()
    assert [
        row["id"] for row in client.get(browse, params={"category": replacement}).json()["items"]
    ] == [item.id]
    assert client.get(browse, params={"category": original}).json()["items"] == []
    assert client.delete(f"{base}/tags/{tag}").status_code == 204
    assert client.get(f"{base}/item-types/{item.id}").json()["tag_ids"] == []
    assert client.get(browse, params={"tag": tag}).json()["items"] == []


def test_category_replace_rolls_back_when_source_delete_fails(client, db, catalog_api_data):
    data = catalog_api_data
    login(client, data["users"]["admin"])
    base = API.format(provider_id=data["provider"].id)
    item = _item_type(data)
    db.add(item)
    db.flush()
    original = data["category"].id
    replacement = client.post(f"{base}/categories", json={"name": "Replacement"}).json()["id"]
    # A second FK deliberately blocks deletion after the item update.
    db.execute(text("CREATE TABLE l8_category_guard (id int REFERENCES categories(id))"))
    db.execute(text("INSERT INTO l8_category_guard VALUES (:id)"), {"id": original})
    db.commit()
    assert (
        client.delete(
            f"{base}/categories/{original}", params={"replacement_category_id": replacement}
        ).status_code
        == 409
    )
    db.refresh(item)
    assert item.category_id == original
    assert db.get(Category, original) is not None
