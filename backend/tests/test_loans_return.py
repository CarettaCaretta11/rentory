"""M4: online return request with photos (RETURN-REQUEST-01..07, BR-RETURN-01/02, BR-LOAN-03)."""

import json

import pytest
from sqlalchemy import select

from app.catalog.models import Asset
from app.core import storage
from app.core.time import utcnow
from app.loans.models import LoanEvent, LoanEventKind, ReturnOutcome, ReturnRequest
from app.loans.state import AssetProgress, TransactionStatus
from app.orgs.models import OrgKind, Role
from app.reservations.models import ReservationAsset
from tests.conftest import login
from tests.test_loans_review import _join, _org, build
from tests.test_storage import _image


@pytest.fixture
def s(db, make_user, client, tmp_path, monkeypatch):
    """TENT-001/002 are on loan to the club; the applicant (an Editor) is logged in."""
    monkeypatch.setattr(storage.settings, "storage_root", tmp_path)
    s = build(db, make_user)
    r = s["r"]
    r.status, r.picked_up_at = TransactionStatus.ON_LOAN, utcnow()
    for ra in _rows(db, r):
        ra.asset_state = AssetProgress.ON_LOAN
    db.flush()
    s["id"] = {a.asset_number: a.id for a in db.scalars(select(Asset))}
    s["storage"] = tmp_path
    login(client, s["applicant"])
    return s


def _rows(db, r):
    return db.scalars(select(ReservationAsset).where(ReservationAsset.reservation_id == r.id))


def _states(db, s):
    return {ra.asset_id: ra.asset_state for ra in _rows(db, s["r"])}


def _base(s):
    return f"/api/v1/orgs/{s['club'].id}/reservations/{s['r'].id}"


def _send(client, s, numbers, photos, description=""):
    """`photos` is one tuple of asset numbers per photo; a photo given as bytes is sent as is."""
    links = [[s["id"][n] for n in shows] for shows, _ in photos]
    return client.post(
        f"{_base(s)}/return-requests",
        data={
            "asset_ids": [s["id"][n] for n in numbers],
            "photo_assets": json.dumps(links),
            "description": description,
        },
        files=[("photos", (f"p{i}.png", data, "image/png")) for i, (_, data) in enumerate(photos)],
    )


PNG = _image()
BOTH = ("TENT-001", "TENT-002")


def test_request_with_photos(client, db, s):
    res = _send(client, s, BOTH, [(BOTH, PNG), (("TENT-002",), PNG)], "  Left at the door  ")
    assert res.status_code == 201, res.text
    view = res.json()
    assert [u["state"] for u in view["units"]] == ["awaiting_online_confirmation"] * 2
    assert view["status"] == "on_loan"  # photos are not collection (BR-RETURN-02)
    [req] = view["requests"]
    assert req["description"] == "Left at the door"
    both = sorted(s["id"][n] for n in BOTH)
    assert [p["asset_ids"] for p in req["photos"]] == [both, [s["id"]["TENT-002"]]]
    assert len(list(s["storage"].iterdir())) == 2
    [event] = db.scalars(select(LoanEvent).where(LoanEvent.reservation_id == s["r"].id))
    assert (event.kind, event.actor_id) == (LoanEventKind.RETURN_REQUESTED, s["applicant"].id)

    photo = client.get(req["photos"][0]["url"])
    assert photo.status_code == 200 and photo.content == PNG
    assert photo.headers["cache-control"] == "private, no-store"
    login(client, s["operator"])
    operator_url = (
        f"/api/v1/providers/{s['provider'].id}/reservations/{s['r'].id}"
        f"/return-photos/{req['photos'][0]['id']}"
    )
    assert client.get(operator_url).content == PNG


@pytest.mark.parametrize(
    "photos, error",
    [
        ([(("TENT-001",), PNG)], "No photo shows TENT-002"),  # BR-RETURN-01
        ([(BOTH, PNG)] * 6, "Add 1 to 5 photos"),
        ([(BOTH, PNG), ((), PNG)], "Link each photo"),  # a photo that shows nothing
        ([(BOTH, PNG), (BOTH, b"not an image")], "Photo 2: Upload a JPEG, PNG, or WebP image."),
    ],
)
def test_bad_request_saves_nothing(client, db, s, photos, error):  # RETURN-REQUEST-04
    res = _send(client, s, BOTH, photos)
    assert res.status_code == 422 and error in res.json()["detail"]
    assert list(s["storage"].iterdir()) == []  # photo 1 was stored, then deleted again
    assert db.scalars(select(ReturnRequest)).all() == []
    assert set(_states(db, s).values()) == {AssetProgress.ON_LOAN}


