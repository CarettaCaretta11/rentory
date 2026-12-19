"""Demo data for testers (app/demo_data.py): extra roles, a second provider and club, and one
reservation per stage that the real flows can continue from."""

from datetime import datetime

import pytest
from sqlalchemy import func, select

from app import demo_data, demo_photos, seed
from app.auth.models import User
from app.catalog import photo_service
from app.catalog.models import ItemType, ItemTypePhoto, ItemTypeTag, LendingTarget
from app.core import storage
from app.core.config import settings
from app.core.time import KST, UTC
from app.loans import router as loans_router
from app.loans import service as loans_service
from app.loans.state import AssetProgress, TransactionStatus
from app.orgs.models import Membership, Organization, Role
from app.reservations import service as reservation_service
from app.reservations.models import Reservation, ReservationAsset
from tests.conftest import login

# A Wednesday 13:00 KST: the counter is open, so the ready-for-pickup one can be handed over
WEDNESDAY = datetime(2026, 12, 9, 13, 0, tzinfo=KST)


@pytest.fixture
def seeded(db, monkeypatch):
    """Seed as if it were Wednesday 13:00 KST, and keep the clock there for the loan flows."""
    monkeypatch.setattr(seed, "DEV_PASSWORD", "test-password-123")  # what login() sends
    for module in (demo_data, loans_router, loans_service, reservation_service):
        if hasattr(module, "utcnow"):
            monkeypatch.setattr(module, "utcnow", lambda: WEDNESDAY.astimezone(UTC))
    seed.seed_core(db)
    db.flush()
    seed.seed_catalog(db)
    seed.seed_counter(db)
    db.flush()
    demo_data.seed_extras(db)
    return demo_data.seed_scenarios(db)


def demo(db):
    return {
        r.purpose.split(":")[0].removeprefix("[Demo] "): r
        for r in db.scalars(select(Reservation).where(Reservation.purpose.startswith("[Demo]")))
    }


def test_extras(db, seeded):
    sports = db.scalar(select(Organization).where(Organization.name == "KAIST Sports Center"))
    assert sports.is_public
    targets = set(
        db.scalars(select(ItemType.lending_target).where(ItemType.provider_id == sports.id))
    )
    assert targets == set(LendingTarget)  # every lending target is represented
    assert db.scalar(select(func.count()).select_from(ItemTypeTag)) >= 4
    roles = dict(
        db.execute(
            select(User.email, Membership.role)
            .join(Membership, Membership.user_id == User.id)
            .join(Organization, Organization.id == Membership.organization_id)
            .where(Organization.kind != "personal")
        ).all()
    )
    assert roles["carol@kaist.ac.kr"] == Role.EDITOR
    assert roles["dave@kaist.ac.kr"] == Role.OWNER
    assert roles["sports.op1@kaist.ac.kr"] == Role.PROVIDER_ADMIN
    assert roles["sports.op2@kaist.ac.kr"] == Role.PROVIDER_OPERATOR


def test_one_reservation_per_stage(db, seeded):
    got = {name: r.status for name, r in demo(db).items()}
    assert got == {
        "Pending approval": TransactionStatus.PENDING_APPROVAL,
        "Pending approval at the Sports Center": TransactionStatus.PENDING_APPROVAL,
        "Ready for pickup": TransactionStatus.CONFIRMED,
        "On loan": TransactionStatus.ON_LOAN,
        "Partly returned": TransactionStatus.PARTIALLY_RETURNED,
        "Overdue": TransactionStatus.ON_LOAN,
    }
    partly = demo(db)["Partly returned"]
    states = sorted(
        db.scalars(
            select(ReservationAsset.asset_state).where(ReservationAsset.reservation_id == partly.id)
        )
    )
    assert states == sorted([AssetProgress.INSPECTED_NORMAL, AssetProgress.ON_LOAN])


def test_idempotent_until_all_are_finished(db, seeded):
    demo_data.seed_extras(db)
    assert "none added" in demo_data.seed_scenarios(db)
    assert len(demo(db)) == 6
    assert db.scalar(select(func.count()).where(User.email == "carol@kaist.ac.kr")) == 1

    for r in demo(db).values():
        r.status = TransactionStatus.RETURNED
        db.execute(
            ReservationAsset.__table__.update()
            .where(ReservationAsset.reservation_id == r.id)
            .values(
                released_at=WEDNESDAY,
                collected_at=WEDNESDAY,
                asset_state=AssetProgress.INSPECTED_NORMAL,
            )
        )
    db.flush()
    assert demo_data.seed_scenarios(db).startswith("Added")
    # A new set: the back-dated ones skip a unit that came back after their start (re-lending
    # buffer), so with only two speakers "Partly returned" may be left out of the second set.
    total = db.scalar(select(func.count()).where(Reservation.purpose.startswith("[Demo]")))
    assert total >= 11


