"""D7: emailed code for a browser that isn't remembered, and trusted browsers
(AUTH-SESSION-08/09, SEC-POLICY-05/06/07/15)."""

import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.auth.devices import PENDING_COOKIE, TRUSTED_COOKIE
from app.auth.models import AuthFailure, LoginChallenge, TrustedDevice, UserSession
from app.core.config import settings
from app.main import app
from app.notifications.models import EmailOutbox

API = "/api/v1/auth"
PASSWORD = "test-password-123"  # what make_user() sets


@pytest.fixture(autouse=True)
def new_device_check(one_step_login, monkeypatch):
    monkeypatch.setattr(settings, "new_device_email_check", True)


@pytest.fixture
def user(make_user):
    return make_user(email="dat@kaist.ac.kr")


def password_step(client, user):
    return client.post(f"{API}/login", json={"email": user.email, "password": PASSWORD})


def emailed_code(db, user) -> str:
    body = db.scalars(
        select(EmailOutbox.body)
        .where(EmailOutbox.to_email == user.email, EmailOutbox.subject.contains("login code"))
        .order_by(EmailOutbox.id.desc())
    ).first()
    return re.search(r"\b(\d{6})\b", body).group(1)


def wrong(code: str) -> str:
    return f"{(int(code) + 1) % 1_000_000:06d}"


def verify(client, code, remember=False):
    return client.post(f"{API}/login/verify", json={"code": code, "remember": remember})


def log_in_fully(client, db, user, remember=False):
    assert password_step(client, user).status_code == 202
    r = verify(client, emailed_code(db, user), remember)
    assert r.status_code == 200, r.text
    return r


def age(db, model, **delta) -> None:
    """Pretend time passed: move the rows' timestamps into the past."""
    for row in db.scalars(select(model)).all():
        for col in ("created_at", "expires_at", "last_sent_at"):
            if hasattr(row, col):
                setattr(row, col, getattr(row, col) - timedelta(**delta))
    db.flush()


def another_browser(db):
    """A second client on the same database, with its own (empty) cookie jar."""
    return TestClient(app, headers={"X-Rentory-CSRF": "1"})


# --- The emailed code ----------------------------------------------------------------------


def test_password_alone_gives_no_session(client, db, user):
    r = password_step(client, user)
    assert r.status_code == 202 and r.json() == {"step": "email_code"}
    assert PENDING_COOKIE in r.cookies and settings.session_cookie_name not in r.cookies
    assert client.get(f"{API}/me").status_code == 401
    assert len(emailed_code(db, user)) == 6
    stored = db.scalar(select(LoginChallenge))
    assert emailed_code(db, user) not in (stored.code_hash, stored.token_hash)  # hashes only


def test_code_finishes_the_login(client, db, user):
    r = log_in_fully(client, db, user)
    assert r.json()["id"] == user.id
    assert client.get(f"{API}/me").status_code == 200
    assert TRUSTED_COOKIE not in r.cookies  # not remembered unless asked
    assert db.scalar(select(TrustedDevice)) is None


def test_wrong_password_never_sends_a_code(client, db, user):
    r = client.post(f"{API}/login", json={"email": user.email, "password": "wrong-password"})
    assert r.status_code == 401
    assert db.scalar(select(LoginChallenge)) is None


def test_code_cannot_be_used_twice_or_without_the_cookie(client, db, user):
    assert password_step(client, user).status_code == 202
    code = emailed_code(db, user)
    stranger = another_browser(db)
    assert verify(stranger, code).status_code == 401  # the code alone is not enough
    assert verify(client, code).status_code == 200
    client.post(f"{API}/logout")
    assert verify(client, code).status_code == 401


def test_code_expires_after_10_minutes(client, db, user):
    assert password_step(client, user).status_code == 202
    code = emailed_code(db, user)
    age(db, LoginChallenge, minutes=9, seconds=59)
    assert verify(client, wrong(code)).status_code == 400  # still a live attempt
    age(db, LoginChallenge, seconds=1)  # exactly 10 min: expired (end excluded)
    assert verify(client, code).status_code == 401


