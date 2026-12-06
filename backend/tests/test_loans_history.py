"""M8: history with filters, and the event timeline (LOAN-HISTORY-01..05, BR-LOAN-03).
M12: the CSV export (LOAN-HISTORY-06)."""

import csv
import io
from datetime import datetime, time, timedelta

from sqlalchemy import select

from app.core.time import KST, to_kst, utcnow
from app.loans import history
from app.loans.state import AssetProgress
from app.orgs.models import Membership, Role
from app.reservations.models import ReservationAsset
from tests import test_loans_inspection as m5
from tests.conftest import login
from tests.test_loans_inspection import _collect, _inspect, _op
from tests.test_loans_return import BOTH, PNG, _send
from tests.test_loans_review import _join

s = m5.s  # the M5 fixture: TENT-001/002 on loan, operator logged in


def _rows(client, url, **query):
    res = client.get(url, params=query)
    assert res.status_code == 200, res.text
    return res.json()


def test_timeline(client, s):
    login(client, s["applicant"])
    assert _send(client, s, BOTH, [(BOTH, PNG)], description="Both dry").status_code == 201
    login(client, s["operator"])
    assert _collect(client, s, "TENT-001", comment="At the desk").status_code == 200
    assert _inspect(client, s, "TENT-001", "damaged", reason="Torn door").status_code == 200

    def check(view):
        events = [(e["kind"], e["actor"], e["comment"]) for e in view["events"]]
        assert events == [
            ("requested", "Applicant", None),
            ("return_requested", "Applicant", "Both dry"),  # BR-LOAN-03
            ("collected", "Op", "At the desk"),
            ("inspected", "Op", None),
        ]
        units = {u["asset_number"]: u for u in view["units"]}
        assert units["TENT-001"]["inspection_reason"] == "Torn door"
        assert units["TENT-002"]["state"] == "awaiting_online_confirmation"

    check(_rows(client, _op(s, "history")))
    login(client, s["applicant"])
    check(_rows(client, f"/api/v1/orgs/{s['club'].id}/reservations/{s['r'].id}/history"))


def test_list_and_filters(client, db, make_user, s):
    r, now = s["r"], utcnow()
    # Keep the loan inside one KST day (13:00-16:00); "now + 2 days, 3 h long" crosses
    # midnight when the test runs after 21:00 KST and the day filters below then fail.
    r.start_at = datetime.combine(to_kst(r.start_at).date(), time(13), KST)
    r.end_at = r.start_at + timedelta(hours=3)
    db.flush()
    ops = f"/api/v1/providers/{s['provider'].id}/reservations"
    [row] = _rows(client, ops)
    assert (row["org"], row["status"], row["overdue"]) == ("Hiking Club", "on_loan", False)

    day = to_kst(r.start_at).date()
    one = timedelta(days=1)
    for query, hits in [
        ({"status": "on_loan"}, 1),
        ({"status": "returned"}, 0),
        ({"item": "TEN"}, 1),
        ({"item": "%"}, 0),
        ({"start": day.isoformat(), "end": day.isoformat()}, 1),
        ({"end": (day - one).isoformat()}, 0),
        ({"start": (day + one).isoformat()}, 0),
        ({"page": 2}, 0),
    ]:
        assert len(_rows(client, ops, **query)) == hits, query

    # overdue is judged by the actual collection time (LOAN-HISTORY-05)
    r.start_at, r.end_at = now - timedelta(hours=5), now - timedelta(hours=1)
    db.flush()
    assert _rows(client, ops)[0]["overdue"]  # still out after end_at
    units = list(
        db.scalars(select(ReservationAsset).where(ReservationAsset.reservation_id == r.id))
    )
    on_time = r.end_at - timedelta(minutes=10)
    for ra in units:
        ra.asset_state, ra.collected_at = AssetProgress.AWAITING_INSPECTION, on_time
    db.flush()
    assert not _rows(client, ops)[0]["overdue"]  # on time, awaiting inspection doesn't count
    units[0].collected_at = r.end_at + timedelta(minutes=10)
    db.flush()
    assert _rows(client, ops)[0]["overdue"]  # came back late

    login(client, s["applicant"])
    mine = f"/api/v1/orgs/{s['club'].id}/history"
    assert _rows(client, mine)[0]["org"] == "Clubs Union"
    assert client.get(ops).status_code == 404  # not an operator here

    viewer = make_user(name="Viewer")
    _join(db, viewer, s["club"], Role.VIEWER)
    login(client, viewer)
    assert client.get(mine).status_code == 403  # BR-ACCESS-01: Lull's basic list instead


def _csv(client, url, **query):
    res = client.get(url, params=query)
    assert res.status_code == 200, res.text
    assert res.headers["content-type"] == "text/csv; charset=utf-8"  # INT-COMM-07
    assert res.text.startswith("\ufeff")  # so Excel reads Korean names
    return list(csv.reader(io.StringIO(res.text[1:])))


def test_csv_export(client, db, monkeypatch, s):  # LOAN-HISTORY-06, BR-LOAN-03
    r = s["r"]
    r.item_name_snapshot = '=HYPERLINK("http://x")'
    db.flush()
    ops = f"/api/v1/providers/{s['provider'].id}/history.csv"
    head, row = _csv(client, ops)
    assert head == [
        "Number",
        "Borrower",
        "Item",
        "Quantity",
        "Start (KST)",
        "End (KST)",
        "Status",
        "Overdue",
    ]
    kst = [f"{to_kst(t):%Y-%m-%d %H:%M}" for t in (r.start_at, r.end_at)]
    # a name starting with "=" is kept as text, not run as a formula
    assert row[:6] == [r.number, "Hiking Club", "'" + r.item_name_snapshot, str(r.quantity), *kst]
    assert row[6:] == ["on loan", "no"]
    assert len(_csv(client, ops, status="returned")) == 1  # the filters apply: header only

    with monkeypatch.context() as m:
        m.setattr(history, "EXPORT_LIMIT", 0)
        res = client.get(ops)
        assert res.status_code == 422 and "Narrow the date range" in res.text

    login(client, s["applicant"])
    mine = f"/api/v1/orgs/{s['club'].id}/history.csv"
    assert client.get(mine).status_code == 403  # Editors can't export
    q = select(Membership).where(
        Membership.user_id == s["applicant"].id, Membership.organization_id == s["club"].id
    )
    db.scalar(q).role = Role.ADMIN
    db.flush()
    assert _csv(client, mine)[1][1] == "Clubs Union"
    assert client.get(ops).status_code == 404  # not an operator there
