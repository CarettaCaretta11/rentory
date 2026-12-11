"""D3, login part: the two-factor step (AUTH-TOTP-06/07, SEC-POLICY-08/09/10) and how it
combines with the emailed code and remembered browsers of D7 (AUTH-SESSION-08)."""

import re
from datetime import timedelta

import pyotp
import pytest
from sqlalchemy import select

from app.auth.models import AuthFailure, LoginChallenge, RecoveryCode, TotpAuthenticator
from app.core.config import settings
from app.core.time import utcnow
from app.notifications.models import EmailOutbox
from tests.conftest import login
from tests.test_totp import enable

API = "/api/v1/auth"
PASSWORD = "test-password-123"  # what make_user() sets


@pytest.fixture
def account(client, db, make_user):
    """A logged-out user with two-factor authentication on: (user, secret, recovery codes)."""
    user = make_user(email="dat@kaist.ac.kr")
    login(client, user)
    secret, recovery = enable(client, user)
    client.post(f"{API}/logout")
    fresh_step(db)
    return user, secret, recovery


def fresh_step(db) -> None:
    """Pretend 30 s passed, so the app's current code has not been used yet."""
    row = db.scalar(select(TotpAuthenticator))
    row.last_used_step = None
    db.flush()


def app_code(secret: str) -> str:
    return pyotp.TOTP(secret).at(utcnow())


def wrong(code: str) -> str:
    return f"{(int(code) + 1) % 1_000_000:06d}"


def password_step(client, user):
    return client.post(f"{API}/login", json={"email": user.email, "password": PASSWORD})


def totp_step(client, code):
    return client.post(f"{API}/login/totp", json={"code": code})


def emailed_code(db, user) -> str:
    body = db.scalars(
        select(EmailOutbox.body)
        .where(EmailOutbox.to_email == user.email, EmailOutbox.subject.contains("login code"))
        .order_by(EmailOutbox.id.desc())
    ).first()
    return re.search(r"\b(\d{6})\b", body).group(1)


def subjects(db, user) -> list[str]:
    return list(db.scalars(select(EmailOutbox.subject).where(EmailOutbox.to_email == user.email)))


# --- Two-factor step alone (the new-device check is off in tests by default) ---------------


def test_password_alone_is_not_enough(client, db, account):
    user, _, _ = account
    r = password_step(client, user)
    assert r.status_code == 202 and r.json() == {"step": "totp"}
    assert client.get(f"{API}/me").status_code == 401
    assert "login code" not in " ".join(subjects(db, user))  # nothing emailed for this step


def test_app_code_finishes_the_login(client, account):
    user, secret, _ = account
    assert password_step(client, user).status_code == 202
    r = totp_step(client, app_code(secret))
    assert r.status_code == 200 and r.json()["id"] == user.id
    assert client.get(f"{API}/me").status_code == 200


def test_account_without_two_factor_is_not_asked(client, make_user):
    assert password_step(client, make_user()).status_code == 200


def test_a_code_logs_in_only_once(client, db, account):  # SEC-POLICY-08
    user, secret, _ = account
    code = app_code(secret)
    assert password_step(client, user).status_code == 202
    assert totp_step(client, code).status_code == 200
    client.post(f"{API}/logout")
    assert password_step(client, user).status_code == 202
    assert totp_step(client, code).status_code == 400  # same 30 s step: refused
    fresh_step(db)
    assert totp_step(client, app_code(secret)).status_code == 200


def test_only_the_current_step_counts(client, account):
    user, secret, _ = account
    assert password_step(client, user).status_code == 202
    earlier = pyotp.TOTP(secret).at(utcnow() - timedelta(seconds=30))
    later = pyotp.TOTP(secret).at(utcnow() + timedelta(seconds=30))
    assert totp_step(client, earlier).status_code == 400
    assert totp_step(client, later).status_code == 400


