"""Demo data for testers (app/demo_data.py): extra roles, a second provider and club, and one
reservation per stage that the real flows can continue from."""

from datetime import datetime

import pytest
from sqlalchemy import func, select

from app import demo_data, seed
from app.auth.models import User
from app.catalog.models import ItemType, ItemTypeTag, LendingTarget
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
