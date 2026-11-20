"""Accounts and server-side sessions. Owner: Dat.

Dat extends this (TOTP, recovery codes, email codes, trusted devices...). Keep `User.id`,
`User.email`, `User.name` and `User.is_platform_admin` stable: every other area relies on them.
"""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, str_enum


class AccountState(StrEnum):  # BR-ACCOUNT-02
    ACTIVE = "active"
    WITHDRAWAL_PENDING = "withdrawal_pending"
    DELETION_IN_PROGRESS = "deletion_in_progress"
    DELETED = "deleted"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)  # fixed, never reused (BR-ACCOUNT-01)
    # Stored normalized: trimmed + lowercased (SEC-POLICY-01). Never changes (AUTH-USER-14).
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(30))
    student_id: Mapped[str] = mapped_column(String(20))
    password_hash: Mapped[str | None] = mapped_column(String(255))
    account_state: Mapped[AccountState] = mapped_column(
        str_enum(AccountState), default=AccountState.ACTIVE
    )
    is_platform_admin: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class UserSession(Base):
    """One login session. The cookie holds a random token; only its SHA-256 is stored (CO-05)."""

    __tablename__ = "user_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_active_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # absolute 12 h cap
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