def test_five_wrong_codes_end_the_login(client, db, user):
    assert password_step(client, user).status_code == 202
    code = emailed_code(db, user)
    for _ in range(5):
        r = verify(client, wrong(code))
        assert r.status_code == 400 and r.json()["detail"]["field"] == "code"
    assert verify(client, code).status_code == 401  # even the right code: start again
    assert client.get(f"{API}/me").status_code == 401


def test_ten_wrong_codes_in_ten_minutes_restrict_the_account(client, db, user):
    for _ in range(2):
        assert password_step(client, user).status_code == 202
        code = emailed_code(db, user)
        for _ in range(5):
            assert verify(client, wrong(code)).status_code == 400
    assert password_step(client, user).status_code == 202
    assert verify(client, emailed_code(db, user)).status_code == 429
    for row in db.scalars(select(AuthFailure)).all():
        row.created_at -= timedelta(minutes=10)
    db.flush()
    assert verify(client, emailed_code(db, user)).status_code == 200


def test_a_new_login_ends_the_previous_pending_one(client, db, user):
    assert password_step(client, user).status_code == 202
    old_code = emailed_code(db, user)
    other = another_browser(db)
    assert password_step(other, user).status_code == 202
    assert verify(client, old_code).status_code == 401
    assert verify(other, emailed_code(db, user)).status_code == 200


def test_resend_replaces_the_code_and_is_rate_limited(client, db, user):
    assert password_step(client, user).status_code == 202
    first = emailed_code(db, user)
    assert client.post(f"{API}/login/resend").status_code == 429  # under 60 s
    age(db, LoginChallenge, seconds=60)
    assert client.post(f"{API}/login/resend").status_code == 204
    second = emailed_code(db, user)
    if second != first:  # 1 in a million they are equal
        assert verify(client, first).status_code == 400
    age(db, LoginChallenge, seconds=60)
    assert client.post(f"{API}/login/resend").status_code == 204
    age(db, LoginChallenge, seconds=60)
    assert client.post(f"{API}/login/resend").status_code == 429  # 3 codes per login
    assert verify(client, emailed_code(db, user)).status_code == 200


def test_resend_without_a_pending_login(client):
    assert client.post(f"{API}/login/resend").status_code == 401


def test_too_many_login_codes_in_an_hour(client, db, user):
    for _ in range(6):
        assert password_step(client, user).status_code == 202
    assert password_step(client, user).status_code == 429
    age(db, LoginChallenge, minutes=60)
    assert password_step(client, user).status_code == 202


# --- Pending logins end when the account changes (AUTH-SESSION-09) -------------------------


def test_password_reset_ends_a_pending_login_and_device_trust(client, db, user):
    log_in_fully(client, db, user, remember=True)
    client.post(f"{API}/logout")
    other = another_browser(db)
    assert password_step(other, user).status_code == 202
    code = emailed_code(db, user)

    assert client.post(f"{API}/password-reset", json={"email": user.email}).status_code == 202
    link = db.scalars(
        select(EmailOutbox.body).where(EmailOutbox.subject.contains("Reset your password"))
    ).first()
    token = re.search(r"token=([\w-]+)", link).group(1)
    new_password = "plum-harbor-quartz-41"
    r = client.post(
        f"{API}/password-reset/confirm", json={"token": token, "new_password": new_password}
    )
    assert r.status_code == 204, r.text

    assert verify(other, code).status_code == 401
    # The remembered browser is forgotten: it needs a code again.
    r = client.post(f"{API}/login", json={"email": user.email, "password": new_password})
    assert r.status_code == 202


# --- Trusted browsers (SEC-POLICY-15) ------------------------------------------------------


