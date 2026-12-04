from app.notifications.models import EmailOutbox, Notification
from app.notifications.service import notify
from tests.conftest import login


def test_notify_dedupes_by_event_key(db, make_user):
    u = make_user()
    for _ in range(2):
        notify(db, user_id=u.id, event_type="x", title="Hi", event_key="evt:1")
    db.flush()
    assert db.query(Notification).filter_by(user_id=u.id).count() == 1
    assert db.query(EmailOutbox).filter_by(to_email=u.email).count() == 1


URL = "/api/v1/notifications"


def _note(db, user, title="Hi", **kw):
    n = notify(db, user_id=user.id, event_type="x", title=title, send_email=False, **kw)
    db.flush()
    return n


def test_tab_requires_login(client):
    assert client.get(URL).status_code == 401
    assert client.get(f"{URL}/unread-count").status_code == 401
    assert client.post(f"{URL}/read-all").status_code == 401
    assert client.post(f"{URL}/1/read").status_code == 401


def test_list_is_mine_only_newest_first(client, db, make_user):
    me, other = make_user(), make_user()
    _note(db, me, "first", link="/reservations/1")
    _note(db, other, "not mine")
    _note(db, me, "second")
    login(client, me)
    body = client.get(URL).json()
    assert [n["title"] for n in body] == ["second", "first"]
    assert set(body[0]) == {"id", "event_type", "title", "link", "read_at", "created_at"}
    assert (body[1]["link"], body[1]["read_at"]) == ("/reservations/1", None)


def test_list_is_paged(client, db, make_user):
    me = make_user()
    for i in range(21):
        _note(db, me, f"n{i}")
    login(client, me)
    assert len(client.get(URL).json()) == 20
    assert [n["title"] for n in client.get(URL, params={"page": 2}).json()] == ["n0"]
    assert client.get(URL, params={"page": 0}).status_code == 422


def test_unread_count_and_mark_read(client, db, make_user):
    me, other = make_user(), make_user()
    a = _note(db, me)
    _note(db, me)
    _note(db, other)
    login(client, me)
    assert client.get(f"{URL}/unread-count").json() == {"count": 2}
    client.get(URL)  # looking at the list does not mark anything as read
    assert client.get(f"{URL}/unread-count").json() == {"count": 2}

    r = client.post(f"{URL}/{a.id}/read")
    assert r.status_code == 200
    first_read_at = r.json()["read_at"]
    assert first_read_at is not None
    assert client.post(f"{URL}/{a.id}/read").json()["read_at"] == first_read_at  # idempotent
    assert client.get(f"{URL}/unread-count").json() == {"count": 1}


def test_cannot_mark_someone_elses_notification(client, db, make_user):
    me, other = make_user(), make_user()
    theirs = _note(db, other)
    login(client, me)
    assert client.post(f"{URL}/{theirs.id}/read").status_code == 404
    assert client.post(f"{URL}/999999999/read").status_code == 404
    db.refresh(theirs)
    assert theirs.read_at is None


def test_mark_all_read_touches_only_mine(client, db, make_user):
    me, other = make_user(), make_user()
    _note(db, me)
    _note(db, me)
    theirs = _note(db, other)
    login(client, me)
    assert client.post(f"{URL}/read-all").json() == {"count": 0}
    assert all(n["read_at"] is not None for n in client.get(URL).json())
    db.refresh(theirs)
    assert theirs.read_at is None


def test_email_retry_schedule(db, make_user, monkeypatch):  # MAIL-EVENT-07
    from datetime import timedelta

    from app.notifications import service
    from app.notifications.models import EmailStatus

    def boom(_):
        raise OSError("smtp down")

    monkeypatch.setattr(service, "_smtp_send", boom)
    e = service.queue_email(db, to_email="a@kaist.ac.kr", subject="s", body="b")
    db.flush()

    service.send_due_emails(db)  # attempt 1 fails -> retry in 1 min
    assert (e.attempts, e.status) == (1, EmailStatus.PENDING)
    e.next_attempt_at -= timedelta(minutes=1)
    service.send_due_emails(db)  # attempt 2 fails -> retry in 5 min
    assert (e.attempts, e.status) == (2, EmailStatus.PENDING)
    e.next_attempt_at -= timedelta(minutes=5)
    service.send_due_emails(db)  # attempt 3 fails -> give up
    assert (e.attempts, e.status) == (3, EmailStatus.FAILED)
