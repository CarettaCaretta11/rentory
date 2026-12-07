"""M11: factual corrections (RETURN-INSPECT-08/09, BR-06)."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.catalog.models import Asset, AssetOperatingStatus
from app.core import storage
from app.core.time import utcnow
from app.loans.models import LoanCorrection, LoanEvent, LoanEventKind
from app.loans.state import AssetProgress, TransactionStatus
from app.notifications.models import Notification
from app.orgs.models import Role
from app.reservations.models import ReservationAsset
from tests.conftest import login
from tests.test_loans_inspection import _collect, _inspect, _op, _units
from tests.test_loans_return import _rows
from tests.test_loans_review import _join, build

PASSWORD = "test-password-123"  # what make_user() sets


@pytest.fixture
def s(db, make_user, client, tmp_path, monkeypatch):
    """TENT-001/002 handed over 2 h ago; TENT-001 collected 1 h after pickup and inspected
    normal; TENT-002 still out. The operator is logged in."""
    monkeypatch.setattr(storage.settings, "storage_root", tmp_path)
    s = build(db, make_user)
    r = s["r"]
    r.status, r.picked_up_at = TransactionStatus.ON_LOAN, utcnow() - timedelta(hours=2)
    for ra in _rows(db, r):
        ra.asset_state = AssetProgress.ON_LOAN
    db.flush()
    s["id"] = {a.asset_number: a.id for a in db.scalars(select(Asset))}
    login(client, s["operator"])
    at = r.picked_up_at + timedelta(hours=1)
    _collect(client, s, "TENT-001", collected_at=at.isoformat())
    _inspect(client, s, "TENT-001")
    s["collected_at"] = at
    return s


def _reauth(client, s, number):
    r = client.post(
        "/api/v1/auth/reauth",
        json={
            "password": PASSWORD,
            "action": "loan.correct",
            "target": f"{s['r'].id}:{s['id'][number]}",
        },
    )
    assert r.status_code == 204, r.text


def _correct(client, s, number, reauth=True, **body):
    if reauth:
        _reauth(client, s, number)
    return client.post(
        _op(s, "corrections"),
        json={"asset_id": s["id"][number], "reason": "Checked the log again", **body},
    )


def test_normal_to_damaged_keeps_the_original(client, db, s):
    res = _correct(client, s, "TENT-001", inspection_result="damaged", reason="Torn zipper")
    unit = _units(res)["TENT-001"]
    assert (unit["state"], unit["inspection_result"]) == ("inspected_damaged", "damaged")
    assert unit["inspection_reason"] == "Torn zipper"
    [c] = res.json()["corrections"]
    assert (c["field"], c["old_value"], c["new_value"]) == (
        "inspection_result",
        "normal",
        "damaged: Torn zipper",
    )
    assert (c["reason"], c["actor_name"]) == ("Torn zipper", "Op")
    asset = db.get(Asset, s["id"]["TENT-001"])
    db.refresh(asset)
    assert asset.operating_status == AssetOperatingStatus.UNDER_REPAIR
    assert res.json()["status"] == "partially_returned"  # TENT-002 is still out

    # and back again: both revisions stay, the latest first
    res = _correct(client, s, "TENT-001", inspection_result="normal", reason="It was the bag")
    assert _units(res)["TENT-001"]["state"] == "inspected_normal"
    assert _units(res)["TENT-001"]["inspection_reason"] is None
    old = [c["old_value"] for c in res.json()["corrections"]]
    assert old == ["damaged: Torn zipper", "normal"]  # the original is the oldest
    db.refresh(asset)
    assert asset.operating_status == AssetOperatingStatus.UNDER_REPAIR  # fixed in Inventory


def test_collection_time(client, db, s):
    new = s["collected_at"] + timedelta(minutes=30)
    res = _correct(client, s, "TENT-001", collected_at=new.isoformat())
    assert _units(res)["TENT-001"]["collected_at"] is not None
    [c] = res.json()["corrections"]
    assert c["field"] == "collected_at"
    ra = db.scalar(select(ReservationAsset).where(ReservationAsset.asset_id == s["id"]["TENT-001"]))
    db.refresh(ra)
    assert ra.collected_at == new


@pytest.mark.parametrize(
    "offset",
    [
        timedelta(hours=-3),  # before the pickup
        timedelta(hours=5),  # after the inspection (which was "now")
    ],
)
def test_collection_time_must_stay_in_range(client, s, offset):
    res = _correct(client, s, "TENT-001", collected_at=(s["collected_at"] + offset).isoformat())
    assert res.status_code == 422


def test_history_and_notifications(client, db, s):
    _correct(client, s, "TENT-001", inspection_result="damaged", reason="Torn zipper")
    [event] = db.scalars(
        select(LoanEvent).where(
            LoanEvent.reservation_id == s["r"].id, LoanEvent.kind == LoanEventKind.CORRECTED
        )
    ).all()
    assert "TENT-001 inspection result: normal → damaged: Torn zipper" in event.comment
    titles = db.scalars(
        select(Notification.title).where(Notification.user_id == s["applicant"].id)
    ).all()
    assert any("was corrected" in t for t in titles)
    assert not any("Torn zipper" in t for t in titles)  # no reason text in notices


def test_needs_reauth_and_a_reason(client, db, s):
    res = _correct(client, s, "TENT-001", reauth=False, inspection_result="damaged")
    assert (res.status_code, res.json()["detail"]) == (403, "reauth_required")
    _reauth(client, s, "TENT-001")
    res = client.post(
        _op(s, "corrections"),
        json={"asset_id": s["id"]["TENT-001"], "inspection_result": "damaged", "reason": "  "},
    )
    assert res.status_code == 422
    assert db.scalars(select(LoanCorrection)).all() == []


def test_exactly_one_change(client, s):
    _reauth(client, s, "TENT-001")
    both = {"inspection_result": "damaged", "collected_at": s["collected_at"].isoformat()}
    assert _correct(client, s, "TENT-001", reauth=False, **both).status_code == 422
    assert _correct(client, s, "TENT-001", reauth=False).status_code == 422
    bad = {"inspection_result": "collection_unconfirmed"}
    assert _correct(client, s, "TENT-001", reauth=False, **bad).status_code == 422


def test_nothing_to_correct_yet(client, s):
    # TENT-002 is still out: no collection time or result to correct
    assert _correct(client, s, "TENT-002", inspection_result="damaged").status_code == 409
    res = _correct(client, s, "TENT-002", collected_at=utcnow().isoformat())
    assert res.status_code == 409
    assert _correct(client, s, "TENT-001", inspection_result="normal").status_code == 409


def test_a_party_cannot_correct(client, db, make_user, s):
    insider = make_user()
    _join(db, insider, s["provider"], Role.PROVIDER_OPERATOR)
    _join(db, insider, s["club"], Role.VIEWER)  # a member of the borrowing club
    login(client, insider)
    res = _correct(client, s, "TENT-001", inspection_result="damaged")
    assert res.status_code == 403


def test_borrowers_cannot_correct(client, s):
    login(client, s["applicant"])
    res = _correct(client, s, "TENT-001", inspection_result="damaged")
    assert res.status_code == 404


def test_borrower_sees_the_corrections(client, s):
    _correct(client, s, "TENT-001", inspection_result="damaged", reason="Torn zipper")
    login(client, s["applicant"])
    view = client.get(f"/api/v1/orgs/{s['club'].id}/reservations/{s['r'].id}/return").json()
    assert [c["new_value"] for c in view["corrections"]] == ["damaged: Torn zipper"]


def test_not_to_damaged_after_the_next_borrower_got_it(client, db, make_user, s):
    """BR-06: an asset already handed to a later borrower can't be made a past damage."""
    later = build(db, make_user)  # another reservation; give it TENT-001
    lr = later["r"]
    lr.status, lr.picked_up_at = TransactionStatus.ON_LOAN, utcnow() + timedelta(minutes=1)
    now = utcnow()
    db.add(
        ReservationAsset(
            reservation_id=lr.id,
            asset_id=s["id"]["TENT-001"],
            blocked_from=now,
            blocked_until=now + timedelta(hours=3),
            asset_state=AssetProgress.ON_LOAN,
        )
    )
    db.flush()
    res = _correct(client, s, "TENT-001", inspection_result="damaged", reason="Torn zipper")
    assert res.status_code == 409
    assert "later borrower" in res.json()["detail"]
