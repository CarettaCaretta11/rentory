"""New-device email check and trusted browsers (D7: AUTH-SESSION-08, SEC-POLICY-15). Owner: Dat.

A password login from a browser that is not trusted does not get a session yet. It gets a
short-lived "pending login" cookie and a 6-digit code by email, and the session is created
only after `POST /auth/login/verify` with that code. The code follows the same rules as the
sign-up code: valid 10 min, 5 wrong tries end the attempt, 10 within 10 min restrict the
account for 10 min, a resend needs 60 s and replaces the previous code (SEC-POLICY-05/06/07).

With "remember this browser" the browser also gets a trusted-device cookie. It is valid for
90 days from that moment and using it never extends it. It only skips the emailed code: the
password is always asked, and sessions expire as usual. Revoking a trusted browser also ends
the sessions that were started with it. A password reset and account deletion revoke all of
them (see `end_device_trust` in service.py).
"""

import secrets
from datetime import datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.auth import totp
from app.auth.models import AuthFailure, LoginChallenge, TrustedDevice, User, UserSession
from app.auth.service import (
    CODE_MAX_FAILURES,
    CODE_TTL,
    ISSUE_INTERVAL,
    ISSUE_WINDOW,
    LOGIN_ELIGIBLE,
    FieldError,
    _hash_code,
    _hash_token,
    close_expired_withdrawal,
    consume_reauth,
    is_locked,
)
from app.core.time import utcnow
from app.notifications.service import queue_email

PENDING_COOKIE = "rentory_login"  # the pending login (10 min)
TRUSTED_COOKIE = "rentory_trusted"  # a remembered browser (90 days)
TRUST_TTL = timedelta(days=90)  # SEC-POLICY-15: from registration, not extended by use
LOGIN_CODE = "login_code"  # AuthFailure.kind
TOTP_CODE = "totp_code"  # AuthFailure.kind: wrong app or recovery code at login (D3)
MAX_SENDS = 3  # codes per pending login, the first one included (SEC-POLICY-06)
MAX_CODES_PER_WINDOW = 6  # login codes per account in ISSUE_WINDOW, over all pending logins
REAUTH_DEVICE_REVOKE = "auth.device.revoke"  # re-auth action; target = the trusted device id

EXPIRED = HTTPException(
    status.HTTP_401_UNAUTHORIZED, "This login has expired. Enter your email and password again."
)
TOO_MANY = HTTPException(
    status.HTTP_429_TOO_MANY_REQUESTS, "Please wait before requesting another code."
)


# --- Trusted browsers ----------------------------------------------------------------------


def find_trusted_device(db: Session, user_id: int, raw_token: str | None) -> TrustedDevice | None:
    """The live trusted device of THIS user that the cookie belongs to, or None."""
    if not raw_token:
        return None
    device = db.scalar(
        select(TrustedDevice).where(TrustedDevice.token_hash == _hash_token(raw_token))
    )
    if (
        device is None
        or device.user_id != user_id
        or device.revoked_at is not None
        or utcnow() >= device.expires_at  # expiry excluded (SEC-POLICY-19)
    ):
        return None
    return device


def list_devices(db: Session, user_id: int) -> list[TrustedDevice]:
    """The user's live trusted browsers, newest first."""
    return list(
        db.scalars(
            select(TrustedDevice)
            .where(
                TrustedDevice.user_id == user_id,
                TrustedDevice.revoked_at.is_(None),
                TrustedDevice.expires_at > utcnow(),
            )
            .order_by(TrustedDevice.id.desc())
        )
    )


