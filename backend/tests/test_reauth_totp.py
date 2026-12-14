"""D4 with D3: an account with two-factor authentication re-authenticates with its password
AND its second factor (SEC-POLICY-14, SEC-POLICY-09/10)."""

import pytest

import tests.test_totp
from app.auth import totp
from app.auth.models import AuthFailure, ReauthGrant, RecoveryCode
from app.core.time import utcnow
from app.notifications.models import EmailOutbox
from tests.conftest import login
from tests.test_totp import code_for, enable, fresh_code, wrong

API = "/api/v1/auth"
PASSWORD = "test-password-123"  # what the make_user fixture sets
ACTION, TARGET = "auth.password.change", "1"


def reauth(client, code=None, password=PASSWORD):
    body = {"password": password, "action": ACTION, "target": TARGET}
    if code is not None:
        body["totp_code"] = code
    return client.post(f"{API}/reauth", json=body)


def field(r) -> tuple[int, str]:
    return r.status_code, r.json()["detail"]["field"]


def grants(db) -> int:
    return db.query(ReauthGrant).filter_by(action=ACTION).count()  # not the setup grant


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch):
    """One fixed time for the app's TOTP check and for the codes the tests compute. Without
    it a test fails whenever a 30 s step ends between computing a code and sending it."""
    now = utcnow()
    monkeypatch.setattr(totp, "utcnow", lambda: now)
    monkeypatch.setattr(tests.test_totp, "utcnow", lambda: now)


@pytest.fixture
def user(client, make_user):
    u = make_user(email="dat@kaist.ac.kr")
    login(client, u)
    return u


@pytest.fixture
def account(client, db, user):
    """(user, secret, recovery codes) with two-factor authentication on, still logged in."""
    secret, recovery = enable(client, user)
    return user, secret, recovery


def test_password_alone_is_enough_without_two_factor(client, db, user):
    assert reauth(client).status_code == 204
    assert reauth(client, code="123456").status_code == 204  # a stray code is ignored
    assert grants(db) == 2


def test_two_factor_account_needs_a_code(client, db, account):
    assert field(reauth(client)) == (400, "totp_code")
    assert field(reauth(client, code="  ")) == (400, "totp_code")
    assert grants(db) == 0
    assert db.query(AuthFailure).count() == 0  # a missing code is not a wrong code


def test_app_code_grants_once(client, db, account):
    _, secret, _ = account
    code = fresh_code(db, secret)
    assert reauth(client, code=code).status_code == 204
    assert grants(db) == 1
    assert field(reauth(client, code=code)) == (400, "totp_code")  # same code again: refused
    assert reauth(client, code=fresh_code(db, secret)).status_code == 204


def test_the_code_that_activated_is_already_spent(client, db, account):
    _, secret, _ = account
    assert field(reauth(client, code=code_for(secret))) == (400, "totp_code")


def test_wrong_code_is_refused_and_counted(client, db, account):
    user, secret, _ = account
    assert field(reauth(client, code=wrong(fresh_code(db, secret)))) == (400, "totp_code")
    assert grants(db) == 0
    assert db.query(AuthFailure).filter_by(email=user.email, kind="totp_code").count() == 1


def test_wrong_password_comes_first(client, db, account):
    _, secret, _ = account
    r = reauth(client, code=fresh_code(db, secret), password="not-the-password")
    assert field(r) == (400, "password")
    assert db.query(AuthFailure).filter_by(kind="totp_code").count() == 0
    # The code was not looked at, so it still works with the right password.
    assert reauth(client, code=fresh_code(db, secret)).status_code == 204


def test_recovery_code_works_once_and_is_reported(client, db, account):
    user, _, recovery = account
    assert reauth(client, code=recovery[0]).status_code == 204
    assert db.query(RecoveryCode).filter(RecoveryCode.used_at.is_not(None)).count() == 1
    assert field(reauth(client, code=recovery[0])) == (400, "totp_code")
    mail = db.query(EmailOutbox).filter_by(to_email=user.email).order_by(EmailOutbox.id.desc())
    assert "recovery code was used" in mail.first().subject
    assert recovery[0] not in mail.first().body


def test_ten_wrong_codes_restrict_for_ten_minutes(client, db, account):  # SEC-POLICY-09
    _, secret, _ = account
    bad = wrong(fresh_code(db, secret))
    for _ in range(10):
        assert field(reauth(client, code=bad)) == (400, "totp_code")
    r = reauth(client, code=fresh_code(db, secret))
    assert r.status_code == 429
    assert grants(db) == 0


def test_turning_two_factor_off_needs_the_code(client, db, account):
    user, secret, _ = account
    target = {"action": "auth.totp.disable", "target": str(user.id), "password": PASSWORD}
    assert field(client.post(f"{API}/reauth", json=target)) == (400, "totp_code")
    assert client.delete(f"{API}/totp").status_code == 403
    target["totp_code"] = fresh_code(db, secret)
    assert client.post(f"{API}/reauth", json=target).status_code == 204
    assert client.delete(f"{API}/totp").status_code == 204
    assert reauth(client).status_code == 204  # off again: the password is enough
