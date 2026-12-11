"""Auth building blocks. Owner: Dat. Other areas: import from here, not from router.py."""

import hashlib
import secrets
from datetime import datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import HTTPException, status
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from zxcvbn import zxcvbn

from app.auth.models import (
    AccountState,
    AuthFailure,
    LoginChallenge,
    PasswordReset,
    ReauthGrant,
    SignupCode,
    SignupTicket,
    TrustedDevice,
    User,
    UserSession,
)
from app.core.config import settings
from app.core.time import utcnow
from app.notifications.service import queue_email
from app.orgs.service import create_personal_org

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


MAX_SESSIONS = 5  # per account (SEC-POLICY-13)


def create_session(db: Session, user: User, *, trusted_device_id: int | None = None) -> str:
    """Create a session and return the RAW token (goes into the cookie, never into the DB).

    At most MAX_SESSIONS live sessions per account: a login over the limit ends the session
    with the oldest last activity, then the oldest creation (SEC-POLICY-13, AUTH-SESSION-05).
    """
    now = utcnow()
    # Lock the user row so two logins at the same moment cannot both keep 5 other sessions.
    db.execute(select(User.id).where(User.id == user.id).with_for_update())
    idle = timedelta(minutes=settings.session_idle_minutes)
    live = db.scalars(
        select(UserSession)
        .where(
            UserSession.user_id == user.id,
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > now,
            UserSession.last_active_at > now - idle,
        )
        .order_by(UserSession.last_active_at, UserSession.created_at, UserSession.id)
    ).all()
    for oldest in live[: max(0, len(live) - MAX_SESSIONS + 1)]:
        oldest.revoked_at = now

    token = secrets.token_urlsafe(32)
    db.add(
        UserSession(
            token_hash=_hash_token(token),
            user_id=user.id,
            created_at=now,
            last_active_at=now,
            expires_at=now + timedelta(hours=settings.session_absolute_hours),
            trusted_device_id=trusted_device_id,
        )
    )
    db.commit()
    return token


def withdrawal_expired(user: User, now: datetime) -> bool:
    """True from the end of the 720 h grace period on (BR-ACCOUNT-02; expiry excluded)."""
    return (
        user.account_state == AccountState.WITHDRAWAL_PENDING
        and user.withdrawal_deadline is not None
        and now >= user.withdrawal_deadline
    )


def close_expired_withdrawal(db: Session, user: User | None) -> None:
    """From the deadline on the account is Deletion in progress: no login, no password
    reset, no recovery (AUTH-USER-20). Checked whenever the account is looked up for
    those, so no timed job is needed. Does not commit."""
    if user is not None and withdrawal_expired(user, utcnow()):
        user.account_state = AccountState.DELETION_IN_PROGRESS
        db.flush()


def resolve_session(
    db: Session, token: str, *, touch: bool = True, restricted: bool = False
) -> UserSession | None:
    """Return the live session for a raw token, or None if unknown/revoked/expired.

    Deadlines: start included, expiry excluded (SEC-POLICY-19).
    `touch=False` for background polling, which must NOT extend the idle timer.
    `restricted=True` also accepts an account that is Withdrawal pending and still inside
    its grace period: only the few endpoints such a user may call pass it (AUTH-USER-18).
    """
    sess = db.scalar(select(UserSession).where(UserSession.token_hash == _hash_token(token)))
    if sess is None or sess.revoked_at is not None:
        return None
    now = utcnow()
    idle_deadline = sess.last_active_at + timedelta(minutes=settings.session_idle_minutes)
    if now >= sess.expires_at or now >= idle_deadline:
        return None
    user = db.get(User, sess.user_id)
    if user is None:
        return None
    if user.account_state != AccountState.ACTIVE:
        pending = user.account_state == AccountState.WITHDRAWAL_PENDING
        if not (restricted and pending and not withdrawal_expired(user, now)):
            return None
    if touch:
        sess.last_active_at = now
        db.commit()
    return sess


