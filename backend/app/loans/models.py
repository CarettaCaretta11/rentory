"""Loan history: one row per action on a reservation (M8 shows them in order). Owner: Minh.

Operator comments and reasons (reject, cancel, ...) live here instead of as columns on the shared
Reservation/ReservationAsset tables (agreed with Lull in issue #1). Write rows with
`loans.service.record_event()`.
"""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, str_enum


class LoanEventKind(StrEnum):
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    EXPIRED = "expired"  # by the M7 job, no actor
    PICKED_UP = "picked_up"


class LoanEvent(Base):
    __tablename__ = "loan_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    reservation_id: Mapped[int] = mapped_column(
        ForeignKey("reservations.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[LoanEventKind] = mapped_column(str_enum(LoanEventKind))
    # None for system actions (e.g. the expiry job)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    comment: Mapped[str | None] = mapped_column(String(1000))  # reason or operator comment
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
