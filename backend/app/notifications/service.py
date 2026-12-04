"""`notify()` - the one function every area calls to tell a user something. Owner: Dat.

    from app.notifications.service import notify

    notify(db, user_id=r.person_in_charge_id, event_type="reservation.approved",
           event_key=f"reservation:{r.id}:approved",
           title="Your reservation was approved", link=f"/reservations/{r.id}")
    db.commit()   # notify() does NOT commit; it joins your transaction

Rules (BR-MAIL-01, MAIL-EVENT-08): `title` must not contain private inquiry/comment text,
photos or other users' emails. The email only says "something happened" + a link that requires
login. Same `event_key` for the same user -> second call is a no-op (no duplicates).
"""

import smtplib
from datetime import datetime, timedelta
from email.message import EmailMessage

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.auth.models import User
from app.core.config import settings
from app.core.time import utcnow
from app.notifications.models import EmailOutbox, EmailStatus, Notification

# Retry 1 min and 5 min after the first failure, 3 attempts in total (MAIL-EVENT-07)
RETRY_DELAYS = [timedelta(minutes=1), timedelta(minutes=5)]


def notify(
    db: Session,
    *,
    user_id: int,
    event_type: str,
    title: str,
    link: str | None = None,
    event_key: str | None = None,
    send_email: bool = True,
    essential: bool = False,
) -> Notification | None:
    """Add a notification-tab entry and, unless the user turned emails off, an email.

    `essential=True` emails even when they did (security-relevant notices, AUTH-NOTICE-05).
    Authentication emails (codes, "password changed") use queue_email() directly and never
    look at the preference.
    """
    if event_key is not None:
        exists = db.scalar(
            select(Notification.id).where(
                Notification.user_id == user_id, Notification.event_key == event_key
            )
        )
        if exists is not None:
            return None
    n = Notification(
        user_id=user_id, event_type=event_type, event_key=event_key, title=title, link=link
    )
    db.add(n)
    user = db.get(User, user_id)
    wants_email = user is not None and (essential or user.email_notifications)  # MAIL-PREF-01
    if send_email and wants_email:
        url = f"{settings.frontend_url}{link or '/notifications'}"
        queue_email(
            db,
            to_email=user.email,
            subject=f"[Rentory] {title}",
            body=f"You have a new notification on Rentory.\n\n{title}\n\nOpen it here: {url}\n",
        )
    return n


def list_for_user(db: Session, user_id: int, *, limit: int, offset: int = 0) -> list[Notification]:
    """Newest first; `id` breaks ties between notifications created in the same transaction."""
    return list(
        db.scalars(
            select(Notification)
            .where(Notification.user_id == user_id)
            .order_by(Notification.created_at.desc(), Notification.id.desc())
            .limit(limit)
            .offset(offset)
        )
    )


def count_unread(db: Session, user_id: int) -> int:
    return db.scalar(
        select(func.count())
        .select_from(Notification)
        .where(Notification.user_id == user_id, Notification.read_at.is_(None))
    )


def mark_all_read(db: Session, user_id: int, now: datetime) -> None:
    """Does not commit."""
    db.execute(
        update(Notification)
        .where(Notification.user_id == user_id, Notification.read_at.is_(None))
        .values(read_at=now)
    )


def queue_email(db: Session, *, to_email: str, subject: str, body: str) -> EmailOutbox:
    """Queue a plain-text email. Does not commit."""
    e = EmailOutbox(to_email=to_email, subject=subject, body=body, next_attempt_at=utcnow())
    db.add(e)
    return e


def send_due_emails(db: Session, batch: int = 50) -> int:
    """Called by the worker every few seconds. Returns how many were sent."""
    now = utcnow()
    due = db.scalars(
        select(EmailOutbox)
        .where(EmailOutbox.status == EmailStatus.PENDING, EmailOutbox.next_attempt_at <= now)
        .order_by(EmailOutbox.id)
        .limit(batch)
        .with_for_update(skip_locked=True)
    ).all()
    sent = 0
    for e in due:
        e.attempts += 1
        try:
            _smtp_send(e)
            e.status = EmailStatus.SENT
            sent += 1
        except (OSError, smtplib.SMTPException) as exc:
            e.last_error = str(exc)[:500]
            if e.attempts > len(RETRY_DELAYS):
                e.status = EmailStatus.FAILED
            else:
                e.next_attempt_at = now + RETRY_DELAYS[e.attempts - 1]
    db.commit()  # one commit, so the row locks are held for the whole batch
    return sent


def _smtp_send(e: EmailOutbox) -> None:
    msg = EmailMessage()
    msg["From"] = settings.mail_from
    msg["To"] = e.to_email
    msg["Subject"] = e.subject
    msg.set_content(e.body)
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as s:
        s.send_message(msg)