def end_pending_logins(db: Session, user_id: int) -> None:
    """A login still waiting for its emailed code stops working when the password or the
    account state changes meanwhile (AUTH-SESSION-09). Does not commit."""
    db.execute(
        update(LoginChallenge)
        .where(
            LoginChallenge.user_id == user_id,
            LoginChallenge.used_at.is_(None),
            LoginChallenge.invalidated_at.is_(None),
        )
        .values(invalidated_at=utcnow())
    )


def end_device_trust(db: Session, user_id: int) -> None:
    """Forget every remembered browser of the account and end its pending logins: after a
    password reset (AUTH-USER-13) and when the account is deleted (AUTH-USER-17). The caller
    ends the sessions. Does not commit."""
    db.execute(
        update(TrustedDevice)
        .where(TrustedDevice.user_id == user_id, TrustedDevice.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )
    end_pending_logins(db, user_id)


def revoke_session(db: Session, sess: UserSession) -> None:
    sess.revoked_at = utcnow()
    db.commit()


# --- Login (AUTH-SESSION-02/03, SEC-POLICY-11) ---------------------------------------------

PASSWORD = "password"  # AuthFailure.kind: one wrong password (login now, re-auth in D4)
PASSWORD_LOCK = "password_lock"  # AuthFailure.kind: marks the start of a 60 s restriction
PASSWORD_WINDOW = timedelta(minutes=15)
PASSWORD_MAX_FAILURES = 5
PASSWORD_LOCK_DURATION = timedelta(seconds=60)
# Verified when the email has no account, so both cases take the same time to answer.
_DUMMY_HASH = _hasher.hash("no account has this password")


def check_password_limited(db: Session, email: str, user: User | None, password: str) -> bool:
    """Verify a password under the SEC-POLICY-11 limit. Shared by login and re-auth (D4).

    Wrong passwords are counted per email over 15 min, whether or not the email has an
    account. The 5th one starts a 60 s restriction; requests during it get a 429 before
    anything is checked or recorded, so they cannot extend it. Once it ends, that batch no
    longer counts. Commits when it records a failure.
    """
    now = utcnow()
    mine = AuthFailure.email == email
    last_lock = db.scalar(
        select(func.max(AuthFailure.created_at)).where(mine, AuthFailure.kind == PASSWORD_LOCK)
    )
    if last_lock is not None and now < last_lock + PASSWORD_LOCK_DURATION:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed attempts. Try again in a minute."
        )

    stored = user.password_hash if user is not None else None
    if verify_password(stored or _DUMMY_HASH, password) and stored is not None:
        return True

    since = now - PASSWORD_WINDOW
    if last_lock is not None:
        since = max(since, last_lock)  # failures before the last restriction are excluded
    earlier = db.scalar(
        select(func.count())
        .select_from(AuthFailure)
        .where(mine, AuthFailure.kind == PASSWORD, AuthFailure.created_at > since)
    )
    db.add(AuthFailure(email=email, kind=PASSWORD, created_at=now))
    if earlier + 1 >= PASSWORD_MAX_FAILURES:
        db.add(AuthFailure(email=email, kind=PASSWORD_LOCK, created_at=now))
        if user is not None:  # AUTH-NOTICE-03: tell the owner about the restriction
            queue_email(
                db,
                to_email=email,
                subject="[Rentory] Too many failed login attempts",
                body=(
                    "Someone entered a wrong password for your Rentory account 5 times, so "
                    "password checks for it are paused for 60 seconds.\n\n"
                    "Sessions that are already logged in keep working. If this wasn't you, "
                    "you don't need to do anything.\n"
                ),
            )
    db.commit()
    return False


def clear_password_failures(db: Session, email: str) -> None:
    """A full successful login or re-auth resets the count (SEC-POLICY-11). Does not commit."""
    db.execute(
        delete(AuthFailure).where(
            AuthFailure.email == email, AuthFailure.kind.in_([PASSWORD, PASSWORD_LOCK])
        )
    )


LOGIN_ELIGIBLE = (AccountState.ACTIVE, AccountState.WITHDRAWAL_PENDING)


