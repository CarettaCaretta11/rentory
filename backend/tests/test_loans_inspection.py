"""M5: collection and inspection (RETURN-INSPECT-01..07, BR-RETURN-01..04, NFR-SAFETY-04)."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.catalog.models import Asset, AssetOperatingStatus
from app.core import storage
from app.core.time import utcnow
from app.loans.models import LoanEvent, LoanEventKind
from app.loans.state import AssetProgress, TransactionStatus
from app.notifications.models import Notification
from app.orgs.models import Role
from app.reservations.service import check_availability
from tests.conftest import login
from tests.test_loans_return import BOTH, PNG, _rows, _send
from tests.test_loans_review import _join, build


@pytest.fixture
def s(db, make_user, client, tmp_path, monkeypatch):
    """TENT-001/002 were handed over to the club 2 h ago; the operator is logged in."""
    monkeypatch.setattr(storage.settings, "storage_root", tmp_path)
    s = build(db, make_user)
    r = s["r"]
    r.status, r.picked_up_at = TransactionStatus.ON_LOAN, utcnow() - timedelta(hours=2)
    for ra in _rows(db, r):
        ra.asset_state = AssetProgress.ON_LOAN
    db.flush()
    s["id"] = {a.asset_number: a.id for a in db.scalars(select(Asset))}
    s["storage"] = tmp_path
    login(client, s["operator"])
    return s


def _op(s, path):
    return f"/api/v1/providers/{s['provider'].id}/reservations/{s['r'].id}/{path}"


def _collect(client, s, *numbers, **body):
    return client.post(_op(s, "collect"), json={"asset_ids": [s["id"][n] for n in numbers], **body})


def _inspect(client, s, number, result="normal", photos=(), **form):
    return client.post(
        _op(s, f"assets/{s['id'][number]}/inspect"),
        data={"result": result, **form},
        files=[("photos", (f"p{i}.png", data, "image/png")) for i, data in enumerate(photos)],
    )


def _units(res):
    assert res.status_code == 200, res.text
    return {u["asset_number"]: u for u in res.json()["units"]}


def _kinds(db, s):
    q = select(LoanEvent.kind).where(LoanEvent.reservation_id == s["r"].id).order_by(LoanEvent.id)
    return list(db.scalars(q))


def test_online_return(client, db, s):
    login(client, s["applicant"])
    assert _send(client, s, BOTH, [(BOTH, PNG)]).status_code == 201
    login(client, s["operator"])
    view = client.get(_op(s, "return")).json()
    assert [p["name"] for p in view["returners"]] == ["Applicant"]
    assert client.get(view["requests"][0]["photos"][0]["url"]).content == PNG  # operator URL

    at = (s["r"].picked_up_at + timedelta(hours=1)).isoformat()
    for _ in range(2):  # a retry changes nothing
        res = _collect(client, s, "TENT-001", collected_at=at, comment="At the desk")
        assert _units(res)["TENT-001"]["state"] == "awaiting_inspection"
    view = res.json()
    assert view["status"] == "partially_returned"
    assert _units(res)["TENT-002"]["state"] == "awaiting_online_confirmation"
    assert [a["outcome"] for a in view["requests"][0]["assets"]] == ["collected", None]

    assert _inspect(client, s, "TENT-001").json()["status"] == "partially_returned"
    assert _collect(client, s, "TENT-002").json()["status"] == "awaiting_inspection"
    # damaged needs no new photo here: the online request already has one
    res = _inspect(client, s, "TENT-002", "damaged", reason="Torn door")
    assert res.json()["status"] == "returned"  # damage doesn't stop the loan closing
    units = _units(res)
    assert (units["TENT-001"]["inspection_result"], units["TENT-002"]["state"]) == (
        "normal",
        "inspected_damaged",
    )
    assert units["TENT-002"]["inspection_reason"] == "Torn door"
    assert db.get(Asset, s["id"]["TENT-002"]).operating_status == AssetOperatingStatus.UNDER_REPAIR
    assert db.get(Asset, s["id"]["TENT-001"]).operating_status == AssetOperatingStatus.NORMAL
    K = LoanEventKind
    assert _kinds(db, s) == [K.RETURN_REQUESTED, K.COLLECTED, K.INSPECTED, K.COLLECTED, K.INSPECTED]
    told = db.scalars(
        select(Notification.event_type).where(Notification.user_id == s["applicant"].id)
    )
    assert sorted(told) == ["reservation.collected"] * 2 + ["reservation.inspected"] * 2 + [
        "reservation.return_requested"
    ]


def test_on_site_damage_needs_photos(client, db, s):  # BR-RETURN-01, RETURN-INSPECT-06
    _collect(client, s, *BOTH)
    res = _inspect(client, s, "TENT-001", "damaged", reason="Broken pole")
    assert res.status_code == 422 and "photos of the damage" in res.json()["detail"]
    res = _inspect(client, s, "TENT-001", "damaged", [PNG], reason="Broken pole")
    [photo] = _units(res)["TENT-001"]["inspection_photos"]
    assert client.get(photo["url"]).content == PNG
    assert _inspect(client, s, "TENT-002").json()["status"] == "returned"  # normal: no photos

    login(client, s["applicant"])  # the borrower sees the evidence too
    url = photo["url"].replace(f"/providers/{s['provider'].id}/", f"/orgs/{s['club'].id}/")
    assert client.get(url).content == PNG


def test_bad_photo_saves_nothing(client, db, s):
    _collect(client, s, "TENT-001")
    res = _inspect(client, s, "TENT-001", "damaged", [PNG, b"not an image"], reason="Bent")
    assert res.status_code == 422 and "Photo 2" in res.json()["detail"]
    assert list(s["storage"].iterdir()) == []
    assert db.get(Asset, s["id"]["TENT-001"]).operating_status == AssetOperatingStatus.NORMAL


def test_times(client, s):  # BR-RETURN-02
    handed = s["r"].picked_up_at
    for at in (handed - timedelta(minutes=1), utcnow() + timedelta(minutes=5)):
        assert _collect(client, s, "TENT-001", collected_at=at.isoformat()).status_code == 422
    collected = handed + timedelta(minutes=30)
    _collect(client, s, "TENT-001", collected_at=collected.isoformat())
    for at in (collected - timedelta(minutes=1), utcnow() + timedelta(minutes=5)):
        res = _inspect(client, s, "TENT-001", inspected_at=at.isoformat())
        assert res.status_code == 422
    res = _inspect(client, s, "TENT-001", inspected_at=collected.isoformat())  # same minute is fine
    assert _units(res)["TENT-001"]["state"] == "inspected_normal"


def test_inspection_rules(client, db, s):  # RETURN-INSPECT-01/07
    assert _inspect(client, s, "TENT-001").status_code == 409  # not collected yet
    _collect(client, s, "TENT-001")
    assert _inspect(client, s, "TENT-001", "collection_unconfirmed").status_code == 422
    assert _inspect(client, s, "TENT-001", "damaged", [PNG], reason=" ").status_code == 422
    _inspect(client, s, "TENT-001")
    res = _inspect(client, s, "TENT-001", "damaged", [PNG], reason="Bent")  # retry: first one wins
    assert _units(res)["TENT-001"]["state"] == "inspected_normal"
    assert db.get(Asset, s["id"]["TENT-001"]).operating_status == AssetOperatingStatus.NORMAL
    assert _kinds(db, s).count(LoanEventKind.INSPECTED) == 1
    assert list(s["storage"].iterdir()) == []


def test_reject_online_request(client, db, s):  # RETURN-INSPECT-04
    login(client, s["applicant"])
    req = _send(client, s, BOTH, [(BOTH, PNG)]).json()["requests"][0]
    login(client, s["operator"])
    url = _op(s, f"return-requests/{req['id']}/reject")
    assert client.post(url, json={"reason": " "}).status_code == 422
    for _ in range(2):  # a retry changes nothing
        res = client.post(url, json={"reason": "Nothing at the desk"})
        assert {u["state"] for u in _units(res).values()} == {"on_loan"}
    [req] = res.json()["requests"]
    assert req["rejection_reason"] == "Nothing at the desk"
    assert [a["outcome"] for a in req["assets"]] == ["rejected"] * 2
    assert _kinds(db, s) == [LoanEventKind.RETURN_REQUESTED, LoanEventKind.RETURN_REJECTED]
    login(client, s["applicant"])  # the borrower can try again
    assert _send(client, s, BOTH, [(BOTH, PNG)]).status_code == 201


def test_only_other_operators(client, db, make_user, s):  # BR-03
    _join(db, s["operator"], s["club"], Role.VIEWER)  # the operator is also in the club
    assert _collect(client, s, "TENT-001").status_code == 403
    login(client, make_user())  # not an operator of this provider
    assert client.get(_op(s, "return")).status_code == 404


def test_early_return_frees_units(client, db, s):  # BR-RETURN-04
    r = s["r"]

    def free():
        return check_availability(db, item_type_id=r.item_type_id, start=r.start_at, end=r.end_at)

    assert free() == 0
    _collect(client, s, *BOTH)
    assert free() == 0  # waiting for inspection
    _inspect(client, s, "TENT-001")
    _inspect(client, s, "TENT-002", "damaged", [PNG], reason="Torn")
    assert free() == 1  # ready from max(collection + 60 min, inspection); the damaged one is not
