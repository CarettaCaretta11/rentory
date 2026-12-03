"""M6: the operator task list (MAIL-EVENT-03, UI-OPERATOR-01, BR-MAIL-01)."""

from datetime import timedelta

from sqlalchemy import select

from app.core.time import utcnow
from app.loans.models import ReturnRequest, ReturnRequestAsset
from app.loans.state import AssetProgress
from app.loans.state import TransactionStatus as S
from app.reservations.models import ReservationAsset
from tests.conftest import login
from tests.test_loans_review import build

H = timedelta(hours=1)


def _tasks(client, s):
    res = client.get(f"/api/v1/providers/{s['provider'].id}/tasks")
    assert res.status_code == 200, res.text
    return {name: [(t["units"], t["late"]) for t in rows] for name, rows in res.json().items()}


def test_task_list(client, db, make_user):
    s = build(db, make_user)
    r, now = s["r"], utcnow()
    login(client, s["operator"])
    assert _tasks(client, s)["reviews"] == [(2, False)]
    assert (
        client.get(f"/api/v1/providers/{s['provider'].id}/tasks").json()["reviews"][0]["borrower"]
        == "Hiking Club"
    )

    r.status, r.start_at, r.pickup_deadline = S.CONFIRMED, now - timedelta(minutes=10), now + H
    db.flush()
    tasks = _tasks(client, s)
    assert (tasks["reviews"], tasks["pickups"]) == ([], [(2, False)])

    # on loan, 25 h overdue; TENT-001 sent online 25 h ago, TENT-002 collected 1 h ago
    r.status, r.picked_up_at = S.ON_LOAN, now - 50 * H
    r.start_at, r.end_at = now - 50 * H, now - 25 * H
    first, second = db.scalars(
        select(ReservationAsset)
        .where(ReservationAsset.reservation_id == r.id)
        .order_by(ReservationAsset.asset_id)
    )
    request = ReturnRequest(
        reservation_id=r.id, requester_id=s["applicant"].id, created_at=now - 25 * H
    )
    db.add(request)
    db.flush()
    link = ReturnRequestAsset(request_id=request.id, asset_id=first.asset_id)
    db.add(link)
    first.asset_state = AssetProgress.AWAITING_ONLINE_CONFIRMATION
    second.asset_state, second.collected_at = AssetProgress.AWAITING_INSPECTION, now - H
    r.status = S.PARTIALLY_RETURNED
    db.flush()
    tasks = _tasks(client, s)
    assert tasks["pickups"] == [] and tasks["overdue"] == []  # nothing left simply on loan
    assert tasks["online_returns"] == [(1, True)]  # waiting more than 24 h
    assert tasks["inspections"] == [(1, False)]

    first.asset_state, link.closed_at = AssetProgress.ON_LOAN, now  # the request was rejected
    db.flush()
    assert _tasks(client, s)["overdue"] == [(1, True)]

    login(client, s["applicant"])  # not an operator of this provider
    assert client.get(f"/api/v1/providers/{s['provider'].id}/tasks").status_code == 404
