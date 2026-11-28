"""Re-authentication for sensitive actions (D4). SRS: SEC-POLICY-11/14, AUTH-SESSION-10/12."""

from datetime import timedelta

import pytest
from fastapi import HTTPException

from app.auth.models import AuthFailure, ReauthGrant, UserSession
from app.auth.service import consume_reauth, create_session
from app.core.time import utcnow
from tests.conftest import login

API = "/api/v1/auth"
PASSWORD = "test-password-123"  # what the make_user fixture sets
ACTION, TARGET = "org.application.approve", "42"


def reauth(client, password=PASSWORD, action=ACTION, target=TARGET):
    return client.post(
        f"{API}/reauth", json={"password": password, "action": action, "target": target}
    )


def session_of(db, user) -> UserSession:
    return db.query(UserSession).filter_by(user_id=user.id).order_by(UserSession.id).first()


def refused(db, sess, action=ACTION, target=TARGET) -> bool:
    """True if consume_reauth answers 403 reauth_required."""
    try:
        consume_reauth(db, sess, action, target)
    except HTTPException as e:
        assert (e.status_code, e.detail) == (403, "reauth_required")
        return True
    return False


@pytest.fixture
def user(client, make_user):
    u = make_user()
    login(client, u)
    return u


def test_reauth_allows_the_action_once(client, db, user):  # AUTH-SESSION-10
    sess = session_of(db, user)
    assert refused(db, sess)  # nothing granted yet
    assert reauth(client).status_code == 204
    assert not refused(db, sess)
    assert refused(db, sess)  # single use


def test_grant_is_bound_to_action_and_target(client, db, user):  # AUTH-SESSION-12
    sess = session_of(db, user)
    reauth(client)
    assert refused(db, sess, action="org.application.reject")
    assert refused(db, sess, target="43")
    assert not refused(db, sess)  # the right pair still works


def test_target_can_be_passed_as_an_int(client, db, user):
    reauth(client)
    assert not refused(db, session_of(db, user), target=42)


def test_grant_is_bound_to_the_session(client, db, user):
    reauth(client)
    create_session(db, user)  # the same user logs in on another device
    other = db.query(UserSession).order_by(UserSession.id.desc()).first()
    assert refused(db, other)


def test_grant_expires_after_5_minutes(client, db, user):  # SEC-POLICY-14
    sess = session_of(db, user)
    reauth(client)
    grant = db.query(ReauthGrant).one()
    assert grant.expires_at - grant.created_at == timedelta(minutes=5)
    grant.expires_at = utcnow()  # the deadline itself is already too late (end excluded)
    db.flush()
    assert refused(db, sess)


def test_wrong_password_grants_nothing(client, db, user):
    r = reauth(client, "wrong-password")
    assert (r.status_code, r.json()["detail"]["field"]) == (400, "password")
    assert db.query(ReauthGrant).count() == 0
    assert refused(db, session_of(db, user))


def test_reauth_needs_a_session(client):
    assert reauth(client).status_code == 401


def test_reauth_does_not_extend_the_session(client, db, user):  # AUTH-SESSION-12
    sess = session_of(db, user)
    an_hour_ago = utcnow() - timedelta(hours=1)
    sess.last_active_at = an_hour_ago
    expires_at = sess.expires_at
    db.flush()
    assert reauth(client).status_code == 204
    db.refresh(sess)
    assert (sess.last_active_at, sess.expires_at) == (an_hour_ago, expires_at)


def test_failures_are_shared_with_login(client, db, user):  # SEC-POLICY-11
    for _ in range(5):
        assert reauth(client, "wrong-password").status_code == 400
    assert reauth(client).status_code == 429  # restricted, even with the right password
    login_attempt = client.post(f"{API}/login", json={"email": user.email, "password": PASSWORD})
    assert login_attempt.status_code == 429
    assert client.get(f"{API}/me").status_code == 200  # the session itself keeps working


def test_successful_reauth_resets_the_failure_count(client, db, user):
    for _ in range(4):
        reauth(client, "wrong-password")
    assert reauth(client).status_code == 204
    assert db.query(AuthFailure).count() == 0
