"""Loan history (one row per action, M8 shows them in order), online return requests (M4),
inspection photos (M5) and extension requests (M9). Owner: Minh.

Operator comments and reasons (reject, cancel, ...) live here instead of as columns on the shared
Reservation/ReservationAsset tables (agreed with Lull in issue #1). Write rows with
`loans.service.record_event()`.
"""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, str_enum


class LoanEventKind(StrEnum):
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    ASSETS_REASSIGNED = "assets_reassigned"
    EXPIRED = "expired"  # by the M7 job, no actor
    PICKED_UP = "picked_up"
    RETURN_REQUESTED = "return_requested"
    RETURN_CANCELLED = "return_cancelled"
    RETURN_REJECTED = "return_rejected"
    COLLECTED = "collected"
    INSPECTED = "inspected"
    EXTENSION_REQUESTED = "extension_requested"  # comment: old -> new deadline
    EXTENSION_APPROVED = "extension_approved"
    EXTENSION_REJECTED = "extension_rejected"  # comment: the reason
    EXTENSION_CANCELLED = "extension_cancelled"
    EXTENSION_EXPIRED = "extension_expired"  # by the M7 job at the deadline, no actor
    PERSON_IN_CHARGE_CHANGED = "person_in_charge_changed"  # comment: old -> new (S3)
    CORRECTED = "corrected"  # M11 factual correction; comment: what changed and why
    LOSS_CLOSED = "loss_closed"  # M10: an unreturned unit confirmed lost; comment: unit: reason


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


class ReturnOutcome(StrEnum):
    CANCELLED = "cancelled"  # by the requester, before collection
    REJECTED = "rejected"  # by an operator who couldn't confirm the collection (M5)
    COLLECTED = "collected"


class ReturnRequest(Base):
    """An online return request (M4): the borrower sent photos, nothing is collected yet."""

    __tablename__ = "return_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    reservation_id: Mapped[int] = mapped_column(
        ForeignKey("reservations.id", ondelete="CASCADE"), index=True
    )
    requester_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    description: Mapped[str | None] = mapped_column(String(1000))  # BR-LOAN-03
    rejection_reason: Mapped[str | None] = mapped_column(String(1000))  # RETURN-INSPECT-04
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ReturnRequestAsset(Base):
    """One asset of a request. Open while closed_at is null: one open request per asset
    (BR-RETURN-02), enforced by the partial unique index too."""

    __tablename__ = "return_request_assets"
    __table_args__ = (
        Index(
            "uq_return_request_assets_one_open",
            "asset_id",
            unique=True,
            postgresql_where=text("closed_at IS NULL"),
            sqlite_where=text("closed_at IS NULL"),
        ),
    )

    request_id: Mapped[int] = mapped_column(
        ForeignKey("return_requests.id", ondelete="CASCADE"), primary_key=True
    )
    asset_id: Mapped[int] = mapped_column(
        ForeignKey("assets.id", ondelete="RESTRICT"), primary_key=True
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[ReturnOutcome | None] = mapped_column(str_enum(ReturnOutcome))


class ReturnPhoto(Base):
    """A stored photo (Lull's `storage` ref) and the request's assets it shows (BR-RETURN-01)."""

    __tablename__ = "return_photos"

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(
        ForeignKey("return_requests.id", ondelete="CASCADE"), index=True
    )
    file_ref: Mapped[str] = mapped_column(String(255), unique=True)
    asset_ids: Mapped[list[int]] = mapped_column(JSON)  # at most 5 photos, so no link table


class ExtensionStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class ExtensionRequest(Base):
    """A borrower's request for a later return deadline (M9, BR-LOAN-02). It changes nothing
    until approved. At most one pending and one approved per loan, enforced by the indexes."""

    __tablename__ = "extension_requests"
    __table_args__ = tuple(
        Index(
            f"uq_extension_requests_one_{state}",
            "reservation_id",
            unique=True,
            postgresql_where=text(f"status = '{state}'"),
            sqlite_where=text(f"status = '{state}'"),
        )
        for state in ("pending", "approved")
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    reservation_id: Mapped[int] = mapped_column(
        ForeignKey("reservations.id", ondelete="CASCADE"), index=True
    )
    requester_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    old_end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    new_end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[ExtensionStatus] = mapped_column(str_enum(ExtensionStatus))
    rejection_reason: Mapped[str | None] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class InspectionPhoto(Base):
    """Evidence an operator added when inspecting one returned asset (M5, BR-RETURN-01)."""

    __tablename__ = "inspection_photos"

    id: Mapped[int] = mapped_column(primary_key=True)
    reservation_id: Mapped[int] = mapped_column(
        ForeignKey("reservations.id", ondelete="CASCADE"), index=True
    )
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"))
    file_ref: Mapped[str] = mapped_column(String(255), unique=True)


class CorrectionField(StrEnum):
    COLLECTED_AT = "collected_at"
    INSPECTION_RESULT = "inspection_result"


class LoanCorrection(Base):
    """A factual correction of one returned unit (M11: RETURN-INSPECT-08, BR-06).

    The unit's row holds the corrected value; these rows keep every earlier value, so the first
    correction of a field holds the original. Values are stored as text: an ISO time for
    collected_at, "normal" or "damaged: <what>" for inspection_result.
    """

    __tablename__ = "loan_corrections"

    id: Mapped[int] = mapped_column(primary_key=True)
    reservation_id: Mapped[int] = mapped_column(
        ForeignKey("reservations.id", ondelete="CASCADE"), index=True
    )
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"))
    field: Mapped[CorrectionField] = mapped_column(str_enum(CorrectionField))
    old_value: Mapped[str] = mapped_column(String(1100))
    new_value: Mapped[str] = mapped_column(String(1100))
    reason: Mapped[str] = mapped_column(String(1000))
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