def log_in(db: Session, raw_email: str, password: str) -> User:
    """Check email + password and return the user. The router then creates the session.

    Unknown email, wrong password and an account that is not active all get the same 401,
    so the answer never reveals whether an email is registered. Commits.

    A Withdrawal-pending account may log in until its deadline; its session only reaches
    the restricted endpoints (see resolve_session, AUTH-USER-18).
    """
    wrong = HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong email or password.")
    email = normalize_email(raw_email)
    if len(email) > 254:  # longer than any stored email, and than auth_failures.email
        raise wrong
    user = db.scalar(select(User).where(User.email == email))
    close_expired_withdrawal(db, user)
    if user is not None and user.account_state not in LOGIN_ELIGIBLE:
        user = None
    if not check_password_limited(db, email, user, password):
        raise wrong
    clear_password_failures(db, email)
    db.commit()
    return user


# --- Signup field validation (BR-ACCOUNT-01, SEC-POLICY-02/03) -----------------------------


class FieldError(ValueError):
    """One input field failed validation. The router turns it into a 400 for that field."""

    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field
        self.message = message


def clean_name(raw: str) -> str:
    name = raw.strip()
    if not 1 <= len(name) <= 30:
        raise FieldError("name", "Name must be 1 to 30 characters.")
    return name


def clean_student_id(raw: str) -> str:
    student_id = raw.strip()
    if not 1 <= len(student_id) <= 20:
        raise FieldError("student_id", "Student ID must be 1 to 20 characters.")
    return student_id


def validate_password(password: str, *, email: str, name: str) -> None:
    """Raise FieldError unless the password meets SEC-POLICY-02/03. Also used by D6 and D8.

    No composition rules, no trimming, no case changes: the password is checked as typed.
    """
    if not 12 <= len(password) <= 128:  # len() counts Unicode code points
        raise FieldError("password", "Use 12 to 128 characters.")
    if password.isdigit():
        raise FieldError("password", "A password can't be digits only. Add some words.")

    local_part = normalize_email(email).partition("@")[0]
    folded_name = name.strip().casefold()
    personal = [p for p in {local_part, folded_name, *folded_name.split()} if len(p) >= 3]
    result = zxcvbn(password, user_inputs=personal, max_length=128)

    lowered = password.casefold()
    uses_personal = any(m.get("dictionary_name") == "user_inputs" for m in result["sequence"])
    if uses_personal or any(p in lowered for p in personal):
        raise FieldError("password", "Don't use your name or email address in your password.")
    if result["score"] < 2:
        hint = result["feedback"]["warning"] or "This password is too easy to guess."
        raise FieldError("password", f"{hint} Add another uncommon word or two.")


# --- Signup flow (AUTH-USER-07..10, SEC-POLICY-05/06/07) -----------------------------------

TERMS_VERSION = "2026-11-24"  # bump when the Terms / Privacy Policy text changes
CODE_TTL = timedelta(minutes=10)  # SEC-POLICY-05
TICKET_TTL = timedelta(minutes=10)  # SEC-POLICY-05: a confirmed email stays usable 10 min
ISSUE_INTERVAL = timedelta(seconds=60)  # SEC-POLICY-06
ISSUE_WINDOW = timedelta(minutes=60)
ISSUE_MAX_PER_WINDOW = 3
CODE_MAX_FAILURES = 5  # SEC-POLICY-07: ends the process
LOCK_FAILURES = 10  # SEC-POLICY-07: this many failures inside LOCK_WINDOW...
LOCK_WINDOW = timedelta(minutes=10)
LOCK_DURATION = timedelta(minutes=10)  # ...restrict the email for this long
SIGNUP_CODE = "signup_code"  # AuthFailure.kind


def _hash_code(email: str, code: str) -> str:
    return _hash_token(f"{email}:{code}")


