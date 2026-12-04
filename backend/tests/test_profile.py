"""Profile, password change and session list (D6).
SRS: AUTH-USER-01/04/12, AUTH-SESSION-06/07, AUTH-NOTICE-03, SEC-POLICY-14."""

from datetime import datetime, timedelta

import pytest

from app.auth.models import ReauthGrant, UserSession
from app.auth.service import create_session, resolve_session, verify_password
from app.core.time import utcnow
from app.notifications.models import EmailOutbox
from tests.conftest import login

API = "/api/v1/auth"
OLD = "test-password-123"  # what the make_user fixture sets
NEW = "maple-anchor-violet-93"


@pytest.fixture
def user(client, make_user):
    u = make_user(email="dat@kaist.ac.kr", name="Dat Nguyen")
    login(client, u)
    return u


def reauth(client, action, target, password=OLD):
    r = client.post(
        f"{API}/reauth", json={"password": password, "action": action, "target": str(target)}
    )
    assert r.status_code == 204, r.text


def change(client, new_password=NEW):
    return client.post(f"{API}/password", json={"new_password": new_password})


def field(r) -> tuple[int, str]:
    return r.status_code, r.json()["detail"]["field"]


# --- Profile -----------------------------------------------------------------------------------


def test_edit_name_and_student_id(client, db, user):  # AUTH-USER-12
    r = client.patch(f"{API}/me", json={"name": "  Dat N.  ", "student_id": " 20269999 "})
    assert r.status_code == 200, r.text
    assert (r.json()["name"], r.json()["student_id"]) == ("Dat N.", "20269999")  # trimmed
    assert client.get(f"{API}/me").json()["name"] == "Dat N."


def test_edit_one_field_leaves_the_other(client, user):
    before = client.get(f"{API}/me").json()
    r = client.patch(f"{API}/me", json={"name": "New Name"})
    assert r.json()["name"] == "New Name" and r.json()["student_id"] == before["student_id"]


@pytest.mark.parametrize(
    ("body", "bad_field"),
    [
        ({"name": "   "}, "name"),
        ({"name": "x" * 31}, "name"),
        ({"student_id": ""}, "student_id"),
        ({"student_id": "9" * 21}, "student_id"),
    ],
)
def test_profile_uses_the_signup_rules(client, user, body, bad_field):  # BR-ACCOUNT-01
    before = client.get(f"{API}/me").json()
    assert field(client.patch(f"{API}/me", json=body)) == (400, bad_field)
    assert client.get(f"{API}/me").json() == before


def test_profile_cannot_change_email_or_roles(client, db, user):  # AUTH-USER-04
    body = {"name": "Dat", "email": "evil@kaist.ac.kr", "is_platform_admin": True, "id": 999}
    r = client.patch(f"{API}/me", json=body)
    assert r.status_code == 200
    db.refresh(user)
    assert (user.email, user.is_platform_admin, user.name) == ("dat@kaist.ac.kr", False, "Dat")


def test_profile_needs_login(client):
    assert client.patch(f"{API}/me", json={"name": "x"}).status_code == 401


# --- Password change ----------------------------------------------------------------------------


def test_password_change_needs_reauth(client, db, user):  # AUTH-USER-12, SEC-POLICY-14
    r = change(client)
    assert (r.status_code, r.json()["detail"]) == (403, "reauth_required")
    reauth(client, "auth.password.change", user.id)
    assert change(client).status_code == 204
    client.post(f"{API}/logout")
    assert (
        client.post(f"{API}/login", json={"email": user.email, "password": OLD}).status_code == 401
    )
    assert (
        client.post(f"{API}/login", json={"email": user.email, "password": NEW}).status_code == 200
    )


def test_reauth_for_another_action_does_not_count(client, user):
    reauth(client, "auth.session.revoke", user.id)
    assert change(client).status_code == 403


def test_grant_is_single_use(client, user):
    reauth(client, "auth.password.change", user.id)
    assert change(client).status_code == 204
    assert change(client, "another-good-phrase-71").status_code == 403


def test_weak_password_is_refused_before_reauth(client, db, user):  # SEC-POLICY-02/03
    for bad in ("short", "123456789012345", "dat-nguyen-is-here-99"):
        assert field(change(client, bad)) == (400, "new_password"), bad
    reauth(client, "auth.password.change", user.id)
    assert field(change(client, "short")) == (400, "new_password")
    assert change(client).status_code == 204  # the refused attempt did not spend the grant


def test_new_password_must_differ_and_keeps_the_grant(client, db, user):  # AUTH-USER-12
    # Without re-auth the answer must not reveal whether the guess equals the current password.
    assert change(client, OLD).status_code == 403
    reauth(client, "auth.password.change", user.id)
    assert field(change(client, OLD)) == (400, "new_password")
    assert db.query(ReauthGrant).filter(ReauthGrant.used_at.is_(None)).count() == 1
    assert change(client).status_code == 204  # same grant, corrected field


