"""M9: loan extension (LOAN-EXTEND-01..07, BR-LOAN-02, BR-RES-06)."""

from datetime import datetime, time, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.time import KST, to_kst, utcnow
from app.loans import jobs
from app.loans.models import ExtensionRequest, LoanEvent
from app.loans.state import AssetProgress, TransactionStatus
from app.notifications.models import Notification
from app.orgs.models import Membership, Role
from app.orgs.schemas import LendingPolicy
from app.reservations.models import Reservation, ReservationAsset
from tests import test_loans_return as m4
from tests.conftest import login
from tests.test_loans_return import BOTH, PNG, _rows, _send
from tests.test_loans_review import _join

s = m4.s  # the M4 fixture: TENT-001/002 on loan to the club, the applicant (Editor) logged in
H = timedelta(hours=1)
OPEN_ALL_DAY = dict(
    operating_weekdays=tuple(range(7)), opening_time=time(0), closing_time=time(23, 30)
)


@pytest.fixture
def x(db, s):
    """The loan started 2 h ago (KST half hours) and is due back in 2 h; the counter is open
    every half hour of every day."""
    r = s["r"]
    k = to_kst(utcnow())
    r.start_at = datetime(k.year, k.month, k.day, k.hour, 0, tzinfo=KST) - 2 * H
    r.end_at = r.start_at + 4 * H
    r.picked_up_at = r.start_at
    _policy(r, **OPEN_ALL_DAY)
    for ra in _rows(db, r):
        ra.blocked_from, ra.blocked_until = r.start_at, r.end_at + H
    db.flush()
    return s


def _policy(r, **kw):
    r.policy_snapshot = LendingPolicy(provider_id=r.provider_id, version=0, **kw).model_dump(
        mode="json"
    )


def _mine(s, action=""):
    return f"/api/v1/orgs/{s['club'].id}/reservations/{s['r'].id}/{action}"


def _ops(s, action):
    return f"/api/v1/providers/{s['provider'].id}/reservations/{s['r'].id}/{action}"


def _ask(client, s, new_end):
    return client.post(_mine(s, "extension-requests"), json={"new_end_at": new_end.isoformat()})


def _decide(client, s, xid, action, **body):
    login(client, s["operator"])
    res = client.post(_ops(s, f"extension-requests/{xid}/{action}"), json=body or None)
    login(client, s["applicant"])
    return res


def _events(db, s):
    q = select(LoanEvent.kind).where(LoanEvent.reservation_id == s["r"].id).order_by(LoanEvent.id)
    return [k for k in db.scalars(q) if k.startswith("extension")]


def _member(db, s, user):
    """`user`'s membership in the club (everyone also has a personal org)."""
    q = select(Membership).where(
        Membership.user_id == user.id, Membership.organization_id == s["club"].id
    )
    return db.scalar(q)


def _told(db, s):
    q = select(Notification.title).where(Notification.event_key.like("extension:%"))
    return list(db.scalars(q.order_by(Notification.id)))


def test_request_then_approve(client, db, x):
    r = x["r"]
    old, new = r.end_at, r.end_at + 24 * H
    view = client.get(_mine(x, "extension")).json()
    assert view["why_not"] is None
    assert datetime.fromisoformat(view["latest_end_at"]) == old + 168 * H  # BR-LOAN-02 default

    res = _ask(client, x, new)
    assert res.status_code == 201, res.text
    assert res.json()["why_not"] == "An extension request is already waiting for the operator"
    assert _ask(client, x, new).status_code == 409  # one pending at most
    db.refresh(r)
    assert r.end_at == old  # a request alone changes nothing (LOAN-EXTEND-05)

    [req] = res.json()["requests"]
    assert _decide(client, x, req["id"], "approve").status_code == 200
    assert _decide(client, x, req["id"], "approve").status_code == 200  # a retry is fine
    db.refresh(r)
    assert r.end_at == new
    assert {ra.blocked_until for ra in _rows(db, r)} == {new + H}  # units held longer
    assert _events(db, x) == ["extension_requested", "extension_approved"]
    assert _told(db, x) == [
        f"{r.number}: extension approved. Return by {_kst(new)} (was {_kst(old)})"
    ]

    res = _ask(client, x, new + H)
    assert res.status_code == 409 and "already extended once" in res.text


def _kst(dt):
    return f"{to_kst(dt):%b %d %H:%M} KST"


def test_period_rules(client, db, x):  # LOAN-EXTEND-02
    r = x["r"]
    end = r.end_at
    for new_end, message in [
        (end, "after the current deadline"),
        (end + 169 * H, "The latest you can ask for"),
        (end + timedelta(minutes=45), "hour or half hour"),
    ]:
        res = _ask(client, x, new_end)
        assert res.status_code == 422 and message in res.text, res.text

    _policy(
        r, **{**OPEN_ALL_DAY, "operating_weekdays": ((to_kst(end + 24 * H).weekday() + 1) % 7,)}
    )
    db.flush()
    assert "closed that day" in _ask(client, x, end + 24 * H).text
    _policy(r, operating_weekdays=tuple(range(7)), opening_time=time(0), closing_time=time(0, 30))
    db.flush()
    late = datetime.combine(to_kst(end).date() + timedelta(days=1), time(12), KST)
    assert "when the counter is open, 00:00-00:30" in _ask(client, x, late).text

    r.start_at = end - 335 * H  # total period: at most 336 h after the start
    db.flush()
    assert "The latest you can ask for" in _ask(client, x, end + 2 * H).text