def test_one_open_request_per_asset(client, db, s):  # BR-RETURN-02, return some of them
    assert _send(client, s, ["TENT-001"], [(("TENT-001",), PNG)]).status_code == 201
    res = _send(client, s, ["TENT-001"], [(("TENT-001",), PNG)])
    assert res.status_code == 409 and "TENT-001 already has an open" in res.json()["detail"]
    assert _send(client, s, ["TENT-002"], [(("TENT-002",), PNG)]).status_code == 201


def test_cancel(client, db, make_user, s):  # RETURN-REQUEST-05
    req = _send(client, s, BOTH, [(BOTH, PNG)]).json()["requests"][0]
    url = f"{_base(s)}/return-requests/{req['id']}/cancel"

    editor = make_user()
    _join(db, editor, s["club"], Role.EDITOR)
    login(client, editor)
    res = client.post(url, json={"asset_ids": [s["id"]["TENT-001"]]})
    assert res.status_code == 403  # only the requester

    login(client, s["applicant"])
    for _ in range(2):  # a retry changes nothing
        res = client.post(url, json={"asset_ids": [s["id"]["TENT-001"]]})
        assert res.status_code == 200, res.text
    [kept] = res.json()["requests"]  # the request stays as history
    assert [a["outcome"] for a in kept["assets"]] == [ReturnOutcome.CANCELLED, None]
    assert _states(db, s) == {
        s["id"]["TENT-001"]: AssetProgress.ON_LOAN,
        s["id"]["TENT-002"]: AssetProgress.AWAITING_ONLINE_CONFIRMATION,
    }
    kinds = db.scalars(select(LoanEvent.kind).where(LoanEvent.reservation_id == s["r"].id))
    assert list(kinds) == [LoanEventKind.RETURN_REQUESTED, LoanEventKind.RETURN_CANCELLED]
    assert _send(client, s, ["TENT-001"], [(("TENT-001",), PNG)]).status_code == 201


def test_only_uncollected_assets_of_a_loan(client, db, s):  # RETURN-REQUEST-01
    for ra in _rows(db, s["r"]):
        if ra.asset_id == s["id"]["TENT-001"]:
            ra.asset_state = AssetProgress.AWAITING_INSPECTION
    db.flush()
    res = _send(client, s, ["TENT-001"], [(("TENT-001",), PNG)])
    assert res.status_code == 409 and "already returned" in res.json()["detail"]

    r = s["r"]
    spare = Asset(provider_id=r.provider_id, item_type_id=r.item_type_id, asset_number="X")
    db.add(spare)
    db.flush()
    s["id"]["X"] = spare.id
    assert _send(client, s, ["X"], [(("X",), PNG)]).status_code == 422  # not on this loan

    s["r"].status = TransactionStatus.CONFIRMED  # not picked up yet
    db.flush()
    assert _send(client, s, ["TENT-002"], [(("TENT-002",), PNG)]).status_code == 409


def test_who_can_request_and_see_photos(client, db, make_user, s):  # BR-RETURN-02, BR-LOAN-03
    req = _send(client, s, BOTH, [(BOTH, PNG)]).json()["requests"][0]
    photo_url = req["photos"][0]["url"]

    viewer = make_user()
    _join(db, viewer, s["club"], Role.VIEWER)
    login(client, viewer)
    assert client.get(photo_url).status_code == 403
    assert client.get(f"{_base(s)}/return").status_code == 403

    login(client, make_user())  # not in the club
    assert client.get(photo_url).status_code == 404

    other_club = _org(db, OrgKind.GROUP, "Chess Club")
    _join(db, s["applicant"], other_club, Role.EDITOR)
    login(client, s["applicant"])  # editor of another org asking through that org
    url = photo_url.replace(f"/orgs/{s['club'].id}/", f"/orgs/{other_club.id}/")
    assert client.get(url).status_code == 404

    stranger_provider = _org(db, OrgKind.PROVIDER, "Other Provider")
    op = make_user()
    _join(db, op, stranger_provider, Role.PROVIDER_OPERATOR)
    login(client, op)
    url = (
        f"/api/v1/providers/{stranger_provider.id}/reservations/{s['r'].id}"
        f"/return-photos/{req['photos'][0]['id']}"
    )
    assert client.get(url).status_code == 404
