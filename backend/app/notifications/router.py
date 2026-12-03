"""Notification tab endpoints. Owner: Dat. See docs/tasks/dat.md.

Every endpoint works only on the logged-in user's own notifications.
"""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status

from app.auth.deps import CurrentUser
from app.core.db import DbSession
from app.core.time import utcnow
from app.notifications import service
from app.notifications.models import Notification
from app.notifications.schemas import NotificationOut, UnreadCountOut

router = APIRouter(prefix="/notifications", tags=["notifications"])

PAGE_SIZE = 20  # BR-LIST-01


@router.get("", response_model=list[NotificationOut])
def list_notifications(
    user: CurrentUser, db: DbSession, page: Annotated[int, Query(ge=1)] = 1
) -> list[Notification]:
    """My notifications, newest first. Reading the list does not mark anything as read."""
    return service.list_for_user(db, user.id, limit=PAGE_SIZE, offset=(page - 1) * PAGE_SIZE)


@router.get("/unread-count")
def unread_count(user: CurrentUser, db: DbSession) -> UnreadCountOut:
    """The number for the header badge. When polling, send `X-Rentory-Background: 1`."""
    return UnreadCountOut(count=service.count_unread(db, user.id))


@router.post("/read-all")
def mark_all_read(user: CurrentUser, db: DbSession) -> UnreadCountOut:
    """Mark all my notifications as read. Returns the new unread count (0)."""
    service.mark_all_read(db, user.id, utcnow())
    db.commit()
    return UnreadCountOut(count=service.count_unread(db, user.id))


@router.post("/{notification_id}/read", response_model=NotificationOut)
def mark_read(notification_id: int, user: CurrentUser, db: DbSession) -> Notification:
    """Mark one of my notifications as read. Calling it again changes nothing."""
    n = db.get(Notification, notification_id)
    if n is None or n.user_id != user.id:  # someone else's looks the same as a missing one
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Notification not found")
    if n.read_at is None:
        n.read_at = utcnow()
        db.commit()
    return n
