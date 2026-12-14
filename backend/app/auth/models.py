"""Accounts and server-side sessions. Owner: Dat.

Dat extends this (TOTP, recovery codes, email codes, trusted devices...). Keep `User.id`,
`User.email`, `User.name` and `User.is_platform_admin` stable: every other area relies on them.
"""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    false,
    func,
    true,
)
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
    # Emails for ordinary notifications (MAIL-PREF-01, BR-MAIL-01: on by default). Security and
    # authentication emails and the notification tab ignore it (AUTH-NOTICE-05).
    email_notifications: Mapped[bool] = mapped_column(default=True, server_default=true())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    terms_version: Mapped[str | None] = mapped_column(String(20))
    terms_accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set while Withdrawal pending: the account is recoverable before this moment (D9).
    withdrawal_deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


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
    # The remembered browser this login skipped the emailed code with, or was remembered
    # at. Revoking that browser ends the session too (D7, AUTH-SESSION-08).
    trusted_device_id: Mapped[int | None] = mapped_column(
        ForeignKey("trusted_devices.id", ondelete="SET NULL"), index=True
    )


class SignupCode(Base):
    """One emailed 6-digit code. Only its hash is stored (SEC-POLICY-05)."""

    __tablename__ = "signup_codes"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # kept on resend
    failed_count: Mapped[int] = mapped_column(default=0)
    invalidated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SignupTicket(Base):
    """Proof that an email was verified; single use, valid 10 min."""

    __tablename__ = "signup_tickets"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuthFailure(Base):
    """One failed code/password attempt, used for lockouts (SEC-POLICY-07/11)."""

    __tablename__ = "auth_failures"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # "signup_code" now, "password" in D2
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ReauthGrant(Base):
    """Proof that a session re-entered its password for ONE action on ONE target (D4).

    Valid 5 minutes, usable once (SEC-POLICY-14, AUTH-SESSION-10/12).
    """

    __tablename__ = "reauth_grants"

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("user_sessions.id", ondelete="CASCADE"), index=True
    )
    action: Mapped[str] = mapped_column(String(50))  # e.g. "org.application.approve"
    target: Mapped[str] = mapped_column(String(100))  # e.g. the application id, as text
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PasswordReset(Base):
    """One "forgot my password" request (D8). The emailed link carries a random token; only
    its SHA-256 is stored. Valid 10 min, single use (AUTH-USER-13, SEC-POLICY-05/06).

    A row is written for every request, also for emails without an account (`user_id` is
    NULL then and nothing is sent), so the rate limit behaves the same either way.
    """

    __tablename__ = "password_resets"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    invalidated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TrustedDevice(Base):
    """A browser the user chose to remember (D7). Its cookie holds a random token; only the
    SHA-256 is stored. Trusted for 90 days from `created_at`, never extended (SEC-POLICY-15)."""

    __tablename__ = "trusted_devices"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LoginChallenge(Base):
    """A login whose password was right but that still waits for the emailed code (D7,
    AUTH-SESSION-08). The browser holds a random token in a cookie; only hashes are stored."""

    __tablename__ = "login_challenges"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    code_hash: Mapped[str] = mapped_column(String(64))  # of the newest code only
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # kept on resend
    last_sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    sent_count: Mapped[int] = mapped_column(default=1)
    failed_count: Mapped[int] = mapped_column(default=0)
    invalidated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Two-factor step (D3), which comes before the emailed code: asked when the account
    # has an authenticator app, passed once `totp_verified_at` is set.
    needs_totp: Mapped[bool] = mapped_column(default=False, server_default=false())
    totp_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    totp_failed_count: Mapped[int] = mapped_column(default=0, server_default="0")
    # False when no emailed code is needed after the two-factor step: the browser is
    # remembered (`trusted_device_id`) or the new-device check is switched off.
    needs_email: Mapped[bool] = mapped_column(default=True, server_default=true())
    trusted_device_id: Mapped[int | None] = mapped_column(
        ForeignKey("trusted_devices.id", ondelete="SET NULL")
    )


class TotpAuthenticator(Base):
    """A user's authenticator app (D3). One per account: pending until a fresh code is
    verified (`activated_at` is NULL), then active (AUTH-TOTP-02, SEC-POLICY-08).

    `secret_enc` is the Base32 secret encrypted with TOTP_ENC_KEY; it is never sent to the
    client again after setup (SEC-POLICY-16).
    """

    __tablename__ = "totp_authenticators"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    secret_enc: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    setup_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # pending only
    failed_count: Mapped[int] = mapped_column(Integer, default=0)  # wrong codes during setup
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The 30 s step of the last accepted code: a successful code is never accepted twice.
    last_used_step: Mapped[int | None] = mapped_column(BigInteger)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RecoveryCode(Base):
    """One of the 10 single-use recovery codes. Only a hash is stored (SEC-POLICY-10/16)."""

    __tablename__ = "recovery_codes"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