def is_locked(db: Session, email: str, kind: str) -> bool:
    """True while `email` is restricted after 10 failures of `kind` within 10 min.

    Attempts during the restriction are refused before they are recorded, so they cannot
    extend it (SEC-POLICY-07).
    """
    now = utcnow()
    times = db.scalars(
        select(AuthFailure.created_at)
        .where(AuthFailure.email == email, AuthFailure.kind == kind)
        .order_by(AuthFailure.created_at.desc())
        .limit(LOCK_FAILURES)
    ).all()
    if len(times) < LOCK_FAILURES:
        return False
    newest, oldest = times[0], times[-1]
    return newest - oldest <= LOCK_WINDOW and now < newest + LOCK_DURATION


def issue_signup_code(db: Session, raw_email: str) -> None:
    """Email a 6-digit registration code. Commits.

    Behaves the same whether or not the email already has an account (AUTH-USER-07): the same
    rate limit applies and a row is written either way; an existing account just gets a
    "you already have an account" email instead of a usable code.
    """
    email = normalize_email(raw_email)
    if not is_allowed_email(email):
        raise FieldError("email", "Use your KAIST email address (@kaist.ac.kr).")
    now = utcnow()
    recent = db.scalars(
        select(SignupCode)
        .where(SignupCode.email == email, SignupCode.created_at > now - ISSUE_WINDOW)
        .order_by(SignupCode.id.desc())
    ).all()
    too_soon = bool(recent) and recent[0].created_at > now - ISSUE_INTERVAL
    if too_soon or len(recent) >= ISSUE_MAX_PER_WINDOW:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Please wait before requesting another code."
        )

    # A resend inside a live process keeps its deadline and its failure count
    # (SEC-POLICY-05/07) and invalidates the previous code (SEC-POLICY-06).
    previous = recent[0] if recent else None
    live = (
        previous is not None
        and previous.used_at is None
        and previous.invalidated_at is None
        and now < previous.expires_at
    )
    if live:
        previous.invalidated_at = now

    code = f"{secrets.randbelow(1_000_000):06d}"
    registered = db.scalar(select(User.id).where(User.email == email)) is not None
    db.add(
        SignupCode(
            email=email,
            code_hash=_hash_code(email, code),
            created_at=now,
            expires_at=previous.expires_at if live else now + CODE_TTL,
            failed_count=previous.failed_count if live else 0,
            invalidated_at=now if registered else None,  # never usable for an existing account
        )
    )
    if registered:
        queue_email(
            db,
            to_email=email,
            subject="[Rentory] You already have an account",
            body=(
                "Someone tried to sign up for Rentory with this email address, but it already "
                f"has an account.\n\nLog in here: {settings.frontend_url}/login\n\n"
                "If this wasn't you, you can ignore this email.\n"
            ),
        )
    else:
        queue_email(
            db,
            to_email=email,
            subject="[Rentory] Your sign-up code",
            body=(
                f"Your Rentory sign-up code is: {code}\n\n"
                "It expires in 10 minutes. If you didn't ask for it, you can ignore this email.\n"
            ),
        )
    db.commit()


def verify_signup_code(db: Session, raw_email: str, code: str) -> str:
    """Check an emailed code and return a single-use signup ticket (raw token). Commits."""
    email = normalize_email(raw_email)
    if is_locked(db, email, SIGNUP_CODE):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Too many wrong codes. Try again in 10 minutes."
        )
    now = utcnow()
    row = db.scalar(
        select(SignupCode)
        .where(SignupCode.email == email)
        .order_by(SignupCode.id.desc())
        .limit(1)
        .with_for_update()
    )
    invalid = FieldError("code", "That code is wrong or has expired. Request a new one.")
    if (
        row is None
        or row.used_at is not None
        or row.invalidated_at is not None
        or now >= row.expires_at  # expiry excluded (SEC-POLICY-19)
    ):
        raise invalid
    if not secrets.compare_digest(row.code_hash, _hash_code(email, code.strip())):
        row.failed_count += 1
        if row.failed_count >= CODE_MAX_FAILURES:
            row.invalidated_at = now  # the process is over; the user must request a new code
        db.add(AuthFailure(email=email, kind=SIGNUP_CODE, created_at=now))
        db.commit()
        raise invalid

    row.used_at = now
    ticket = secrets.token_urlsafe(32)
    db.add(SignupTicket(email=email, token_hash=_hash_token(ticket), expires_at=now + TICKET_TTL))
    db.commit()
    return ticket