def revoke_device(db: Session, sess: UserSession, device_id: int) -> bool:
    """Stop trusting one of the user's browsers and end the sessions started with it
    (AUTH-SESSION-08). Needs re-auth. Returns True if the current session was one of them.
    Commits. Unknown, ended and other people's devices all get the same 404."""
    device = db.get(TrustedDevice, device_id)
    if device is None or device.user_id != sess.user_id or device.revoked_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    consume_reauth(db, sess, REAUTH_DEVICE_REVOKE, device.id)
    now = utcnow()
    device.revoked_at = now
    db.execute(
        update(UserSession)
        .where(UserSession.trusted_device_id == device.id, UserSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    db.commit()
    return sess.trusted_device_id == device.id


# --- Pending login and its emailed code ----------------------------------------------------


def _new_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def _send_code(db: Session, user: User, code: str) -> None:
    queue_email(
        db,
        to_email=user.email,
        subject="[Rentory] Your login code",
        body=(
            f"Your Rentory login code is: {code}\n\n"
            "It expires in 10 minutes. We ask for it because this browser isn't one you "
            "chose to remember.\n\n"
            "If you didn't just log in, someone knows your password: change it now.\n"
        ),
    )


def _codes_sent_recently(db: Session, user_id: int, now: datetime) -> int:
    return db.scalar(
        select(func.coalesce(func.sum(LoginChallenge.sent_count), 0)).where(
            LoginChallenge.user_id == user_id, LoginChallenge.created_at > now - ISSUE_WINDOW
        )
    )


def start_challenge(
    db: Session,
    user: User,
    *,
    needs_totp: bool = False,
    needs_email: bool = True,
    trusted_device: TrustedDevice | None = None,
) -> str:
    """The password was right but more is needed: the authenticator code (`needs_totp`), the
    emailed code (`needs_email`), or both, in that order. Returns the raw pending-login token
    for the cookie. Any earlier pending login of the account ends. Commits.

    Without a two-factor step the code is emailed right away; with one it is emailed only
    after that step passes (`verify_totp`).
    """
    now = utcnow()
    email_now = needs_email and not needs_totp
    if needs_email and _codes_sent_recently(db, user.id, now) >= MAX_CODES_PER_WINDOW:
        raise TOO_MANY
    db.execute(
        update(LoginChallenge)
        .where(
            LoginChallenge.user_id == user.id,
            LoginChallenge.used_at.is_(None),
            LoginChallenge.invalidated_at.is_(None),
        )
        .values(invalidated_at=now)
    )
    token, code = secrets.token_urlsafe(32), _new_code()
    db.add(
        LoginChallenge(
            user_id=user.id,
            token_hash=_hash_token(token),
            code_hash=_hash_code(user.email, code),
            created_at=now,
            expires_at=now + CODE_TTL,
            last_sent_at=now,
            sent_count=1 if email_now else 0,
            needs_totp=needs_totp,
            needs_email=needs_email,
            trusted_device_id=trusted_device.id if trusted_device else None,
        )
    )
    if email_now:
        _send_code(db, user, code)
    db.commit()
    return token


def _live_challenge(db: Session, raw_token: str | None, now: datetime) -> LoginChallenge:
    row = None
    if raw_token:
        row = db.scalar(
            select(LoginChallenge)
            .where(LoginChallenge.token_hash == _hash_token(raw_token))
            .with_for_update()
        )
    if (
        row is None
        or row.used_at is not None
        or row.invalidated_at is not None
        or now >= row.expires_at  # expiry excluded (SEC-POLICY-19)
    ):
        raise EXPIRED
    return row


def _require_email_step(row: LoginChallenge) -> None:
    """The emailed code comes after the two-factor step, never instead of it."""
    if not row.needs_email or (row.needs_totp and row.totp_verified_at is None):
        raise EXPIRED


def verify_totp(db: Session, raw_token: str | None, code: str) -> tuple[User, bool, int | None]:
    """The two-factor step of a pending login (D3: AUTH-TOTP-06/07, SEC-POLICY-09). Commits.

    Returns (user, done, trusted device id). `done` = the login is complete and the router
    creates the session; otherwise the emailed code is next, and it was just sent.
    Wrong app codes and wrong recovery codes share one count: 5 end this login, 10 within
    10 minutes restrict the account for 10 minutes.
    """
    now = utcnow()
    row = _live_challenge(db, raw_token, now)
    if not row.needs_totp or row.totp_verified_at is not None:
        raise EXPIRED
    user = db.get(User, row.user_id)
    if is_locked(db, user.email, TOTP_CODE):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Too many wrong codes. Try again in 10 minutes."
        )
    if not totp.verify_login_code(db, user, code):
        row.totp_failed_count += 1
        if row.totp_failed_count >= CODE_MAX_FAILURES:
            row.invalidated_at = now  # this login is over; the user starts again
        db.add(AuthFailure(email=user.email, kind=TOTP_CODE, created_at=now))
        db.commit()
        raise FieldError(
            "code",
            "That code is not right. Enter the current code from your app, or a recovery code.",
        )

    row.totp_verified_at = now
    close_expired_withdrawal(db, user)
    if user.account_state not in LOGIN_ELIGIBLE:  # changed while the login was pending
        row.invalidated_at = now
        db.commit()
        raise EXPIRED
    if row.needs_email:
        emailed = _new_code()
        row.code_hash = _hash_code(user.email, emailed)
        row.last_sent_at, row.sent_count = now, 1
        row.expires_at = now + CODE_TTL  # the emailed code gets its own 10 minutes
        _send_code(db, user, emailed)
        db.commit()
        return user, False, None
    row.used_at = now
    db.commit()
    return user, True, row.trusted_device_id


def resend_code(db: Session, raw_token: str | None) -> None:
    """Email a new code for the same pending login. The previous code stops working; the
    deadline and the count of wrong tries stay (SEC-POLICY-05/06/07). Commits."""
    now = utcnow()
    row = _live_challenge(db, raw_token, now)
    _require_email_step(row)
    if now < row.last_sent_at + ISSUE_INTERVAL or row.sent_count >= MAX_SENDS:
        raise TOO_MANY
    user = db.get(User, row.user_id)
    code = _new_code()
    row.code_hash = _hash_code(user.email, code)
    row.last_sent_at = now
    row.sent_count += 1
    _send_code(db, user, code)
    db.commit()


def verify_code(
    db: Session, raw_token: str | None, code: str, *, remember: bool
) -> tuple[User, TrustedDevice | None, str | None]:
    """Finish a pending login with the emailed code. Commits.

    Returns the user, and when `remember` is set the new trusted device with its raw cookie
    token. The router then creates the session.
    """
    now = utcnow()
    row = _live_challenge(db, raw_token, now)
    _require_email_step(row)
    user = db.get(User, row.user_id)
    if is_locked(db, user.email, LOGIN_CODE):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Too many wrong codes. Try again in 10 minutes."
        )
    if not secrets.compare_digest(row.code_hash, _hash_code(user.email, code.strip())):
        row.failed_count += 1
        if row.failed_count >= CODE_MAX_FAILURES:
            row.invalidated_at = now  # this login is over; the user starts again
        db.add(AuthFailure(email=user.email, kind=LOGIN_CODE, created_at=now))
        db.commit()
        raise FieldError("code", "That code is wrong. Check the newest email and try again.")

    row.used_at = now
    close_expired_withdrawal(db, user)
    if user.account_state not in LOGIN_ELIGIBLE:  # changed while the login was pending
        db.commit()
        raise EXPIRED
    device, device_token = None, None
    if remember:
        device_token = secrets.token_urlsafe(32)
        device = TrustedDevice(
            user_id=user.id,
            token_hash=_hash_token(device_token),
            created_at=now,
            expires_at=now + TRUST_TTL,
        )
        db.add(device)
    db.commit()
    return user, device, device_token
