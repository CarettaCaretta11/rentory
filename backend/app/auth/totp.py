"""Two-factor authentication: authenticator setup and recovery codes (D3). Owner: Dat.

This module covers turning TOTP on and off in the profile, checking a code at login
(`verify_login_code`; the login flow itself is in devices.py) and at re-authentication
(`check_reauth_code`, called by service.grant_reauth).

SRS: AUTH-TOTP-01..05/10, SEC-POLICY-05/08/09/10/16. Client QA #1: TOTP is optional for
everyone, so nothing here is mandatory for any role.
"""

import base64
import hashlib
import io
import secrets
from datetime import datetime, timedelta

import pyotp
import segno
from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException, status
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.auth.models import AuthFailure, RecoveryCode, TotpAuthenticator, User, UserSession
from app.auth.service import FieldError, consume_reauth, is_locked
from app.core.config import settings
from app.core.time import utcnow
from app.notifications.service import queue_email

SETUP_TTL = timedelta(minutes=10)  # SEC-POLICY-05: a pending registration expires
SETUP_MAX_FAILURES = 5  # SEC-POLICY-09: 5 failures end the process
STEP_SECONDS = 30  # SEC-POLICY-08
RECOVERY_CODE_COUNT = 10  # SEC-POLICY-10
RECOVERY_CODE_DIGITS = 8

REAUTH_TOTP_SETUP = "auth.totp.setup"  # re-auth actions; target = the user id
REAUTH_TOTP_DISABLE = "auth.totp.disable"
REAUTH_TOTP_RECOVERY = "auth.totp.recovery"

# AuthFailure.kind: a wrong app or recovery code, at login or at re-authentication. One
# shared count: 10 within 10 minutes restrict the account for 10 minutes (SEC-POLICY-09).
TOTP_CODE = "totp_code"

# Used only when ENV is dev or test and TOTP_ENC_KEY is not set, so local setups work.
_DEV_KEY = base64.urlsafe_b64encode(b"rentory-dev-only-totp-key-32byte")


def _fernet() -> Fernet:
    key = settings.totp_enc_key.encode() or (_DEV_KEY if settings.is_dev else b"")
    if not key:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Two-factor authentication is not set up on this server.",
        )
    return Fernet(key)


def _decrypt(secret_enc: str) -> str:
    try:
        return _fernet().decrypt(secret_enc.encode()).decode()
    except InvalidToken:  # the key changed: a server problem, never "wrong code" (SEC-POLICY-19)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Two-factor authentication is not available right now.",
        ) from None


def _hash_recovery_code(user_id: int, code: str) -> str:
    return hashlib.sha256(f"recovery:{user_id}:{code}".encode()).hexdigest()


def _code_matches(secret: str, code: object, now: datetime) -> bool:
    """True if `code` is the secret's code for the server's CURRENT step (SEC-POLICY-08)."""
    if not isinstance(code, str) or len(code) != 6 or not (code.isascii() and code.isdigit()):
        return False
    return pyotp.TOTP(secret, digits=6, interval=STEP_SECONDS).verify(
        code, for_time=now, valid_window=0
    )


def _row(db: Session, user_id: int, *, lock: bool = False) -> TotpAuthenticator | None:
    query = select(TotpAuthenticator).where(TotpAuthenticator.user_id == user_id)
    return db.scalar(query.with_for_update() if lock else query)


def _issue_recovery_codes(db: Session, user_id: int, now: datetime) -> list[str]:
    """Replace the user's recovery codes with a new set and return the plain codes."""
    db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user_id))
    codes: list[str] = []
    while len(codes) < RECOVERY_CODE_COUNT:
        code = f"{secrets.randbelow(10**RECOVERY_CODE_DIGITS):0{RECOVERY_CODE_DIGITS}d}"
        if code not in codes:
            codes.append(code)
    db.add_all(
        RecoveryCode(user_id=user_id, code_hash=_hash_recovery_code(user_id, c), created_at=now)
        for c in codes
    )
    return codes


def _notice(db: Session, user: User, subject: str, what: str) -> None:
    """AUTH-NOTICE-03: tell the owner about a TOTP or recovery-code change. No secrets."""
    queue_email(
        db,
        to_email=user.email,
        subject=f"[Rentory] {subject}",
        body=(
            f"{what}\n\n"
            "If this was you, you don't need to do anything. If it wasn't, someone else has "
            "access to your account: change your password and tell the Rentory team.\n"
        ),
    )


