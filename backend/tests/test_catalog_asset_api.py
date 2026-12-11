"""Provider-scoped L2 asset management API tests."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.catalog.models import Asset, AssetOperatingStatus, Category, ItemType
from app.catalog.schemas import AssetCreate
from app.catalog.service import register_assets
from app.loans.state import AssetProgress, TransactionStatus
from app.orgs.models import Organization
from app.reservations.models import ReservationAsset
from tests.conftest import login
from tests.test_catalog_api import API, _asset, _item_type, _reservation
from tests.test_catalog_api import catalog_api_data as catalog_api_data
from tests.test_catalog_models import _category, _provider


@pytest.fixture
def inventory(db, catalog_api_data):
    data = catalog_api_data
    item_type = _item_type(data)
    other_type = _item_type(
        data,
        provider_id=data["other_provider"].id,
        category_id=data["other_category"].id,
    )
    db.add_all([item_type, other_type])
    db.flush()
    return data, item_type, other_type


@pytest.mark.parametrize("quantity", [1, 100])
def test_register_batch_and_list(client, inventory, quantity):
    data, item_type, _ = inventory
    login(client, data["users"]["operator"])
    url = f"{API.format(provider_id=item_type.provider_id)}/item-types/{item_type.id}/assets"
    response = client.post(url, json=[{"serial": str(n)} for n in range(quantity)])

    assert response.status_code == 201, response.text
    rows = response.json()
    assert [row["serial"] for row in rows] == [str(n) for n in range(quantity)]
    assert len({row["asset_number"] for row in rows}) == quantity
    assert all(row["operating_status"] == "normal" and row["version"] == 1 for row in rows)
    page = client.get(url).json()
    assert page == {"items": rows[:20], "page": 1, "page_size": 20, "total": quantity}


@pytest.mark.parametrize(
    "body",
    [
        [],
        [{}] * 101,
        [{}, {"serial": "x" * 101}],
        [{"remarks": "x" * 1001}],
        [{"asset_number": "MANUAL"}],
    ],
)
def test_invalid_batch_creates_no_assets(client, db, inventory, body):
    data, item_type, _ = inventory
    login(client, data["users"]["admin"])
    url = f"{API.format(provider_id=item_type.provider_id)}/item-types/{item_type.id}/assets"

    assert client.post(url, json=body).status_code == 422
    assert db.scalar(select(Asset.id).where(Asset.item_type_id == item_type.id)) is None


def test_registration_retries_legacy_number_collision(client, db, inventory):
    data, item_type, _ = inventory
    login(client, data["users"]["operator"])
    legacy = _asset(item_type, "LEGACY", AssetOperatingStatus.RETIRED)
    db.add(legacy)
    db.flush()
    legacy.asset_number = f"A-{legacy.id + 1}"
    db.flush()
    url = f"{API.format(provider_id=item_type.provider_id)}/item-types/{item_type.id}/assets"

    response = client.post(url, json=[{}, {}])

    assert response.status_code == 201, response.text
    numbers = {row["asset_number"] for row in response.json()}
    assert len(numbers) == 2
    assert legacy.asset_number not in numbers
    assert client.get(url).json()["total"] == 3


def test_concurrent_batches_allocate_distinct_numbers(engine):
    with Session(engine, expire_on_commit=False) as setup:
        provider = _provider(setup, "Concurrent registration provider")
        category = _category(setup, provider)
        item_type = _item_type({"provider": provider, "category": category})
        setup.add(item_type)
        setup.commit()

    start = Barrier(2)

    def register():
        with Session(engine) as db:
            start.wait(timeout=10)
            return register_assets(
                db,
                provider_id=provider.id,
                item_type_id=item_type.id,
                entries=[AssetCreate() for _ in range(10)],
            )

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(register)
            second = executor.submit(register)
            rows = first.result(timeout=20) + second.result(timeout=20)
        assert len({row.asset_number for row in rows}) == 20
    finally:
        with Session(engine) as cleanup:
            cleanup.execute(delete(Asset).where(Asset.item_type_id == item_type.id))
            cleanup.execute(delete(ItemType).where(ItemType.id == item_type.id))
            cleanup.execute(delete(Category).where(Category.id == category.id))
            cleanup.execute(delete(Organization).where(Organization.id == provider.id))
            cleanup.commit()


def test_provider_permissions_and_scoping(client, db, inventory):
    data, item_type, other_type = inventory
    base = API.format(provider_id=item_type.provider_id)
    other_asset = _asset(other_type, "OTHER")
    db.add(other_asset)
    db.flush()

    assert client.get(f"{base}/inventory").status_code == 401
    for name, expected in (("wrong_role", 403), ("outsider", 404)):
        login(client, data["users"][name])
        assert client.get(f"{base}/inventory").status_code == expected

    login(client, data["users"]["operator"])
    assert client.get(f"{base}/item-types/{other_type.id}/assets").status_code == 404
    assert client.post(f"{base}/item-types/{other_type.id}/assets", json=[{}]).status_code == 404
    url = f"{base}/assets/{other_asset.id}"
    assert client.patch(url, json={"version": 1, "serial": "NEW"}).status_code == 404
    assert (
        client.patch(
            f"{url}/status",
            json={
                "version": 1,
                "status": "lost",
                "reason": "Missing",
            },
        ).status_code
        == 404
    )
    assert client.get(f"{url}/history").status_code == 404


def test_versioned_edits_retire_and_reactivate_with_history(client, db, inventory):
    data, item_type, _ = inventory
    actor = data["users"]["operator"]
    login(client, actor)
    base = API.format(provider_id=item_type.provider_id)
    asset = _asset(item_type, "A-KEEP")
    asset.serial = "OLD"
    asset.remarks = "Keep this"
    db.add(asset)
    db.flush()
    reservation = _reservation(db, data, item_type, actor)
    db.add(
        ReservationAsset(
            reservation_id=reservation.id,
            asset_id=asset.id,
            blocked_from=reservation.start_at,
            blocked_until=reservation.end_at,
        )
    )
    db.flush()
    url = f"{base}/assets/{asset.id}"

    response = client.patch(url, json={"version": 1, "serial": None})
    assert response.status_code == 200, response.text
    current = response.json()
    assert current["version"] == 2
    assert current["serial"] is None
    assert current["remarks"] == "Keep this"

    for path, payload in (
        (url, {"version": 1, "remarks": "Stale"}),
        (f"{url}/status", {"version": 1, "status": "lost", "reason": "Stale"}),
    ):
        conflict = client.patch(path, json=payload)
        assert conflict.status_code == 409
        assert conflict.json() == {"detail": {"code": "asset_version_conflict", "current": current}}

    assert (
        client.patch(
            f"{url}/status",
            json={
                "version": 2,
                "status": "retired",
                "reason": "   ",
            },
        ).status_code
        == 422
    )
    retired = client.patch(
        f"{url}/status",
        json={
            "version": 2,
            "status": "retired",
            "reason": "  Broken frame  ",
        },
    )
    assert retired.status_code == 200, retired.text
    assert retired.json()["asset"]["asset_number"] == "A-KEEP"
    assert retired.json()["asset"]["version"] == 3
    assert retired.json()["affected_reservations"] == [
        {"id": reservation.id, "number": reservation.number},
    ]
    assert db.get(ReservationAsset, (reservation.id, asset.id)) is not None

    restored = client.patch(
        f"{url}/status",
        json={
            "version": 3,
            "status": "normal",
            "reason": "Frame replaced and inspected",
            "inspected": True,
        },
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["asset"]["version"] == 4
    history = client.get(f"{url}/history").json()
    assert history["total"] == 2
    assert [
        (entry["before_status"], entry["after_status"], entry["actor_id"], entry["reason"])
        for entry in history["items"]
    ] == [
        ("retired", "normal", actor.id, "Frame replaced and inspected"),
        ("normal", "retired", actor.id, "Broken frame"),
    ]
    assert all(entry["changed_at"] for entry in history["items"])
    assert all(entry["actor_name"] == actor.name for entry in history["items"])
    assert all("email" not in entry and "student_id" not in entry for entry in history["items"])


def test_inventory_counts_include_empty_types_and_separate_loan_progress(client, db, inventory):
    data, item_type, _ = inventory
    actor = data["users"]["admin"]
    login(client, actor)
    empty_type = _item_type(data, name="Empty")
    db.add(empty_type)
    db.flush()
    for index, (status, progress, released) in enumerate(
        [
            (AssetOperatingStatus.NORMAL, AssetProgress.AWAITING_ONLINE_CONFIRMATION, False),
            (AssetOperatingStatus.NORMAL, AssetProgress.AWAITING_INSPECTION, False),
            (AssetOperatingStatus.NORMAL, AssetProgress.ON_LOAN, True),
            (AssetOperatingStatus.LOST, AssetProgress.ON_LOAN, False),
            (AssetOperatingStatus.UNDER_REPAIR, None, False),
        ]
    ):
        asset = _asset(item_type, f"UNIT-{index}", status)
        db.add(asset)
        reservation = _reservation(db, data, item_type, actor)
        if progress:
            reservation.status = TransactionStatus.ON_LOAN
            reservation.picked_up_at = reservation.start_at
        db.add(
            ReservationAsset(
                reservation_id=reservation.id,
                asset_id=asset.id,
                blocked_from=reservation.start_at,
                blocked_until=reservation.end_at,
                asset_state=progress,
                released_at=reservation.start_at if released else None,
            )
        )
    db.flush()

    base = API.format(provider_id=item_type.provider_id)
    response = client.get(f"{base}/inventory")
    assert response.status_code == 200, response.text
    rows = response.json()["items"]
    assert [row["item_type_id"] for row in rows] == [empty_type.id, item_type.id]
    assert all(count == 0 for count in rows[0]["counts"].values())
    assert rows[1]["counts"] == {
        "normal": 3,
        "lost": 1,
        "under_repair": 1,
        "retired": 0,
        "on_loan": 2,
        "awaiting_inspection": 1,
    }
