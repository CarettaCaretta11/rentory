"""Reservations, per-asset assignments, lending policy snapshots. Owner: Lull (creation side).

The shared Reservation and ReservationAsset columns are agreed with Minh. Minh owns the loan
workflow after a reservation exists; this module owns the shared persistence contract.
"""

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, str_enum
from app.loans.state import AssetProgress, TransactionStatus


class InspectionResult(StrEnum):
    NORMAL = "normal"
    DAMAGED = "damaged"
    COLLECTION_UNCONFIRMED = "collection_unconfirmed"


class Reservation(Base):
    __tablename__ = "reservations"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="positive_quantity"),
        CheckConstraint("end_at > start_at", name="positive_period"),
        CheckConstraint(
            "length(trim(purpose)) BETWEEN 1 AND 500",
            name="purpose_length",
        ),
        UniqueConstraint("borrower_org_id", "applicant_id", "idempotency_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    provider_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )

    # RES-REQUEST-02 requires preserving the provider name at reservation time.
    provider_name_snapshot: Mapped[str] = mapped_column(String(50))

    borrower_org_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )
    applicant_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    recipient_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    person_in_charge_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    item_type_id: Mapped[int] = mapped_column(
        ForeignKey("item_types.id", ondelete="RESTRICT"), index=True
    )
    # Requested quantity; Minh's handover may assign fewer assets, but this stays unchanged.
    quantity: Mapped[int] = mapped_column(Integer)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    purpose: Mapped[str] = mapped_column(String(500))
    status: Mapped[TransactionStatus] = mapped_column(
        str_enum(TransactionStatus), default=TransactionStatus.PENDING_APPROVAL, index=True
    )
    approval_deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    pickup_deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    policy_version: Mapped[int] = mapped_column(Integer)
    policy_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    item_name_snapshot: Mapped[str] = mapped_column(String(100))
    counter_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    # Written once at intake. Legacy reservations do not have a replayable receipt.
    creation_receipt: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Set when handover completes, including a permitted partial handover.
    picked_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    handed_over_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class ReservationAsset(Base):
    """One assigned asset and its loan/return/inspection progress for a reservation."""

    __tablename__ = "reservation_assets"
    __table_args__ = (
        CheckConstraint("blocked_until > blocked_from", name="positive_blocked_period"),
    )

    reservation_id: Mapped[int] = mapped_column(
        ForeignKey("reservations.id", ondelete="RESTRICT"), primary_key=True
    )
    asset_id: Mapped[int] = mapped_column(
        ForeignKey("assets.id", ondelete="RESTRICT"), primary_key=True, index=True
    )
    blocked_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    blocked_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Null while the assignment is active; set when the reserved unit is released.
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    # Null unless handed over. Non-null rows are the handover count; swaps get a new row.
    asset_state: Mapped[AssetProgress | None] = mapped_column(str_enum(AssetProgress), index=True)
    collected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    collected_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    returned_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    inspected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    inspected_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    inspection_result: Mapped[InspectionResult | None] = mapped_column(str_enum(InspectionResult))
    inspection_reason: Mapped[str | None] = mapped_column(String(1000))