def is_enabled(db: Session, user_id: int) -> bool:
    row = _row(db, user_id)
    return row is not None and row.activated_at is not None


def verify_login_code(db: Session, user: User, code: str) -> bool:
    """Check the second factor at login or re-authentication (AUTH-TOTP-06/07,
    SEC-POLICY-08/10). Does not commit.

    Accepts the app's 6-digit code for the CURRENT 30 s step, once: a code that was already
    accepted is refused, also within its own step. Or one of the 8-digit recovery codes, which is
    spent by this call and reported to the owner by email.
    """
    now = utcnow()
    code = "".join(code.split())
    row = _row(db, user.id, lock=True)
    if row is None or row.activated_at is None:
        return False
    if len(code) == RECOVERY_CODE_DIGITS and code.isascii() and code.isdigit():
        recovery = db.scalar(
            select(RecoveryCode)
            .where(
                RecoveryCode.user_id == user.id,
                RecoveryCode.code_hash == _hash_recovery_code(user.id, code),
                RecoveryCode.used_at.is_(None),
            )
            .with_for_update()
        )
        if recovery is None:
            return False
        recovery.used_at = now
        _notice(
            db,
            user,
            "A recovery code was used",
            "A recovery code was just used on your Rentory account. Each code works "
            "once; you can get a new set under Profile > Two-factor authentication.",
        )
        return True
    step = int(now.timestamp()) // STEP_SECONDS
    if row.last_used_step is not None and step <= row.last_used_step:
        return False
    if not _code_matches(_decrypt(row.secret_enc), code, now):
        return False
    row.last_used_step, row.last_used_at = step, now
    return True


def check_reauth_code(db: Session, user: User, code: str | None) -> None:
    """The second factor of a re-authentication (SEC-POLICY-14). Called once the password
    was right. Does nothing for an account without two-factor authentication, so the first
    registration needs the password only. Commits when it records a wrong code.
    """
    if not is_enabled(db, user.id):
        return
    if is_locked(db, user.email, TOTP_CODE):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Too many wrong codes. Try again in 10 minutes."
        )
    if not code or not code.strip():
        raise FieldError(
            "totp_code", "Enter the code from your authenticator app, or a recovery code."
        )
    if not verify_login_code(db, user, code):
        db.add(AuthFailure(email=user.email, kind=TOTP_CODE, created_at=utcnow()))
        db.commit()
        raise FieldError(
            "totp_code",
            "That code is not right, or it was already used. Wait for the next code in your "
            "app, or use a recovery code.",
        )


def totp_status(db: Session, user: User) -> dict:
    row = _row(db, user.id)
    enabled = row is not None and row.activated_at is not None
    remaining = db.scalar(
        select(func.count())
        .select_from(RecoveryCode)
        .where(RecoveryCode.user_id == user.id, RecoveryCode.used_at.is_(None))
    )
    return {
        "enabled": enabled,
        "activated_at": row.activated_at if enabled else None,
        "recovery_codes_remaining": remaining if enabled else 0,
    }


def start_setup(db: Session, session: UserSession) -> dict:
    """Begin (or restart) a pending setup and return what the user scans. Commits.

    Needs re-auth (AUTH-TOTP-01). Only one pending setup exists per account: starting again
    replaces it with a new secret. 409 if TOTP is already on.
    """
    fernet = _fernet()  # fail before spending the re-auth grant
    user = db.get(User, session.user_id)
    consume_reauth(db, session, REAUTH_TOTP_SETUP, user.id)
    row = _row(db, user.id, lock=True)
    if row is not None and row.activated_at is not None:
        db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Two-factor authentication is already on. Turn it off first."
        )
    now = utcnow()
    secret = pyotp.random_base32()
    if row is None:
        row = TotpAuthenticator(
            user_id=user.id, secret_enc="", created_at=now, setup_expires_at=now
        )
        db.add(row)
    row.secret_enc = fernet.encrypt(secret.encode()).decode()
    row.created_at = now
    row.setup_expires_at = now + SETUP_TTL
    row.failed_count = 0
    db.commit()

    uri = pyotp.TOTP(secret, digits=6, interval=STEP_SECONDS).provisioning_uri(
        name=user.email, issuer_name="Rentory"
    )
    svg = io.BytesIO()
    segno.make(uri, error="m").save(svg, kind="svg", scale=4, border=2)
    return {
        "secret": secret,
        "otpauth_uri": uri,
        "qr_svg": svg.getvalue().decode(),
        "expires_at": row.setup_expires_at,
    }