def test_not_extendable(client, db, x):  # BR-LOAN-02, LOAN-EXTEND-01
    r = x["r"]
    assert _send(client, x, BOTH[:1], [(BOTH[:1], PNG)]).status_code == 201
    res = _ask(client, x, r.end_at + H)
    assert res.status_code == 409 and "online return request" in res.text

    for ra in _rows(db, r):
        ra.asset_state = AssetProgress.AWAITING_INSPECTION
    db.flush()
    assert "waiting for inspection" in _ask(client, x, r.end_at + H).text

    for ra in _rows(db, r):
        ra.asset_state = AssetProgress.INSPECTED_NORMAL
    r.status = TransactionStatus.RETURNED
    db.flush()
    assert "items still out" in _ask(client, x, r.end_at + H).text

    _member(db, x, x["applicant"]).role = Role.VIEWER
    db.flush()
    assert _ask(client, x, r.end_at + H).status_code == 403  # edit permission needed


def test_approval_rechecks(client, db, x):  # LOAN-EXTEND-06, BR-RES-06
    r = x["r"]
    new = r.end_at + 4 * H
    xid = _ask(client, x, new).json()["requests"][0]["id"]

    # TENT-001 is booked from 2 h after the current deadline: inside the extra time
    other = _book(db, x, "TENT-001", r.end_at + 2 * H)
    res = _decide(client, x, xid, "approve")
    assert res.status_code == 409 and "TENT-001 is booked" in res.text
    other.status = TransactionStatus.CANCELLED  # their booking goes away
    db.flush()

    member = _member(db, x, x["applicant"])
    member.role = Role.VIEWER
    db.flush()
    assert "no longer an Owner, Admin or Editor" in _decide(client, x, xid, "approve").text
    member.role = Role.EDITOR

    party = x["operator"]
    _join(db, party, x["club"], Role.VIEWER)
    assert _decide(client, x, xid, "approve").status_code == 403  # BR-03
    db.delete(_member(db, x, party))
    db.flush()

    assert _decide(client, x, xid, "approve").status_code == 200
    db.refresh(r)
    assert r.end_at == new


def _book(db, s, number, start):
    """Someone else's confirmed reservation holding one unit from `start`."""
    r = s["r"]
    other = Reservation(
        number=f"R-2026-{uuid4().hex[:6]}",
        provider_id=r.provider_id,
        provider_name_snapshot=r.provider_name_snapshot,
        borrower_org_id=r.borrower_org_id,
        applicant_id=r.applicant_id,
        person_in_charge_id=r.applicant_id,
        item_type_id=r.item_type_id,
        quantity=1,
        start_at=start,
        end_at=start + H,
        purpose="Another trip",
        status=TransactionStatus.CONFIRMED,
        approval_deadline=start,
        pickup_deadline=start + H,
        policy_version=0,
        policy_snapshot=r.policy_snapshot,
        item_name_snapshot="Tent",
        counter_snapshot={},
        idempotency_key=uuid4().hex,
    )
    db.add(other)
    db.flush()
    db.add(
        ReservationAsset(
            reservation_id=other.id,
            asset_id=s["id"][number],
            blocked_from=start,
            blocked_until=start + 2 * H,
        )
    )
    db.flush()
    return other


def test_reject_cancel_expire(client, db, x):  # rejection, cancellation, expiry don't count
    r = x["r"]
    end = r.end_at
    xid = _ask(client, x, end + H).json()["requests"][0]["id"]
    assert _decide(client, x, xid, "reject", reason="We need it back").status_code == 200
    req = db.get(ExtensionRequest, xid)
    assert (req.status, req.rejection_reason) == ("rejected", "We need it back")
    assert _decide(client, x, xid, "approve").status_code == 409  # already rejected

    xid = _ask(client, x, end + H).json()["requests"][0]["id"]
    assert client.post(_mine(x, f"extension-requests/{xid}/cancel")).status_code == 200

    xid = _ask(client, x, end + H).json()["requests"][0]["id"]
    login(client, x["operator"])
    [task] = client.get(f"/api/v1/providers/{x['provider'].id}/tasks").json()["extensions"]
    assert (task["reservation_id"], task["units"]) == (r.id, 2)
    login(client, x["applicant"])

    assert jobs.expire_extension_requests(db, end - H) == 0
    assert jobs.expire_extension_requests(db, end) == 1
    assert db.get(ExtensionRequest, xid).status == "expired"
    assert _events(db, x) == [
        "extension_requested",
        "extension_rejected",
        "extension_requested",
        "extension_cancelled",
        "extension_requested",
        "extension_expired",
    ]
    assert len(_told(db, x)) == 2  # rejected, expired (the borrower cancelled it themselves)
    assert r.end_at == end


def test_reminders_follow_the_new_deadline(client, db, x):  # LOAN-EXTEND-07
    r = x["r"]
    r.recipient_id = x["applicant"].id
    old = r.end_at
    assert jobs.send_return_reminders(db, old - H) == 1  # the 1 h reminder for the old deadline
    xid = _ask(client, x, old + 24 * H).json()["requests"][0]["id"]
    assert _decide(client, x, xid, "approve").status_code == 200
    db.refresh(r)
    assert jobs.send_return_reminders(db, r.end_at - H) == 1  # sent again for the new one
