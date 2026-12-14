"""Two-factor authentication setup and recovery codes (D3, setup part).
SRS: AUTH-TOTP-01..05/10, SEC-POLICY-05/08/09/10/16, AUTH-NOTICE-03."""

from datetime import timedelta

import pyotp
import pytest

from app.auth.models import RecoveryCode, TotpAuthenticator
from app.auth.service import create_session, resolve_session
from app.core.config import settings
from app.core.time import utcnow
from app.notifications.models import EmailOutbox
from tests.conftest import login

API = "/api/v1/auth"
PASSWORD = "test-password-123"  # what the make_user fixture sets


@pytest.fixture
def user(client, make_user):
    u = make_user(email="dat@kaist.ac.kr", name="Dat Nguyen")
    login(client, u)
    return u


def reauth(client, action, user, code=None):
    """`code`: the second factor, needed once two-factor authentication is on (D4)."""
    body = {"password": PASSWORD, "action": action, "target": str(user.id), "totp_code": code}
    r = client.post(f"{API}/reauth", json=body)
    assert r.status_code == 204, r.text


def setup(client, user) -> dict:
    reauth(client, "auth.totp.setup", user)
    r = client.post(f"{API}/totp/setup")
    assert r.status_code == 200, r.text
    return r.json()


def code_for(secret: str, offset_seconds: int = 0) -> str:
    return pyotp.TOTP(secret).at(utcnow() + timedelta(seconds=offset_seconds))


def fresh_code(db, secret: str) -> str:
    """The app's current code, as if the last accepted one was more than 30 s ago."""
    db.query(TotpAuthenticator).one().last_used_step = None
    db.flush()
    return code_for(secret)


def wrong(code: str) -> str:
    return f"{(int(code) + 1) % 1_000_000:06d}"


def activate(client, code):
    return client.post(f"{API}/totp/activate", json={"code": code})


def enable(client, user) -> tuple[str, list[str]]:
    """Set up and activate. Returns (secret, recovery codes)."""
    secret = setup(client, user)["secret"]
    r = activate(client, code_for(secret))
    assert r.status_code == 200, r.text
    return secret, r.json()["recovery_codes"]


def status_of(client) -> dict:
    return client.get(f"{API}/totp").json()


def field(r) -> tuple[int, str]:
    return r.status_code, r.json()["detail"]["field"]


# --- Setup ----------------------------------------------------------------------------------------


def test_off_by_default(client, user):
    assert status_of(client) == {
        "enabled": False,
        "activated_at": None,
        "recovery_codes_remaining": 0,
    }


def test_setup_needs_reauth(client, db, user):  # AUTH-TOTP-01
    r = client.post(f"{API}/totp/setup")
    assert (r.status_code, r.json()["detail"]) == (403, "reauth_required")
    assert db.query(TotpAuthenticator).count() == 0


def test_setup_returns_qr_and_manual_key(client, db, user):  # AUTH-TOTP-02
    out = setup(client, user)
    assert len(pyotp.TOTP(out["secret"]).now()) == 6
    assert out["otpauth_uri"].startswith("otpauth://totp/Rentory:dat%40kaist.ac.kr?")
    assert f"secret={out['secret']}" in out["otpauth_uri"]
    assert out["qr_svg"].lstrip().startswith("<?xml") and "<svg" in out["qr_svg"]
    assert status_of(client)["enabled"] is False  # pending, not active


def test_secret_is_stored_encrypted(client, db, user):  # SEC-POLICY-16
    secret = setup(client, user)["secret"]
    row = db.query(TotpAuthenticator).one()
    assert secret not in row.secret_enc and row.secret_enc != secret
    assert secret not in client.get(f"{API}/totp").text  # never returned again
    assert secret not in client.get(f"{API}/me").text


def test_activation_needs_a_fresh_valid_code(client, db, user):  # AUTH-TOTP-02
    secret = setup(client, user)["secret"]
    assert field(activate(client, wrong(code_for(secret)))) == (400, "code")
    assert status_of(client)["enabled"] is False
    r = activate(client, code_for(secret))
    assert r.status_code == 200
    state = status_of(client)
    assert state["enabled"] is True and state["recovery_codes_remaining"] == 10


def test_only_the_current_step_is_accepted(client, user):  # SEC-POLICY-08
    secret = setup(client, user)["secret"]
    for offset in (-30, 30):
        neighbour = code_for(secret, offset)
        if neighbour != code_for(secret):  # equal codes in neighbouring steps are possible
            assert field(activate(client, neighbour)) == (400, "code"), offset
    assert activate(client, code_for(secret)).status_code == 200


@pytest.mark.parametrize("bad", ["", "12345", "1234567", "abcdef", " 123456", "１２３４５６"])
def test_malformed_codes_are_refused(client, user, bad):
    setup(client, user)
    assert field(activate(client, bad)) == (400, "code")
    assert status_of(client)["enabled"] is False


def test_five_wrong_codes_end_the_setup(client, db, user):  # SEC-POLICY-09
    secret = setup(client, user)["secret"]
    for _ in range(5):
        assert field(activate(client, wrong(code_for(secret)))) == (400, "code")
    assert db.query(TotpAuthenticator).count() == 0
    assert field(activate(client, code_for(secret))) == (400, "code")  # even the right code now
    assert status_of(client)["enabled"] is False


def test_pending_setup_expires_after_10_minutes(client, db, user):  # SEC-POLICY-05/19
    secret = setup(client, user)["secret"]
    row = db.query(TotpAuthenticator).one()
    row.setup_expires_at = utcnow()  # exactly at the deadline: expired (expiry excluded)
    db.flush()
    assert field(activate(client, code_for(secret))) == (400, "code")
    assert db.query(TotpAuthenticator).count() == 0