def complete_signup(
    db: Session,
    *,
    ticket: str,
    name: str,
    student_id: str,
    password: str,
    accept_terms: bool,
) -> User:
    """Create the account and its personal org in ONE transaction (AUTH-USER-09). Commits.

    The ticket is consumed only on success, so a user can fix a field and retry within its
    10 minutes, but it can never create two accounts (AUTH-USER-08).
    """
    now = utcnow()
    t = db.scalar(
        select(SignupTicket).where(SignupTicket.token_hash == _hash_token(ticket)).with_for_update()
    )
    if t is None or t.used_at is not None or now >= t.expires_at:
        raise FieldError("signup_ticket", "Your sign-up session expired. Please start again.")
    if not accept_terms:  # client QA #5
        raise FieldError(
            "accept_terms", "You need to agree to the Terms of Service and Privacy Policy."
        )
    name = clean_name(name)
    student_id = clean_student_id(student_id)
    validate_password(password, email=t.email, name=name)

    taken = HTTPException(status.HTTP_409_CONFLICT, "This email already has an account.")
    if db.scalar(select(User.id).where(User.email == t.email)) is not None:
        raise taken
    user = User(
        email=t.email,
        name=name,
        student_id=student_id,
        password_hash=hash_password(password),
        terms_version=TERMS_VERSION,
        terms_accepted_at=now,
    )
    db.add(user)
    try:
        db.flush()
        create_personal_org(db, user)
        t.used_at = now
        db.commit()
    except IntegrityError:  # two requests raced for the same email
        db.rollback()
        raise taken from None
    return user


# --- Re-authentication for sensitive actions (SEC-POLICY-14, AUTH-SESSION-10/12) -----------

REAUTH_TTL = timedelta(minutes=5)


def grant_reauth(
    db: Session,
    session: UserSession,
    *,
    password: str,
    action: str,
    target: str,
    totp_code: str | None = None,
) -> None:
    """Check the password again and record a grant for this session + action + target. Commits.

    An account with two-factor authentication on must also give its app code or a recovery
    code (SEC-POLICY-14: password and registered MFA); see totp.check_reauth_code.
    Wrong passwords share the login failure count and its 60 s restriction (SEC-POLICY-11).
    Nothing here touches the session's activity or expiry times (AUTH-SESSION-12).
    """
    user = db.get(User, session.user_id)
    if not check_password_limited(db, user.email, user, password):
        raise FieldError("password", "Wrong password.")
    from app.auth import totp  # imported here: totp.py imports this module

    totp.check_reauth_code(db, user, totp_code)
    clear_password_failures(db, user.email)
    now = utcnow()
    db.add(
        ReauthGrant(
            session_id=session.id,
            action=action,
            target=target,
            created_at=now,
            expires_at=now + REAUTH_TTL,
        )
    )
    db.commit()


def consume_reauth(db: Session, session: UserSession, action: str, target: str | int) -> None:
    """Call this right before a sensitive write. Other areas: this is the function to import.

        consume_reauth(db, sess, "org.application.approve", application.id)

    Raises HTTPException(403, "reauth_required") unless this session re-authenticated for
    exactly this action + target in the last 5 minutes. A grant works once: it is marked used
    here. Does NOT commit, so it is saved by the same commit as your write (and if your write
    rolls back, the grant is still usable).
    """
    now = utcnow()
    grant = db.scalar(
        select(ReauthGrant)
        .where(
            ReauthGrant.session_id == session.id,
            ReauthGrant.action == action,
            ReauthGrant.target == str(target),
            ReauthGrant.used_at.is_(None),
            ReauthGrant.expires_at > now,  # expiry excluded (SEC-POLICY-19)
        )
        .order_by(ReauthGrant.id.desc())
        .limit(1)
        .with_for_update()
    )
    if grant is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "reauth_required")
    grant.used_at = now
    db.flush()


