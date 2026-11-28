"""M2: operators approve / reject pending reservations (RES-REQUEST-06/07/11, BR-03, BR-RES-05)."""

from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.catalog.models import Asset, Category, ItemType, LendingTarget
from app.core.time import utcnow
from app.loans import service
from app.loans.models import LoanEvent, LoanEventKind
from app.loans.state import TransactionStatus
from app.notifications.models import Notification
from app.orgs.models import Membership, Organization, OrgKind, OrgStatus, Role
from app.reservations.models import Reservation, ReservationAsset
from tests.conftest import login


def _org(db, kind, name):
    org = Organization(kind=kind, name=name, status=OrgStatus.ACTIVE, is_public=True)
    db.add(org)
    db.flush()
    return org


def _join(db, user, org, role):
    db.add(Membership(user_id=user.id, organization_id=org.id, role=role))
    db.flush()


@pytest.fixture
def setup(db, make_user):
    return build(db, make_user)


def build(db, make_user):
    """A provider with 2 tents, a club, an operator and a pending reservation of both tents.
    The M3 pickup tests reuse it."""
    provider = _org(db, OrgKind.PROVIDER, "Clubs Union")
    club = _org(db, OrgKind.GROUP, "Hiking Club")
    operator, applicant = make_user(name="Op"), make_user(name="Applicant")
    _join(db, operator, provider, Role.PROVIDER_OPERATOR)
    _join(db, applicant, club, Role.EDITOR)

    category = Category(provider_id=provider.id, name="Outdoor")
    db.add(category)
    db.flush()
    tent = ItemType(
        provider_id=provider.id,
        category_id=category.id,
        name="Tent",
        description="A tent.",
        lending_target=LendingTarget.BOTH,
    )
    db.add(tent)
    db.flush()
    assets = [
        Asset(provider_id=provider.id, item_type_id=tent.id, asset_number=f"TENT-00{i}")
        for i in (1, 2)
    ]
    db.add_all(assets)
    db.flush()

    start = utcnow().replace(microsecond=0) + timedelta(days=2)
    r = Reservation(
        number=f"R-2026-{uuid4().hex[:6]}",
        provider_id=provider.id,
        provider_name_snapshot=provider.name,
        borrower_org_id=club.id,
        applicant_id=applicant.id,
        person_in_charge_id=applicant.id,
        item_type_id=tent.id,
        quantity=2,
        start_at=start,
        end_at=start + timedelta(hours=3),
        purpose="Weekend trip",
        approval_deadline=utcnow() + timedelta(hours=24),
        pickup_deadline=start + timedelta(hours=1),
        policy_version=0,
        policy_snapshot={},
        item_name_snapshot="Tent",
        counter_snapshot={},
        idempotency_key=uuid4().hex,
    )
    db.add(r)
    db.flush()
    db.add_all(
        ReservationAsset(
            reservation_id=r.id,
            asset_id=a.id,
            blocked_from=r.start_at,
            blocked_until=r.end_at + timedelta(minutes=60),
        )
        for a in assets
    )
    db.flush()
    return dict(provider=provider, club=club, operator=operator, applicant=applicant, r=r)


def _url(s, action=""):
    base = f"/api/v1/providers/{s['provider'].id}/reservations"
    return f"{base}/{s['r'].id}/{action}" if action else base


def _events(db, r):
    return db.scalars(select(LoanEvent).where(LoanEvent.reservation_id == r.id)).all()


def _notes(db, user):
    return db.scalars(select(Notification).where(Notification.user_id == user.id)).all()


def test_review_queue_lists_pending(client, setup):
    login(client, setup["operator"])
    rows = client.get(_url(setup), params={"status": "pending_approval"}).json()
    assert [row["id"] for row in rows] == [setup["r"].id]
    assert client.get(_url(setup), params={"status": "confirmed"}).json() == []


def test_approve(client, db, setup):
    login(client, setup["operator"])
    res = client.post(_url(setup, "approve"))
    assert res.status_code == 200 and res.json()["status"] == "confirmed"
    [event] = _events(db, setup["r"])
    assert (event.kind, event.actor_id) == (LoanEventKind.APPROVED, setup["operator"].id)
    assert [n.event_type for n in _notes(db, setup["applicant"])] == ["reservation.approved"]