def test_remembered_browser_skips_the_code_but_not_the_password(client, db, user):
    r = log_in_fully(client, db, user, remember=True)
    assert TRUSTED_COOKIE in r.cookies
    device = db.scalar(select(TrustedDevice))
    assert device.expires_at - device.created_at == timedelta(days=90)
    assert r.cookies[TRUSTED_COOKIE] != device.token_hash  # only the hash is stored
    client.post(f"{API}/logout")

    assert client.get(f"{API}/me").status_code == 401  # trust is not a session
    r = client.post(f"{API}/login", json={"email": user.email, "password": "wrong-password"})
    assert r.status_code == 401
    assert password_step(client, user).status_code == 200  # no code this time
    assert client.get(f"{API}/me").status_code == 200


def test_trust_is_per_account_and_per_browser(client, db, user, make_user):
    log_in_fully(client, db, user, remember=True)
    client.post(f"{API}/logout")
    assert password_step(another_browser(db), user).status_code == 202  # another browser
    assert password_step(client, make_user()).status_code == 202  # another account


def test_trust_lasts_90_days_and_is_not_extended_by_use(client, db, user):
    log_in_fully(client, db, user, remember=True)
    client.post(f"{API}/logout")
    age(db, TrustedDevice, days=89, hours=23)
    assert password_step(client, user).status_code == 200  # used on day 89...
    client.post(f"{API}/logout")
    age(db, TrustedDevice, hours=1)  # ...and still over at day 90 (end excluded)
    assert password_step(client, user).status_code == 202


def test_list_and_revoke_a_trusted_browser(client, db, user):
    log_in_fully(client, db, user, remember=True)
    phone = another_browser(db)
    log_in_fully(phone, db, user, remember=True)

    devices = client.get(f"{API}/trusted-devices").json()
    assert [d["current"] for d in devices] == [False, True]  # newest first
    assert set(devices[0]) == {"id", "created_at", "expires_at", "current"}
    phone_device = devices[0]["id"]

    assert client.delete(f"{API}/trusted-devices/{phone_device}").status_code == 403
    client.post(
        f"{API}/reauth",
        json={"password": PASSWORD, "action": "auth.device.revoke", "target": str(phone_device)},
    )
    assert client.delete(f"{API}/trusted-devices/{phone_device}").status_code == 204

    assert phone.get(f"{API}/me").status_code == 401  # its session ended too
    assert client.get(f"{API}/me").status_code == 200
    assert len(client.get(f"{API}/trusted-devices").json()) == 1
    assert password_step(phone, user).status_code == 202  # asked for a code again


def test_cannot_revoke_someone_elses_browser(client, db, user, make_user):
    log_in_fully(client, db, user, remember=True)
    device = db.scalar(select(TrustedDevice))
    stranger = another_browser(db)
    log_in_fully(stranger, db, make_user())
    assert stranger.delete(f"{API}/trusted-devices/{device.id}").status_code == 404
    assert stranger.get(f"{API}/trusted-devices").json() == []


def test_sessions_remember_which_browser_started_them(client, db, user):
    log_in_fully(client, db, user, remember=True)
    client.post(f"{API}/logout")
    assert password_step(client, user).status_code == 200
    device = db.scalar(select(TrustedDevice))
    linked = db.scalars(select(UserSession.trusted_device_id)).all()
    assert linked == [device.id, device.id]


def test_check_can_be_switched_off(client, user, monkeypatch):
    monkeypatch.setattr(settings, "new_device_email_check", False)
    assert password_step(client, user).status_code == 200


def test_deleting_the_account_forgets_remembered_browsers(client, db, user):
    log_in_fully(client, db, user, remember=True)
    client.post(
        f"{API}/reauth",
        json={"password": PASSWORD, "action": "auth.withdrawal", "target": str(user.id)},
    )
    assert client.post(f"{API}/withdrawal").status_code == 204
    assert db.scalar(select(TrustedDevice)).revoked_at is not None
    assert password_step(client, user).status_code == 202  # a code again, even to cancel
