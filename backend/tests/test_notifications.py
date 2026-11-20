from app.notifications.models import EmailOutbox, Notification
from app.notifications.service import notify


def test_notify_dedupes_by_event_key(db, make_user):
    u = make_user()
    for _ in range(2):
        notify(db, user_id=u.id, event_type="x", title="Hi", event_key="evt:1")
    db.flush()
    assert db.query(Notification).filter_by(user_id=u.id).count() == 1
    assert db.query(EmailOutbox).filter_by(to_email=u.email).count() == 1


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
