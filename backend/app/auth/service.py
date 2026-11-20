"""Auth building blocks. Owner: Dat. Other areas: import from here, not from router.py."""

import hashlib
import secrets
from datetime import timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.models import AccountState, User, UserSession
from app.core.config import settings
from app.core.time import utcnow

_hasher = PasswordHasher()  # argon2id with the library's recommended params (SEC-POLICY-04)


# --- Email (SEC-POLICY-01) -------------------------------------------------------------


def normalize_email(raw: str) -> str:
    return raw.strip().lower()


def is_allowed_email(email: str) -> bool:
    """True if the normalized domain is kaist.ac.kr or any subdomain of it."""
    local, sep, domain = normalize_email(email).rpartition("@")
    if not sep or not local:
        return False
    return domain == "kaist.ac.kr" or domain.endswith(".kaist.ac.kr")


# --- Passwords --------------------------------------------------------------------------


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    if not password_hash:
        return False
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


# --- Sessions (SEC-POLICY-13) -------------------------------------------------------------


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(db: Session, user: User) -> str:
    """Create a session and return the RAW token (goes into the cookie, never into the DB).

    TODO(Dat): enforce max 5 concurrent sessions per account; evict the one with the oldest
    last activity (tie: oldest creation) - SEC-POLICY-13 / AUTH-SESSION-05.
    """
    now = utcnow()
    token = secrets.token_urlsafe(32)
    db.add(
        UserSession(
            token_hash=_hash_token(token),
            user_id=user.id,
            created_at=now,
            last_active_at=now,
            expires_at=now + timedelta(hours=settings.session_absolute_hours),
        )
    )
    db.commit()
    return token


def resolve_session(db: Session, token: str, *, touch: bool = True) -> UserSession | None:
    """Return the live session for a raw token, or None if unknown/revoked/expired.

    Deadlines: start included, expiry excluded (SEC-POLICY-19).
    `touch=False` for background polling, which must NOT extend the idle timer.
    """
    sess = db.scalar(select(UserSession).where(UserSession.token_hash == _hash_token(token)))
    if sess is None or sess.revoked_at is not None:
        return None
    now = utcnow()
    idle_deadline = sess.last_active_at + timedelta(minutes=settings.session_idle_minutes)
    if now >= sess.expires_at or now >= idle_deadline:
        return None
    user = db.get(User, sess.user_id)
    if user is None or user.account_state != AccountState.ACTIVE:
        # TODO(Dat): Withdrawal-pending users get a restricted state (BR-ACCOUNT-02), not None.
        return None
    if touch:
        sess.last_active_at = now
        db.commit()
    return sess


def revoke_session(db: Session, sess: UserSession) -> None:
    sess.revoked_at = utcnow()
    db.commit()