def test_the_real_flows_continue_from_the_demo_data(client, db, seeded):
    rs = demo(db)
    clubs = db.scalar(select(Organization).where(Organization.name == "KAIST Clubs Union"))
    op = db.scalar(select(User).where(User.email == "clubs.op2@kaist.ac.kr"))
    alice = db.scalar(select(User).where(User.email == "alice@kaist.ac.kr"))
    # the clock is held at Wednesday 13:00 KST by the `seeded` fixture
    login(client, op)
    base = f"/api/v1/providers/{clubs.id}/reservations"
    assert client.post(f"{base}/{rs['Pending approval'].id}/approve").status_code == 200

    ready = rs["Ready for pickup"]
    units = list(
        db.scalars(
            select(ReservationAsset.asset_id).where(ReservationAsset.reservation_id == ready.id)
        )
    )
    res = client.post(
        f"{base}/{ready.id}/pickup", json={"recipient_id": alice.id, "asset_ids": units}
    )
    assert res.status_code == 200, res.text

    partly = rs["Partly returned"]
    view = client.get(f"{base}/{partly.id}/return").json()
    out = [u for u in view["units"] if u["state"] == "on_loan"]
    res = client.post(
        f"{base}/{partly.id}/collect",
        json={"asset_ids": [out[0]["asset_id"]], "returned_by_id": alice.id},
    )
    assert res.status_code == 200, res.text


def test_demo_photo_seed_restores_existing_refs(db, seeded, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage_root", tmp_path / "media")
    demo_photos.seed(db)
    rows = db.scalars(select(ItemTypePhoto).order_by(ItemTypePhoto.id)).all()
    original = [(p.id, p.file_ref, p.is_representative) for p in rows]
    assert len(original) == 7
    assert sum(cover for _, _, cover in original) == 5
    tent = db.scalar(select(ItemType).where(ItemType.name == "Camping tent"))
    tent_photos = photo_service.list_photos(db, tent.provider_id, tent.id)
    assert [(p.sort_order, p.is_representative) for p in tent_photos] == [
        (0, False),
        (1, True),
    ]
    speaker = db.scalar(select(ItemType).where(ItemType.name == "Bluetooth speaker"))
    speaker_photos = photo_service.list_photos(db, speaker.provider_id, speaker.id)
    assert [(p.sort_order, p.is_representative) for p in speaker_photos] == [
        (0, False),
        (1, True),
    ]
    empty_items = db.scalars(
        select(ItemType).where(ItemType.name.in_(("Folding table", "Team bibs (set of 10)")))
    ).all()
    assert len(empty_items) == 2
    assert all(not photo_service.list_photos(db, item.provider_id, item.id) for item in empty_items)
    for _, ref, _ in original:
        with storage.open(ref) as photo:
            assert photo.media_type in {"image/jpeg", "image/png", "image/webp"}
        storage.delete(ref)
    assert not list(settings.storage_root.iterdir())

    demo_photos.seed(db)
    demo_photos.seed(db)
    assert [
        (p.id, p.file_ref, p.is_representative)
        for p in db.scalars(select(ItemTypePhoto).order_by(ItemTypePhoto.id))
    ] == original
    assert {p.name for p in settings.storage_root.iterdir()} == {ref for _, ref, _ in original}


def test_demo_photo_seed_preserves_staff_covers(db, seeded, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage_root", tmp_path / "media")
    chair = db.scalar(select(ItemType).where(ItemType.name == "Folding chair"))
    with (demo_photos.ASSETS / "folding-chair.jpg").open("rb") as source:
        staff_chair = photo_service.upload_photo(db, chair.provider_id, chair.id, source)
    demo_photos.seed(db)

    badminton = db.scalar(select(ItemType).where(ItemType.name == "Badminton set"))
    bundled = photo_service.list_photos(db, badminton.provider_id, badminton.id)[0]
    with (demo_photos.ASSETS / "badminton-set.jpg").open("rb") as source:
        staff_badminton = photo_service.upload_photo(
            db, badminton.provider_id, badminton.id, source
        )
    photo_service.select_representative(db, badminton.provider_id, badminton.id, staff_badminton.id)
    storage.delete(bundled.file_ref)

    demo_photos.seed(db)
    chair_photos = photo_service.list_photos(db, chair.provider_id, chair.id)
    badminton_photos = photo_service.list_photos(db, badminton.provider_id, badminton.id)
    assert [p.id for p in chair_photos if p.is_representative] == [staff_chair.id]
    assert len(chair_photos) == 1
    assert [p.id for p in badminton_photos if p.is_representative] == [staff_badminton.id]
    assert len(badminton_photos) == 2
    for photo in [staff_chair, staff_badminton, bundled]:
        with storage.open(photo.file_ref) as stored:
            assert stored.size > 0