# --- Profile, password change and session list (D6) ----------------------------------------

REAUTH_PASSWORD_CHANGE = "auth.password.change"  # re-auth action; target = the user id
REAUTH_SESSION_REVOKE = "auth.session.revoke"  # re-auth action; target = the session id


def update_profile(db: Session, user: User, *, name: str | None, student_id: str | None) -> User:
    """Change the name and/or student ID with the signup rules (AUTH-USER-12, BR-ACCOUNT-01).

    A field left out (None) is not changed. Email, roles and state can never be changed here
    (AUTH-USER-04). Commits.
    """
    if name is not None:
        user.name = clean_name(name)
    if student_id is not None:
        user.student_id = clean_student_id(student_id)
    db.commit()
    return user


def change_password(db: Session, session: UserSession, new_password: str) -> None:
    """Change the session owner's password (AUTH-USER-12). Commits.

    Order matters. The strength check comes first and needs no re-auth, because it reveals
    nothing. Re-auth comes before the "must differ from the current one" check, because that
    check would otherwise let anyone holding a session test guesses of the current password.
    If that check fails the grant is rolled back, so the user can fix the field and retry.
    """
    user = db.get(User, session.user_id)
    try:
        validate_password(new_password, email=user.email, name=user.name)
    except FieldError as e:
        raise FieldError("new_password", e.message) from None
    consume_reauth(db, session, REAUTH_PASSWORD_CHANGE, user.id)
    if verify_password(user.password_hash, new_password):
        db.rollback()  # un-spend the re-auth grant: the user may correct the field and retry
        raise FieldError("new_password", "The new password must be different from the current one.")

    now = utcnow()
    user.password_hash = hash_password(new_password)
    # Every OTHER session ends; the one that made the change stays (docs/tasks/dat.md, D6).
    db.execute(
        update(UserSession)
        .where(
            UserSession.user_id == user.id,
            UserSession.id != session.id,
            UserSession.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    end_pending_logins(db, user.id)  # AUTH-SESSION-09
    queue_email(  # AUTH-NOTICE-03; never put a password or a link that logs in into it
        db,
        to_email=user.email,
        subject="[Rentory] Your password was changed",
        body=(
            "The password of your Rentory account was just changed, and every other device "
            "was logged out.\n\n"
            "If this was you, you don't need to do anything. If it wasn't, someone else has "
            "access to your account: tell the Rentory team right away.\n"
        ),
    )
    db.commit()


def session_deadline(sess: UserSession) -> datetime:
    """When the session ends if it is not used again: idle timeout or absolute limit."""
    idle_deadline = sess.last_active_at + timedelta(minutes=settings.session_idle_minutes)
    return min(sess.expires_at, idle_deadline)


def list_sessions(db: Session, user_id: int) -> list[UserSession]:
    """The user's live sessions, most recently active first (AUTH-SESSION-06)."""
    now = utcnow()
    rows = db.scalars(
        select(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .order_by(UserSession.last_active_at.desc(), UserSession.id.desc())
    ).all()
    return [s for s in rows if now < session_deadline(s)]


def revoke_own_session(db: Session, current: UserSession, session_id: int) -> bool:
    """Revoke one of the user's own sessions. Returns True if it was the current one. Commits.

    Unknown, already ended and other people's sessions all get the same 404. Ending another
    session needs re-auth (AUTH-SESSION-06, SEC-POLICY-14); ending the current one is a plain
    logout and does not (AUTH-SESSION-07).
    """
    target = db.get(UserSession, session_id)
    if (
        target is None
        or target.user_id != current.user_id
        or target.revoked_at is not None
        or utcnow() >= session_deadline(target)
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Session not found")
    if target.id != current.id:
        consume_reauth(db, current, REAUTH_SESSION_REVOKE, target.id)
    target.revoked_at = utcnow()
    db.commit()
    return target.id == current.id


# --- Password reset (D8: AUTH-USER-13, SEC-POLICY-05/06) -----------------------------------

RESET_TTL = timedelta(minutes=10)  # SEC-POLICY-05
RESET_ELIGIBLE = (AccountState.ACTIVE, AccountState.WITHDRAWAL_PENDING)  # AUTH-USER-13


def request_password_reset(db: Session, raw_email: str) -> None:
    """Email a one-time reset link if the address has an eligible account. Commits.

    The caller always answers the same way: unknown addresses and accounts that cannot be
    reset get no email, but are rate limited exactly like real ones, so neither the answer
    nor the limit shows whether an address is registered.
    """
    email = normalize_email(raw_email)
    if len(email) > 254 or not is_allowed_email(email):
        raise FieldError("email", "Use your KAIST email address (@kaist.ac.kr).")
    now = utcnow()
    recent = db.scalars(
        select(PasswordReset)
        .where(PasswordReset.email == email, PasswordReset.created_at > now - ISSUE_WINDOW)
        .order_by(PasswordReset.id.desc())
    ).all()
    too_soon = bool(recent) and recent[0].created_at > now - ISSUE_INTERVAL
    if too_soon or len(recent) >= ISSUE_MAX_PER_WINDOW:  # SEC-POLICY-06, same limits as signup
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Please wait before requesting another link."
        )
    for old in recent:  # reissuing invalidates the existing proof (SEC-POLICY-06)
        if old.used_at is None and old.invalidated_at is None:
            old.invalidated_at = now

    user = db.scalar(select(User).where(User.email == email))
    close_expired_withdrawal(db, user)  # AUTH-USER-20: no reset from the deadline on
    eligible = user is not None and user.account_state in RESET_ELIGIBLE
    token = secrets.token_urlsafe(32)
    link = f"{settings.frontend_url}/reset-password?token={token}"
    db.add(
        PasswordReset(
            email=email,
            user_id=user.id if eligible else None,
            token_hash=_hash_token(token),
            created_at=now,
            expires_at=now + RESET_TTL,
        )
    )
    if eligible:
        queue_email(  # AUTH-NOTICE-02: service, purpose, link and expiry; no other secret
            db,
            to_email=email,
            subject="[Rentory] Reset your password",
            body=(
                "Someone asked to reset the password of your Rentory account.\n\n"
                f"Choose a new password here: {link}\n\n"
                "The link works once and expires in 10 minutes. If you didn't ask for it, you "
                "can ignore this email; your password stays the same.\n"
            ),
        )
    db.commit()


def complete_password_reset(db: Session, token: str, new_password: str) -> None:
    """Set a new password with a reset link. Does NOT log the user in (AUTH-USER-13). Commits.

    The link is spent only on success, so a refused password can be corrected and resent.
    Every session of the account ends, and the owner is told by email (AUTH-NOTICE-03).
    """
    now = utcnow()
    invalid = FieldError("token", "This reset link is invalid or has expired. Request a new one.")
    row = db.scalar(
        select(PasswordReset)
        .where(PasswordReset.token_hash == _hash_token(token))
        .with_for_update()
    )
    if (
        row is None
        or row.user_id is None
        or row.used_at is not None
        or row.invalidated_at is not None
        or now >= row.expires_at  # expiry excluded (SEC-POLICY-19)
    ):
        raise invalid
    user = db.get(User, row.user_id)
    close_expired_withdrawal(db, user)
    if user is None or user.account_state not in RESET_ELIGIBLE:
        raise invalid
    try:
        validate_password(new_password, email=user.email, name=user.name)
    except FieldError as e:
        raise FieldError("new_password", e.message) from None

    user.password_hash = hash_password(new_password)
    row.used_at = now
    end_device_trust(db, user.id)  # remembered browsers are forgotten too (AUTH-USER-13)
    db.execute(
        update(UserSession)
        .where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    queue_email(
        db,
        to_email=user.email,
        subject="[Rentory] Your password was changed",
        body=(
            "The password of your Rentory account was just reset with an emailed link, and "
            "every device was logged out.\n\n"
            "If this was you, log in with your new password. If it wasn't, someone else has "
            "access to your email: tell the Rentory team right away.\n"
        ),
    )
    db.commit()