def test_password_change_ends_other_sessions_only(client, db, user):
    other_a, other_b = create_session(db, user), create_session(db, user)
    reauth(client, "auth.password.change", user.id)
    assert change(client).status_code == 204
    assert resolve_session(db, other_a, touch=False) is None
    assert resolve_session(db, other_b, touch=False) is None
    assert client.get(f"{API}/me").status_code == 200  # the session that made the change stays


def test_password_change_does_not_touch_other_users(client, db, user, make_user):
    someone = make_user()
    token = create_session(db, someone)
    reauth(client, "auth.password.change", user.id)
    change(client)
    assert resolve_session(db, token, touch=False) is not None
    db.refresh(someone)
    assert verify_password(someone.password_hash, OLD)


def test_password_change_emails_a_notice_without_secrets(client, db, user):  # AUTH-NOTICE-03
    reauth(client, "auth.password.change", user.id)
    change(client)
    mails = db.query(EmailOutbox).filter_by(to_email=user.email).all()
    assert len(mails) == 1 and "password was changed" in mails[0].subject
    assert NEW not in mails[0].body and OLD not in mails[0].body
    assert "http" not in mails[0].body  # no link that could log someone in


def test_failed_change_sends_no_email(client, db, user):
    change(client)  # 403
    reauth(client, "auth.password.change", user.id)
    change(client, OLD)  # 400
    assert db.query(EmailOutbox).count() == 0


# --- Sessions -----------------------------------------------------------------------------------


def test_session_list_shows_only_my_live_sessions(client, db, user, make_user):  # AUTH-SESSION-06
    create_session(db, user)
    create_session(db, make_user())  # someone else's
    mine = db.query(UserSession).filter_by(user_id=user.id).order_by(UserSession.id).all()
    create_session(db, user)  # will be revoked
    create_session(db, user)  # will be idle for too long
    rows = db.query(UserSession).filter_by(user_id=user.id).order_by(UserSession.id).all()
    rows[2].revoked_at = utcnow()
    rows[3].last_active_at = utcnow() - timedelta(hours=3, minutes=1)
    db.flush()
    listed = client.get(f"{API}/sessions").json()
    assert sorted(s["id"] for s in listed) == [s.id for s in mine]
    assert [s["current"] for s in listed].count(True) == 1
    assert set(listed[0]) == {"id", "created_at", "last_active_at", "expires_at", "current"}


def test_session_expiry_is_the_earlier_deadline(client, db, user):
    sess = db.query(UserSession).filter_by(user_id=user.id).one()
    row = client.get(f"{API}/sessions").json()[0]
    assert row["current"] is True
    # A fresh session: the 3 h idle timeout comes before the 12 h limit.
    idle = timedelta(hours=3)
    listed = datetime.fromisoformat(row["expires_at"])
    assert abs(listed - (sess.last_active_at + idle)) < timedelta(seconds=5)
    assert listed < sess.expires_at


def test_revoking_another_session_needs_reauth(client, db, user):  # SEC-POLICY-14
    token = create_session(db, user)
    other = db.query(UserSession).filter_by(user_id=user.id).order_by(UserSession.id.desc()).first()
    r = client.delete(f"{API}/sessions/{other.id}")
    assert (r.status_code, r.json()["detail"]) == (403, "reauth_required")
    assert resolve_session(db, token, touch=False) is not None
    reauth(client, "auth.session.revoke", other.id)
    assert client.delete(f"{API}/sessions/{other.id}").status_code == 204
    assert resolve_session(db, token, touch=False) is None
    assert client.get(f"{API}/me").status_code == 200
    assert client.delete(f"{API}/sessions/{other.id}").status_code == 404  # already ended


def test_reauth_is_bound_to_the_session_being_revoked(client, db, user):
    create_session(db, user)
    create_session(db, user)
    a, b = db.query(UserSession).filter_by(user_id=user.id).order_by(UserSession.id.desc()).limit(2)
    reauth(client, "auth.session.revoke", a.id)
    assert client.delete(f"{API}/sessions/{b.id}").status_code == 403


def test_revoking_my_current_session_is_a_logout(client, db, user):  # AUTH-SESSION-07
    current = db.query(UserSession).filter_by(user_id=user.id).one()
    assert client.delete(f"{API}/sessions/{current.id}").status_code == 204  # no re-auth needed
    assert client.get(f"{API}/me").status_code == 401


def test_someone_elses_session_is_404(client, db, user, make_user):
    create_session(db, make_user())
    theirs = db.query(UserSession).filter(UserSession.user_id != user.id).one()
    reauth(client, "auth.session.revoke", theirs.id)
    r = client.delete(f"{API}/sessions/{theirs.id}")
    assert r.status_code == 404
    assert r.json() == client.delete(f"{API}/sessions/99999999").json()
    db.refresh(theirs)
    assert theirs.revoked_at is None