def test_approve_twice_keeps_first_result(client, db, setup):
    login(client, setup["operator"])
    client.post(_url(setup, "approve"))
    assert client.post(_url(setup, "approve")).status_code == 200
    assert len(_events(db, setup["r"])) == 1
    assert len(_notes(db, setup["applicant"])) == 1


def test_reject_releases_assets_and_records_reason(client, db, setup):
    login(client, setup["operator"])
    res = client.post(_url(setup, "reject"), json={"reason": "  No tents that week  "})
    assert res.status_code == 200 and res.json()["status"] == "rejected"
    rows = db.scalars(
        select(ReservationAsset).where(ReservationAsset.reservation_id == setup["r"].id)
    ).all()
    assert all(row.released_at is not None for row in rows)
    [event] = _events(db, setup["r"])
    assert (event.kind, event.comment) == (LoanEventKind.REJECTED, "No tents that week")
    [note] = _notes(db, setup["applicant"])
    assert "No tents" not in note.title  # titles go out by email (BR-MAIL-01)


@pytest.mark.parametrize("reason", ["", "   ", "x" * 501])
def test_reject_reason_must_be_1_to_500_chars(client, setup, reason):
    login(client, setup["operator"])
    assert client.post(_url(setup, "reject"), json={"reason": reason}).status_code == 422


def test_cannot_approve_after_rejection(client, setup):
    login(client, setup["operator"])
    client.post(_url(setup, "reject"), json={"reason": "No"})
    assert client.post(_url(setup, "approve")).status_code == 409


def test_deadline_edge(db, setup):  # RES-STATE-04: exactly at the deadline it has expired
    r, op = setup["r"], setup["operator"]
    with pytest.raises(HTTPException) as exc:
        service.approve(db, r, op.id, now=r.approval_deadline)
    assert exc.value.status_code == 409
    service.approve(db, r, op.id, now=r.approval_deadline - timedelta(seconds=1))
    assert r.status == TransactionStatus.CONFIRMED


def test_past_deadline_rejected_even_before_expiry_job(client, db, setup):
    setup["r"].approval_deadline = utcnow() - timedelta(minutes=1)
    db.flush()
    login(client, setup["operator"])
    assert client.post(_url(setup, "approve")).status_code == 409
    assert client.post(_url(setup, "reject"), json={"reason": "late"}).status_code == 409


@pytest.mark.parametrize("party", ["club_member", "applicant"])
def test_operator_who_is_a_party_is_blocked(client, db, make_user, setup, party):  # BR-03
    if party == "club_member":
        op = setup["operator"]
        _join(db, op, setup["club"], Role.VIEWER)
    else:
        op = setup["applicant"]
        _join(db, op, setup["provider"], Role.PROVIDER_OPERATOR)
    login(client, op)
    res = client.post(_url(setup, "approve"))
    assert res.status_code == 403 and "BR-03" in res.json()["detail"]
    assert setup["r"].status == TransactionStatus.PENDING_APPROVAL


def test_outsiders_get_404(client, db, make_user, setup):
    login(client, make_user())  # not an operator of this provider
    assert client.post(_url(setup, "approve")).status_code == 404

    other = _org(db, OrgKind.PROVIDER, "Other Provider")
    op = make_user()
    _join(db, op, other, Role.PROVIDER_OPERATOR)
    login(client, op)  # operator, but of another provider
    url = f"/api/v1/providers/{other.id}/reservations/{setup['r'].id}/approve"
    assert client.post(url).status_code == 404


def test_record_event_for_cancel(db, setup):  # the helper Lull's cancel uses
    service.record_event(
        db, setup["r"].id, LoanEventKind.CANCELLED, setup["applicant"].id, "Trip called off"
    )
    db.flush()
    [event] = _events(db, setup["r"])
    assert (event.kind, event.comment) == (LoanEventKind.CANCELLED, "Trip called off")
