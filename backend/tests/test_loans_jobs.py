"""M7: expiry and return reminders (RES-REQUEST-06, RES-STATE-03, BR-MAIL-01, MAIL-EVENT-04..06)."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.loans import jobs
from app.loans.models import LoanEvent, LoanEventKind
from app.loans.state import AssetProgress
from app.loans.state import TransactionStatus as S
from app.notifications.models import Notification
from app.reservations.models import ReservationAsset
from tests.test_loans_review import build

DAY, SEC = timedelta(hours=24), timedelta(seconds=1)


@pytest.fixture
def s(db, make_user):
    return build(db, make_user)


def _rows(db, r):
    return db.scalars(
        select(ReservationAsset)
        .where(ReservationAsset.reservation_id == r.id)
        .order_by(ReservationAsset.asset_id)
    ).all()


def _told(db, s):
    """(event_key, title) of what the person in charge was told, oldest first."""
    q = select(Notification.event_key, Notification.title).where(
        Notification.user_id == s["applicant"].id
    )
    return [tuple(row) for row in db.execute(q.order_by(Notification.id))]


@pytest.mark.parametrize(
    "status, deadline",
    [(S.PENDING_APPROVAL, "approval_deadline"), (S.CONFIRMED, "pickup_deadline")],
)
def test_expire(db, s, status, deadline):  # RES-REQUEST-06, RES-STATE-03
    r = s["r"]
    r.status = status
    db.flush()
    at = getattr(r, deadline)
    assert jobs.expire_reservations(db, at - SEC) == 0
    assert jobs.expire_reservations(db, at) == 1  # from the deadline itself (BR-RES-05)
    assert r.status == S.EXPIRED
    assert [ra.released_at for ra in _rows(db, r)] == [at, at]  # assets freed together
    [event] = db.scalars(select(LoanEvent).where(LoanEvent.reservation_id == r.id))
    assert (event.kind, event.actor_id) == (LoanEventKind.EXPIRED, None)
    assert [key for key, _ in _told(db, s)] == [f"reservation:{r.id}:expired"]
    assert jobs.expire_reservations(db, at + DAY) == 0  # a rerun does nothing


def _loan(db, s, picked_up=timedelta(days=3)):
    """TENT-001/002 handed over `picked_up` before the return deadline."""
    r = s["r"]
    r.status, r.recipient_id = S.ON_LOAN, s["applicant"].id
    r.picked_up_at = r.end_at - picked_up
    for ra in _rows(db, r):
        ra.asset_state = AssetProgress.ON_LOAN
    db.flush()
    assert jobs.expire_reservations(db, r.end_at + 9 * DAY) == 0  # loans never expire
    return r


def test_advance_reminders(db, s):
    r = _loan(db, s)
    end = r.end_at
    assert jobs.send_return_reminders(db, end - DAY - SEC) == 0
    assert jobs.send_return_reminders(db, end - DAY + 20 * SEC) == 1
    assert jobs.send_return_reminders(db, end - DAY + 50 * SEC) == 0  # next run: no duplicate
    assert jobs.send_return_reminders(db, end - timedelta(hours=1)) == 1
    keys = [key for key, _ in _told(db, s)]
    k = f"loan:{r.id}:{end:%Y%m%d%H%M}"
    assert keys == [f"{k}:due:24h", f"{k}:due:1h"]
    assert _told(db, s)[0][1].startswith(f"{r.number}: 2 x Tent due back by")


def test_no_late_advance_reminders(db, s):  # "not generated retroactively"
    r = _loan(db, s, picked_up=timedelta(hours=2))
    end = r.end_at
    assert jobs.send_return_reminders(db, end - DAY) == 0  # picked up after the 24 h point
    one_hour = end - timedelta(hours=1)
    assert jobs.send_return_reminders(db, one_hour + jobs.GRACE) == 0  # the worker was down
    assert jobs.send_return_reminders(db, one_hour + jobs.GRACE - SEC) == 1


def test_overdue_reminders(db, s):
    r = _loan(db, s)
    end = r.end_at
    assert jobs.send_return_reminders(db, end + DAY - SEC) == 0  # overdue starts 24 h after
    assert jobs.send_return_reminders(db, end + DAY) == 1
    # the worker was down on day 2: after the restart only the latest one is sent
    assert jobs.send_return_reminders(db, end + 3 * DAY + timedelta(hours=1)) == 1
    keys = [key for key, _ in _told(db, s)]
    k = f"loan:{r.id}:{end:%Y%m%d%H%M}"
    assert keys == [f"{k}:overdue:1", f"{k}:overdue:3"]
    assert "overdue since" in _told(db, s)[0][1]


def test_counts_only_units_still_out(db, s):  # BR-MAIL-01, BR-RETURN-03
    r = _loan(db, s)
    first, second = _rows(db, r)
    first.asset_state = AssetProgress.AWAITING_ONLINE_CONFIRMATION
    db.flush()
    assert jobs.send_return_reminders(db, r.end_at + DAY) == 1
    assert _told(db, s)[-1][1].startswith(f"{r.number}: 1 x Tent overdue")
    second.asset_state = AssetProgress.AWAITING_INSPECTION
    r.status = S.PARTIALLY_RETURNED
    db.flush()
    assert jobs.send_return_reminders(db, r.end_at + 2 * DAY) == 0  # nothing left out