def test_starting_again_replaces_the_pending_secret(client, db, user):  # one pending setup
    first = setup(client, user)["secret"]
    second = setup(client, user)["secret"]
    assert first != second and db.query(TotpAuthenticator).count() == 1
    if code_for(first) != code_for(second):
        assert field(activate(client, code_for(first))) == (400, "code")
    assert activate(client, code_for(second)).status_code == 200


def test_setup_is_refused_while_already_on(client, db, user):
    secret, _ = enable(client, user)
    reauth(client, "auth.totp.setup", user, fresh_code(db, secret))
    assert client.post(f"{API}/totp/setup").status_code == 409
    assert status_of(client)["enabled"] is True
    assert activate(client, "123456").status_code == 400  # nothing pending


def test_activation_without_a_pending_setup(client, user):
    assert field(activate(client, "123456")) == (400, "code")


# --- Recovery codes -------------------------------------------------------------------------------


def test_ten_recovery_codes_of_eight_digits(client, db, user):  # SEC-POLICY-10
    _, codes = enable(client, user)
    assert len(codes) == 10 and len(set(codes)) == 10
    assert all(len(c) == 8 and c.isascii() and c.isdigit() for c in codes)
    stored = [r.code_hash for r in db.query(RecoveryCode).all()]
    assert len(stored) == 10 and not set(stored) & set(codes)  # only hashes are kept


def test_reissue_needs_reauth_and_replaces_the_set(client, db, user):  # AUTH-TOTP-10
    secret, old = enable(client, user)
    r = client.post(f"{API}/totp/recovery-codes")
    assert (r.status_code, r.json()["detail"]) == (403, "reauth_required")
    old_hashes = {r.code_hash for r in db.query(RecoveryCode).all()}

    other = create_session(db, user)
    reauth(client, "auth.totp.recovery", user, fresh_code(db, secret))
    r = client.post(f"{API}/totp/recovery-codes")
    assert r.status_code == 200
    new = r.json()["recovery_codes"]
    assert len(new) == 10 and set(new) != set(old)
    new_hashes = {r.code_hash for r in db.query(RecoveryCode).all()}
    assert len(new_hashes) == 10 and not new_hashes & old_hashes  # the old set is gone
    assert resolve_session(db, other, touch=False) is None  # other devices are logged out
    assert client.get(f"{API}/me").status_code == 200  # this one stays


def test_reissue_is_refused_while_off(client, user):
    reauth(client, "auth.totp.recovery", user)
    assert client.post(f"{API}/totp/recovery-codes").status_code == 409


# --- Turning it off -----------------------------------------------------------------------------


def test_disable_needs_reauth_and_discards_everything(client, db, user):  # AUTH-TOTP-04
    secret, _ = enable(client, user)
    r = client.delete(f"{API}/totp")
    assert (r.status_code, r.json()["detail"]) == (403, "reauth_required")
    assert status_of(client)["enabled"] is True
    reauth(client, "auth.totp.disable", user, fresh_code(db, secret))
    assert client.delete(f"{API}/totp").status_code == 204
    assert status_of(client) == {
        "enabled": False,
        "activated_at": None,
        "recovery_codes_remaining": 0,
    }
    assert db.query(TotpAuthenticator).count() == 0 and db.query(RecoveryCode).count() == 0
    enable(client, user)  # and it can be set up again


# --- Notices, isolation, configuration ----------------------------------------------------------


def test_changes_are_emailed_without_secrets(client, db, user):  # AUTH-NOTICE-03
    secret, codes = enable(client, user)
    reauth(client, "auth.totp.recovery", user, fresh_code(db, secret))
    new = client.post(f"{API}/totp/recovery-codes").json()["recovery_codes"]
    reauth(client, "auth.totp.disable", user, fresh_code(db, secret))
    client.delete(f"{API}/totp")
    mails = db.query(EmailOutbox).filter_by(to_email=user.email).order_by(EmailOutbox.id).all()
    assert [m.subject for m in mails] == [
        "[Rentory] Two-factor authentication was turned on",
        "[Rentory] Your recovery codes were replaced",
        "[Rentory] Two-factor authentication was turned off",
    ]
    text = " ".join(m.body for m in mails)
    assert secret not in text and not any(c in text for c in codes + new)


def test_accounts_are_independent(client, db, user, make_user):
    enable(client, user)
    other = make_user()
    client.post(f"{API}/logout")
    login(client, other)
    assert status_of(client)["enabled"] is False
    assert activate(client, "123456").status_code == 400
    assert db.query(RecoveryCode).filter_by(user_id=other.id).count() == 0


def test_needs_login(client):
    assert client.get(f"{API}/totp").status_code == 401
    assert client.post(f"{API}/totp/setup").status_code == 401
    assert client.post(f"{API}/totp/activate", json={"code": "123456"}).status_code == 401


def test_setup_is_off_in_prod_without_a_key(client, db, user, monkeypatch):
    monkeypatch.setattr(settings, "env", "prod")
    monkeypatch.setattr(settings, "totp_enc_key", "")
    reauth(client, "auth.totp.setup", user)
    r = client.post(f"{API}/totp/setup")
    assert r.status_code == 503
    assert db.query(TotpAuthenticator).count() == 0
    monkeypatch.setattr(settings, "env", "test")
    assert client.post(f"{API}/totp/setup").status_code == 200  # the re-auth grant was not spent