def test_recovery_code_works_once_and_is_reported(client, db, account):  # SEC-POLICY-10
    user, _, recovery = account
    assert password_step(client, user).status_code == 202
    assert totp_step(client, recovery[0]).status_code == 200
    assert subjects(db, user)[-1] == "[Rentory] A recovery code was used"
    used = db.scalars(select(RecoveryCode).where(RecoveryCode.used_at.is_not(None))).all()
    assert len(used) == 1

    client.post(f"{API}/logout")
    assert password_step(client, user).status_code == 202
    assert totp_step(client, recovery[0]).status_code == 400  # spent
    assert totp_step(client, f" {recovery[1][:4]} {recovery[1][4:]} ").status_code == 200


def test_five_wrong_codes_end_the_login(client, account):  # SEC-POLICY-09
    user, secret, recovery = account
    assert password_step(client, user).status_code == 202
    bad = [wrong(app_code(secret)), "00000000", "abc", "", wrong(app_code(secret))]
    for code in bad:  # wrong app codes and wrong recovery codes share the count
        r = totp_step(client, code)
        assert r.status_code == 400 and r.json()["detail"]["field"] == "code"
    assert totp_step(client, recovery[0]).status_code == 401  # start again
    assert client.get(f"{API}/me").status_code == 401


def test_ten_wrong_codes_in_ten_minutes_restrict_the_account(client, db, account):
    user, secret, recovery = account
    for _ in range(2):
        assert password_step(client, user).status_code == 202
        for _ in range(5):
            assert (
                totp_step(
                    client, "000000" if app_code(secret) != "000000" else "000001"
                ).status_code
                == 400
            )
    assert password_step(client, user).status_code == 202
    assert totp_step(client, recovery[0]).status_code == 429
    for row in db.scalars(select(AuthFailure)).all():
        row.created_at -= timedelta(minutes=10)
    db.flush()
    assert totp_step(client, recovery[0]).status_code == 200


def test_step_expires_after_10_minutes(client, db, account):
    user, secret, _ = account
    assert password_step(client, user).status_code == 202
    row = db.scalar(select(LoginChallenge))
    row.expires_at = utcnow() - timedelta(seconds=1)
    db.flush()
    assert totp_step(client, app_code(secret)).status_code == 401


def test_no_pending_login(client, account):
    _, secret, _ = account
    assert totp_step(client, app_code(secret)).status_code == 401


def test_emailed_code_endpoints_do_not_bypass_the_step(client, db, account):
    user, _, _ = account
    assert password_step(client, user).status_code == 202
    assert client.post(f"{API}/login/verify", json={"code": "000000"}).status_code == 401
    assert client.post(f"{API}/login/resend").status_code == 401


# --- Together with the emailed code and remembered browsers (D7) ---------------------------


@pytest.fixture
def new_device_check(monkeypatch):
    monkeypatch.setattr(settings, "new_device_email_check", True)


def test_app_code_first_then_the_emailed_code(client, db, account, new_device_check):
    user, secret, _ = account
    r = password_step(client, user)
    assert r.json() == {"step": "totp"}
    assert "[Rentory] Your login code" not in subjects(db, user)  # not before the 2nd factor
    assert client.post(f"{API}/login/verify", json={"code": "000000"}).status_code == 401

    r = totp_step(client, app_code(secret))
    assert r.status_code == 202 and r.json() == {"step": "email_code"}
    assert client.get(f"{API}/me").status_code == 401
    assert totp_step(client, app_code(secret)).status_code == 401  # that step is done

    r = client.post(f"{API}/login/verify", json={"code": emailed_code(db, user), "remember": True})
    assert r.status_code == 200
    assert client.get(f"{API}/me").status_code == 200


def test_remembered_browser_still_needs_the_app_code(client, db, account, new_device_check):
    user, secret, _ = account  # SEC-POLICY-15: MFA is not skipped
    assert password_step(client, user).status_code == 202
    assert totp_step(client, app_code(secret)).status_code == 202
    r = client.post(f"{API}/login/verify", json={"code": emailed_code(db, user), "remember": True})
    assert r.status_code == 200
    client.post(f"{API}/logout")
    fresh_step(db)

    r = password_step(client, user)
    assert r.status_code == 202 and r.json() == {"step": "totp"}
    r = totp_step(client, app_code(secret))
    assert r.status_code == 200  # no emailed code this time
    assert client.get(f"{API}/me").status_code == 200
