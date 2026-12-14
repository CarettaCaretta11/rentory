"""M3: pickup / handover (LOAN-PICKUP-01..08, BR-LOAN-01, BR-RES-05, BR-RETURN-04, client QA #4)."""

from datetime import UTC, datetime, time, timedelta
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.catalog.models import Asset, AssetOperatingStatus
from app.loans import service
from app.loans.models import LoanEvent, LoanEventKind
from app.loans.state import AssetProgress, TransactionStatus
from app.notifications.models import Notification
from app.orgs.models import Role
from app.orgs.schemas import LendingPolicy
from app.reservations.models import Reservation, ReservationAsset
from app.reservations.service import assignment_interval
from tests.conftest import login
from tests.test_loans_review import _join, build

NOW = datetime(2026, 12, 2, 4, 0, tzinfo=UTC)  # Wednesday 13:00 KST; counter open 12:00-18:00


def _policy(s, **kw):
    return LendingPolicy(provider_id=s["provider"].id, version=0, **kw).model_dump(mode="json")


@pytest.fixture
def s(db, make_user, client, monkeypatch):
    """A confirmed reservation of TENT-001/002 whose pickup window is open at NOW, plus a free
    TENT-003. The API sees NOW as the current time."""
    s = build(db, make_user)
    r = s["r"]
    r.status = TransactionStatus.CONFIRMED
    r.start_at = NOW - timedelta(minutes=30)
    r.end_at = NOW + timedelta(days=1)
    r.pickup_deadline = r.start_at + timedelta(minutes=60)
    r.policy_snapshot = _policy(s)
    for ra in _rows(db, r):
        ra.blocked_from, ra.blocked_until = assignment_interval(r.start_at, r.end_at)
    spare = Asset(provider_id=r.provider_id, item_type_id=r.item_type_id, asset_number="TENT-003")
    db.add(spare)
    db.flush()
    s["assets"] = {a.asset_number: a for a in db.scalars(select(Asset))}
    monkeypatch.setattr("app.loans.router.utcnow", lambda: NOW)
    login(client, s["operator"])
    return s


def _rows(db, r):
    return db.scalars(select(ReservationAsset).where(ReservationAsset.reservation_id == r.id)).all()


def _url(s):
    return f"/api/v1/providers/{s['provider'].id}/reservations/{s['r'].id}/pickup"


def _ids(s, *numbers):
    return [s["assets"][n].id for n in numbers]


def _body(s, *numbers, comment=""):
    return {"recipient_id": s["applicant"].id, "asset_ids": _ids(s, *numbers), "comment": comment}


def _numbers(view, key="units"):
    return [u["asset_number"] for u in view[key]]


def _other_loan(db, s, asset, **state):
    """Another reservation that holds `asset` (on loan, returned, ...)."""
    r = s["r"]
    other = Reservation(
        **{c: getattr(r, c) for c in ("provider_id", "provider_name_snapshot", "borrower_org_id")},
        **{c: getattr(r, c) for c in ("applicant_id", "person_in_charge_id", "item_type_id")},
        number="R-OTHER",
        quantity=1,
        start_at=NOW - timedelta(days=3),
        end_at=NOW - timedelta(days=2),
        purpose="Earlier trip",
        status=TransactionStatus.ON_LOAN,
        approval_deadline=NOW - timedelta(days=4),
        pickup_deadline=NOW - timedelta(days=3),
        policy_version=0,
        policy_snapshot={},
        item_name_snapshot="Tent",
        counter_snapshot={},
        idempotency_key=uuid4().hex,
    )
    db.add(other)
    db.flush()
    db.add(
        ReservationAsset(
            reservation_id=other.id,
            asset_id=asset.id,
            blocked_from=other.start_at,
            blocked_until=other.end_at + timedelta(hours=1),
            **state,
        )
    )
    db.flush()


def test_pickup_swap_reuses_a_released_pre_pickup_hold(client, db, s):
    reservation = s["r"]
    (spare_id,) = _ids(s, "TENT-003")
    start, end = assignment_interval(reservation.start_at, reservation.end_at)
    original = ReservationAsset(
        reservation_id=reservation.id,
        asset_id=spare_id,
        blocked_from=start,
        blocked_until=end,
        released_at=NOW - timedelta(minutes=15),
    )
    db.add(original)
    db.flush()

    response = client.post(
        _url(s), json=_body(s, "TENT-001", "TENT-003", comment="Replace damaged unit")
    )
    assert response.status_code == 200, response.text
    db.refresh(original)
    assert original.released_at is None
    assert original.asset_state == AssetProgress.ON_LOAN


def test_pickup_check(client, s):
    view = client.get(_url(s)).json()
    assert view["window_error"] is None
    assert _numbers(view) == ["TENT-001", "TENT-002"]
    assert all(u["problem"] is None for u in view["units"])
    assert _numbers(view, "swap_candidates") == ["TENT-003"]
    assert [p["user_id"] for p in view["recipients"]] == [s["applicant"].id]