def activate(db: Session, user: User, code: str) -> list[str]:
    """Turn TOTP on once a fresh code from the new app is verified (AUTH-TOTP-02). Commits.

    Returns the 10 recovery codes, shown this one time (AUTH-TOTP-05).
    """
    now = utcnow()
    row = _row(db, user.id, lock=True)
    if row is None or row.activated_at is not None:
        raise FieldError("code", "There is no setup in progress. Start again.")
    if now >= row.setup_expires_at:  # expiry excluded (SEC-POLICY-19)
        db.delete(row)
        db.commit()
        raise FieldError("code", "The setup expired. Start again.")
    if not _code_matches(_decrypt(row.secret_enc), code, now):
        row.failed_count += 1
        ended = row.failed_count >= SETUP_MAX_FAILURES
        if ended:
            db.delete(row)
        db.commit()
        if ended:
            raise FieldError("code", "Too many wrong codes. Start the setup again.")
        raise FieldError("code", "That code is not right. Enter the current code from your app.")

    row.activated_at = now
    row.last_used_step = int(now.timestamp()) // STEP_SECONDS  # the activating code is spent
    codes = _issue_recovery_codes(db, user.id, now)
    _notice(
        db,
        user,
        "Two-factor authentication was turned on",
        "Two-factor authentication was just turned on for your Rentory account.",
    )
    db.commit()
    return codes


def _refuse_if_staff_must_keep_it(db: Session, user: User) -> None:
    """S6: staff of a provider that requires two-factor authentication can't turn it off, or
    they would lose access to that provider."""
    from app.orgs.models import Membership, Organization, OrgKind, OrgStatus

    names = db.scalars(
        select(Organization.name)
        .join(Membership, Membership.organization_id == Organization.id)
        .where(
            Membership.user_id == user.id,
            Organization.kind == OrgKind.PROVIDER,
            Organization.status == OrgStatus.ACTIVE,
            Organization.require_totp.is_(True),
        )
        .order_by(Organization.name)
    ).all()
    if names:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{', '.join(names)} requires two-factor authentication for its staff, so it can't "
            "be turned off on your account. Ask the Provider Admin first.",
        )


def disable(db: Session, session: UserSession) -> None:
    """Turn TOTP off and discard the recovery codes (AUTH-TOTP-04). Needs re-auth. Commits."""
    user = db.get(User, session.user_id)
    consume_reauth(db, session, REAUTH_TOTP_DISABLE, user.id)
    _refuse_if_staff_must_keep_it(db, user)
    row = _row(db, user.id, lock=True)
    was_on = row is not None and row.activated_at is not None
    if row is not None:
        db.delete(row)
    db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
    if was_on:
        _notice(
            db,
            user,
            "Two-factor authentication was turned off",
            "Two-factor authentication was just turned off for your Rentory account.",
        )
    db.commit()


def reissue_recovery_codes(db: Session, session: UserSession) -> list[str]:
    """Replace the recovery codes; the old set stops working (AUTH-TOTP-10). Commits.

    Needs re-auth. Every other session of the account ends; the current one stays.
    """
    user = db.get(User, session.user_id)
    consume_reauth(db, session, REAUTH_TOTP_RECOVERY, user.id)
    if not is_enabled(db, user.id):
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Two-factor authentication is not on.")
    now = utcnow()
    codes = _issue_recovery_codes(db, user.id, now)
    db.execute(
        update(UserSession)
        .where(
            UserSession.user_id == user.id,
            UserSession.id != session.id,
            UserSession.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    _notice(
        db,
        user,
        "Your recovery codes were replaced",
        "The recovery codes of your Rentory account were just replaced, and your other "
        "devices were logged out. The old codes no longer work.",
    )
    db.commit()
    return codes
