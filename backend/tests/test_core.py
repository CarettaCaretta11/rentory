# Changed by client QA (Nov 20) #2: session tests now use the 3 h sliding idle timeout from
# settings instead of a hard-coded 30 min.
from datetime import timedelta

import pytest

from app.auth.models import UserSession
from app.auth.service import is_allowed_email, normalize_email
from app.core.config import settings
from app.core.time import KST, is_half_hour_step
from app.reservations.service import assignment_interval, intervals_overlap
from tests.conftest import login


def test_health(client):
    assert client.get("/api/v1/health").json() == {"status": "ok"}


@pytest.mark.parametrize(
    ("email", "ok"),
    [
        ("Alice@KAIST.ac.kr ", True),
        ("bob@cs.kaist.ac.kr", True),
        ("x@a.b.kaist.ac.kr", True),
        ("eve@kaist.ac.kr.evil.com", False),
        ("eve@notkaist.ac.kr", False),
        ("@kaist.ac.kr", False),
        ("no-at-sign", False),
    ],
)
def test_email_rule(email, ok):  # SEC-POLICY-01
    assert is_allowed_email(email) is ok
    assert normalize_email("  A@KAIST.AC.KR ") == "a@kaist.ac.kr"


def test_me_requires_login(client):
    assert client.get("/api/v1/auth/me").status_code == 401


def test_dev_login_then_me_then_logout(client, make_user):
    u = make_user(name="Alice")
    login(client, u)
    me = client.get("/api/v1/auth/me").json()
    assert me["id"] == u.id and "password_hash" not in me
    assert client.post("/api/v1/auth/logout").status_code == 204
    assert client.get("/api/v1/auth/me").status_code == 401  # revoked server-side


def test_csrf_header_required(client, make_user):
    login(client, make_user())
    r = client.post("/api/v1/auth/logout", headers={"X-Rentory-CSRF": ""})
    assert r.status_code == 403


def test_idle_timeout_is_three_hours():  # client QA #2
    assert settings.session_idle_minutes == 180


def test_activity_slides_the_idle_deadline(client, db, make_user):
    u = make_user()
    login(client, u)
    sess = db.query(UserSession).filter_by(user_id=u.id).one()
    sess.last_active_at -= timedelta(minutes=settings.session_idle_minutes - 1)
    db.flush()
    assert client.get("/api/v1/auth/me").status_code == 200  # still alive, and timer reset
    db.refresh(sess)
    sess.last_active_at -= timedelta(minutes=settings.session_idle_minutes - 1)
    db.flush()
    assert client.get("/api/v1/auth/me").status_code == 200  # reset again


def test_idle_session_expires(client, db, make_user):
    u = make_user()
    login(client, u)
    sess = db.query(UserSession).filter_by(user_id=u.id).one()
    sess.last_active_at -= timedelta(minutes=settings.session_idle_minutes)  # at deadline
    db.flush()
    assert client.get("/api/v1/auth/me").status_code == 401


def test_background_poll_does_not_extend_session(client, db, make_user):
    u = make_user()
    login(client, u)
    sess = db.query(UserSession).filter_by(user_id=u.id).one()
    sess.last_active_at -= timedelta(minutes=10)
    db.flush()
    before = sess.last_active_at
    client.get("/api/v1/auth/me", headers={"X-Rentory-Background": "1"})
    db.refresh(sess)
    assert sess.last_active_at == before


def test_half_hour_steps():  # OE-06
    from datetime import datetime

    assert is_half_hour_step(datetime(2026, 12, 1, 14, 30, tzinfo=KST))
    assert not is_half_hour_step(datetime(2026, 12, 1, 14, 15, tzinfo=KST))


def test_assignment_buffer_and_overlap():  # BR-RES-06
    from datetime import datetime

    t = datetime(2026, 12, 1, 12, 0, tzinfo=KST)
    a = assignment_interval(t, t + timedelta(hours=2))  # [12:00, 15:00)
    assert a[1] == t + timedelta(hours=3)
    assert intervals_overlap(a, (t + timedelta(hours=2, minutes=30), t + timedelta(hours=4)))
    assert not intervals_overlap(a, (t + timedelta(hours=3), t + timedelta(hours=4)))
