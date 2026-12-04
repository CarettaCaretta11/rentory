"""D10: email on/off per account (MAIL-PREF-01/02, BR-MAIL-01, AUTH-NOTICE-05)."""

from sqlalchemy import func, select

from app.notifications.models import EmailOutbox, Notification
from app.notifications.service import notify
from tests.conftest import login

URL = "/api/v1/auth/me/notification-settings"
PASSWORD = "test-password-123"  # what make_user() sets


def emails_to(db, user) -> int:
    return db.scalar(select(func.count()).where(EmailOutbox.to_email == user.email))


def tab_entries(db, user) -> int:
    return db.scalar(select(func.count()).where(Notification.user_id == user.id))


def test_emails_are_on_by_default_and_can_be_switched(client, make_user):
    user = make_user()
    login(client, user)
    assert client.get("/api/v1/auth/me").json()["email_notifications"] is True

    r = client.put(URL, json={"email_notifications": False})
    assert r.status_code == 200
    assert r.json()["email_notifications"] is False
    assert client.get("/api/v1/auth/me").json()["email_notifications"] is False

    assert client.put(URL, json={"email_notifications": True}).json()["email_notifications"]


def test_switched_off_means_tab_entry_but_no_email(db, make_user):
    user = make_user()
    user.email_notifications = False
    db.flush()
    notify(db, user_id=user.id, event_type="test", title="Reservation approved")
    db.flush()
    assert tab_entries(db, user) == 1  # the tab always works (MAIL-PREF-02)
    assert emails_to(db, user) == 0


def test_switched_on_sends_the_email(db, make_user):
    user = make_user()
    notify(db, user_id=user.id, event_type="test", title="Reservation approved")
    db.flush()
    assert emails_to(db, user) == 1


def test_essential_notices_ignore_the_setting(db, make_user):
    user = make_user()
    user.email_notifications = False
    db.flush()
    notify(db, user_id=user.id, event_type="test", title="Your role changed", essential=True)
    db.flush()
    assert emails_to(db, user) == 1


def test_security_emails_are_always_sent(client, db, make_user):
    """AUTH-NOTICE-05: "your password was changed" goes out even with emails off."""
    user = make_user()
    login(client, user)
    client.put(URL, json={"email_notifications": False})
    r = client.post(
        "/api/v1/auth/reauth",
        json={"password": PASSWORD, "action": "auth.password.change", "target": str(user.id)},
    )
    assert r.status_code == 204
    r = client.post("/api/v1/auth/password", json={"new_password": "violet-harbor-lantern-92"})
    assert r.status_code == 204, r.text
    assert emails_to(db, user) == 1


def test_needs_login(client):
    assert client.put(URL, json={"email_notifications": False}).status_code == 401


def test_bad_body_is_rejected(client, make_user):
    login(client, make_user())
    assert client.put(URL, json={}).status_code == 422
