"""Response shapes for the notification tab. Owner: Dat."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    event_type: str  # e.g. "reservation.approved"
    title: str
    link: str | None  # frontend path to open, e.g. "/reservations/42"
    read_at: datetime | None  # None = unread
    created_at: datetime


class UnreadCountOut(BaseModel):
    count: int