def test_full_handover(client, db, s):
    res = client.post(_url(s), json=_body(s, "TENT-001", "TENT-002"))
    assert res.status_code == 200, res.text
    view = res.json()
    assert view["reservation"]["status"] == "on_loan"
    assert view["reservation"]["recipient_id"] == s["applicant"].id
    assert _numbers(view) == ["TENT-001", "TENT-002"]
    r = s["r"]
    assert (r.picked_up_at, r.handed_over_by_id) == (NOW, s["operator"].id)
    assert all(ra.asset_state == AssetProgress.ON_LOAN for ra in _rows(db, r))
    [event] = db.scalars(select(LoanEvent).where(LoanEvent.reservation_id == r.id)).all()
    assert (event.kind, event.comment) == (LoanEventKind.PICKED_UP, None)
    [note] = db.scalars(select(Notification).where(Notification.user_id == s["applicant"].id))
    assert note.event_type == "reservation.picked_up" and "Return by" in note.title


def test_retry_keeps_first_result(client, db, s):
    client.post(_url(s), json=_body(s, "TENT-001", "TENT-002"))
    res = client.post(_url(s), json=_body(s, "TENT-003", comment="again"))
    assert res.status_code == 200 and _numbers(res.json()) == ["TENT-001", "TENT-002"]
    assert len(db.scalars(select(LoanEvent)).all()) == 1


def test_swap_broken_unit_with_comment(client, db, s):
    s["assets"]["TENT-002"].operating_status = AssetOperatingStatus.UNDER_REPAIR
    db.flush()
    view = client.get(_url(s)).json()
    assert view["units"][1]["problem"] == "Marked under repair"  # warning, not a block

    assert client.post(_url(s), json=_body(s, "TENT-001", "TENT-003")).status_code == 422
    res = client.post(_url(s), json=_body(s, "TENT-001", "TENT-003", comment="002 torn, gave 003"))
    assert res.status_code == 200 and _numbers(res.json()) == ["TENT-001", "TENT-003"]
    rows = {ra.asset_id: ra for ra in _rows(db, s["r"])}
    assert rows[s["assets"]["TENT-002"].id].released_at == NOW  # freed, not handed over
    assert rows[s["assets"]["TENT-003"].id].asset_state == AssetProgress.ON_LOAN


def test_hand_over_fewer(client, db, s):
    assert client.post(_url(s), json=_body(s, "TENT-001")).status_code == 422  # needs a comment
    res = client.post(_url(s), json=_body(s, "TENT-001", comment="Only one left"))
    assert res.status_code == 200 and _numbers(res.json()) == ["TENT-001"]
    assert s["r"].quantity == 2  # reserved stays 2, handed over is 1


@pytest.mark.parametrize(
    "state, problem",
    [
        ({"asset_state": AssetProgress.ON_LOAN}, "Still out on R-OTHER"),
        ({"asset_state": AssetProgress.AWAITING_INSPECTION}, "not inspected yet"),
        (  # BR-RETURN-04: ready at max(collection + 60 min, inspection) = NOW + 30 min
            {
                "asset_state": AssetProgress.INSPECTED_NORMAL,
                "collected_at": NOW - timedelta(minutes=30),
                "inspected_at": NOW - timedelta(minutes=20),
            },
            "ready at Dec 02 13:30 KST",
        ),
    ],
)
def test_unit_not_back_is_a_warning(client, db, s, state, problem):
    _other_loan(db, s, s["assets"]["TENT-001"], **state)
    assert problem in client.get(_url(s)).json()["units"][0]["problem"]
    assert client.post(_url(s), json=_body(s, "TENT-001", "TENT-002")).status_code == 422
    res = client.post(_url(s), json=_body(s, "TENT-001", "TENT-002", comment="Checked, it's here"))
    assert res.status_code == 200


@pytest.mark.parametrize(
    "now, policy, ok",
    [
        (NOW - timedelta(minutes=31), {}, False),  # before start
        (NOW + timedelta(minutes=30), {}, False),  # exactly at the pickup deadline
        (NOW + timedelta(minutes=29), {}, True),
        (NOW, {"operating_weekdays": (0, 1)}, False),  # not open on Wednesdays
        (NOW, {"closing_time": time(13, 0)}, False),  # closes at 13:00
    ],
)
def test_pickup_window(db, s, now, policy, ok):
    r = s["r"]
    r.policy_snapshot = _policy(s, **policy)
    args = (db, r, s["operator"].id, s["applicant"].id, set(_ids(s, "TENT-001", "TENT-002")), "")
    if ok:
        service.hand_over(*args, now)
        assert r.status == TransactionStatus.ON_LOAN
    else:
        with pytest.raises(HTTPException) as exc:
            service.hand_over(*args, now)
        assert exc.value.status_code == 409


def test_recipient_must_be_owner_admin_or_editor(client, db, make_user, s):
    viewer = make_user()
    _join(db, viewer, s["club"], Role.VIEWER)
    for user in (viewer, make_user()):
        body = _body(s, "TENT-001", "TENT-002") | {"recipient_id": user.id}
        assert client.post(_url(s), json=body).status_code == 422


def test_hard_errors(client, db, s):
    assert client.post(_url(s), json=_body(s)).status_code == 422  # zero units
    s["assets"]["TENT-003"].operating_status = AssetOperatingStatus.LOST
    db.flush()
    res = client.post(_url(s), json=_body(s, "TENT-001", "TENT-003", comment="swap"))
    assert res.status_code == 409  # can't swap in a unit that isn't free
    _join(db, s["operator"], s["club"], Role.VIEWER)
    res = client.post(_url(s), json=_body(s, "TENT-001", "TENT-002"))
    assert res.status_code == 403 and "BR-03" in res.json()["detail"]  # operator is a party
