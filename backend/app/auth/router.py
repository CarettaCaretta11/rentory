"""Auth endpoints. Owner: Dat.

Already here: /me, /logout and the DEV-ONLY /dev/login-as so everyone can work before real
login exists. Dat adds: signup (email code), login (+ TOTP, + new-device email), password
reset, TOTP setup, recovery codes, re-auth, session list.
"""

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import select

from app.auth import totp
from app.auth.deps import CurrentSession, CurrentUser, UntouchedSession
from app.auth.models import User
from app.auth.schemas import (
    LoginIn,
    NotificationSettingsIn,
    PasswordChangeIn,
    PasswordResetConfirmIn,
    PasswordResetRequestIn,
    ProfileIn,
    ReauthIn,
    RecoveryCodesOut,
    SessionOut,
    SignupCodeIn,
    SignupCompleteIn,
    SignupTicketOut,
    SignupVerifyIn,
    TotpActivateIn,
    TotpSetupOut,
    TotpStatusOut,
    UserOut,
)
from app.auth.service import (
    FieldError,
    change_password,
    complete_password_reset,
    complete_signup,
    create_session,
    grant_reauth,
    issue_signup_code,
    list_sessions,
    log_in,
    request_password_reset,
    revoke_own_session,
    revoke_session,
    session_deadline,
    update_profile,
    verify_signup_code,
)
from app.core.config import settings
from app.core.db import DbSession

router = APIRouter(prefix="/auth", tags=["auth"])
dev_router = APIRouter(prefix="/dev", tags=["dev only"])


def field_error(e: FieldError) -> HTTPException:
    """400 that names the field, so the frontend can show the message next to it."""
    return HTTPException(status.HTTP_400_BAD_REQUEST, {"field": e.field, "message": e.message})


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        httponly=True,  # not readable by JS (SEC-POLICY-18)
        secure=settings.cookie_secure,
        samesite="lax",
        max_age=settings.session_absolute_hours * 3600,
        path="/",
    )


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser) -> User:
    return user


@router.post("/login", response_model=UserOut)
def login(body: LoginIn, db: DbSession, response: Response) -> User:
    """Email + password. 401 with one generic message for any wrong input, 429 while the
    email is restricted after 5 failures (SEC-POLICY-11)."""
    user = log_in(db, body.email, body.password)
    set_session_cookie(response, create_session(db, user))
    return user


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(sess: CurrentSession, db: DbSession, response: Response) -> None:
    revoke_session(db, sess)  # server-side revoke, not just clearing the cookie (AUTH-SESSION-07)
    response.delete_cookie(settings.session_cookie_name, path="/")


@router.post("/reauth", status_code=status.HTTP_204_NO_CONTENT)
def reauth(body: ReauthIn, sess: UntouchedSession, db: DbSession) -> None:
    """Re-enter the password before ONE sensitive action on ONE target (SEC-POLICY-14).

    The grant lasts 5 minutes and is spent by `consume_reauth()` in the endpoint that does
    the action. Does not count as activity, so it never extends the session.
    """
    try:
        grant_reauth(db, sess, password=body.password, action=body.action, target=body.target)
    except FieldError as e:
        raise field_error(e) from None


@router.patch("/me", response_model=UserOut)
def edit_profile(body: ProfileIn, user: CurrentUser, db: DbSession) -> User:
    """Change my name and/or student ID. The email is fixed (AUTH-USER-04/12)."""
    try:
        return update_profile(db, user, name=body.name, student_id=body.student_id)
    except FieldError as e:
        raise field_error(e) from None


@router.put("/me/notification-settings", response_model=UserOut)
def notification_settings(body: NotificationSettingsIn, user: CurrentUser, db: DbSession) -> User:
    """Turn emails for ordinary notifications on or off (MAIL-PREF-01). Security and sign-in
    emails are always sent, and the notification tab always works (AUTH-NOTICE-05)."""
    user.email_notifications = body.email_notifications
    db.commit()
    return user


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
def password_change(body: PasswordChangeIn, sess: CurrentSession, db: DbSession) -> None:
    """Change my password. Needs re-auth first: action "auth.password.change", target = my
    user id; without it the answer is 403 "reauth_required". Logs out every other session
    and emails a notice (AUTH-USER-12, AUTH-NOTICE-03)."""
    try:
        change_password(db, sess, body.new_password)
    except FieldError as e:
        raise field_error(e) from None


@router.post("/password-reset", status_code=status.HTTP_202_ACCEPTED)
def password_reset_request(body: PasswordResetRequestIn, db: DbSession) -> None:
    """Forgot my password, step 1: email a one-time link (valid 10 min). The answer is the
    same 202 whether or not the address has an account (AUTH-USER-13)."""
    try:
        request_password_reset(db, body.email)
    except FieldError as e:
        raise field_error(e) from None


@router.post("/password-reset/confirm", status_code=status.HTTP_204_NO_CONTENT)
def password_reset_confirm(body: PasswordResetConfirmIn, db: DbSession) -> None:
    """Step 2: set the new password with the token from the link. Ends every session of the
    account and does not log the user in."""
    try:
        complete_password_reset(db, body.token, body.new_password)
    except FieldError as e:
        raise field_error(e) from None


@router.get("/sessions", response_model=list[SessionOut])
def sessions(sess: CurrentSession, db: DbSession) -> list[SessionOut]:
    """My live sessions, most recently active first. No IPs or locations (AUTH-SESSION-06)."""
    return [
        SessionOut(
            id=s.id,
            created_at=s.created_at,
            last_active_at=s.last_active_at,
            expires_at=session_deadline(s),
            current=s.id == sess.id,
        )
        for s in list_sessions(db, sess.user_id)
    ]


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def session_revoke(
    session_id: int, sess: CurrentSession, db: DbSession, response: Response
) -> None:
    """Log out one of my sessions. Another session needs re-auth first: action
    "auth.session.revoke", target = that session's id. My current one needs none."""
    if revoke_own_session(db, sess, session_id):
        response.delete_cookie(settings.session_cookie_name, path="/")


@router.post("/signup/code", status_code=status.HTTP_202_ACCEPTED)
def signup_code(body: SignupCodeIn, db: DbSession) -> None:
    """Step 1: email a code. Same 202 whether or not the email has an account (AUTH-USER-07)."""
    try:
        issue_signup_code(db, body.email)
    except FieldError as e:
        raise field_error(e) from None


@router.post("/signup/verify", response_model=SignupTicketOut)
def signup_verify(body: SignupVerifyIn, db: DbSession) -> SignupTicketOut:
    """Step 2: trade the emailed code for a signup ticket (single use, valid 10 min)."""
    try:
        ticket = verify_signup_code(db, body.email, body.code)
    except FieldError as e:
        raise field_error(e) from None
    return SignupTicketOut(signup_ticket=ticket)


@router.post("/signup/complete", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def signup_complete(body: SignupCompleteIn, db: DbSession, response: Response) -> User:
    """Step 3: create the account + personal org, then log the new user in (AUTH-USER-10)."""
    try:
        user = complete_signup(
            db,
            ticket=body.signup_ticket,
            name=body.name,
            student_id=body.student_id,
            password=body.password,
            accept_terms=body.accept_terms,
        )
    except FieldError as e:
        raise field_error(e) from None
    set_session_cookie(response, create_session(db, user))
    return user


# --- Two-factor authentication (D3). Setup only: login does not ask for a code yet. ---------


@router.get("/totp", response_model=TotpStatusOut)
def totp_status(user: CurrentUser, db: DbSession) -> dict:
    """Is two-factor authentication on for me, and how many recovery codes are left?"""
    return totp.totp_status(db, user)


@router.post("/totp/setup", response_model=TotpSetupOut)
def totp_setup(sess: CurrentSession, db: DbSession) -> dict:
    """Start setting up an authenticator app: returns the QR code and the manual key once.
    Needs re-auth first: action "auth.totp.setup", target = my user id. The setup stays
    pending for 10 minutes until /totp/activate confirms it (AUTH-TOTP-01/02)."""
    return totp.start_setup(db, sess)


@router.post("/totp/activate", response_model=RecoveryCodesOut)
def totp_activate(body: TotpActivateIn, user: CurrentUser, db: DbSession) -> RecoveryCodesOut:
    """Confirm the pending setup with the app's current code. Turns two-factor authentication
    on and returns the 10 recovery codes, shown this one time (AUTH-TOTP-02/05)."""
    try:
        return RecoveryCodesOut(recovery_codes=totp.activate(db, user, body.code))
    except FieldError as e:
        raise field_error(e) from None


@router.delete("/totp", status_code=status.HTTP_204_NO_CONTENT)
def totp_disable(sess: CurrentSession, db: DbSession) -> None:
    """Turn two-factor authentication off and discard the recovery codes. Needs re-auth
    first: action "auth.totp.disable", target = my user id (AUTH-TOTP-04)."""
    totp.disable(db, sess)


@router.post("/totp/recovery-codes", response_model=RecoveryCodesOut)
def totp_recovery_codes(sess: CurrentSession, db: DbSession) -> RecoveryCodesOut:
    """Replace my recovery codes; the old ones stop working and my other devices are logged
    out. Needs re-auth first: action "auth.totp.recovery", target = my user id (AUTH-TOTP-10)."""
    return RecoveryCodesOut(recovery_codes=totp.reissue_recovery_codes(db, sess))


@dev_router.get("/users", response_model=list[UserOut])
def dev_list_users(db: DbSession) -> list[User]:
    """DEV ONLY: list accounts for the dev login picker. Returns 404 outside dev."""
    if not settings.is_dev:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return list(db.scalars(select(User).order_by(User.id)))


@dev_router.post("/login-as/{user_id}", response_model=UserOut)
def dev_login_as(user_id: int, db: DbSession, response: Response) -> User:
    """DEV ONLY: log in as any seeded user without a password. Returns 404 outside dev."""
    if not settings.is_dev:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such user")
    set_session_cookie(response, create_session(db, user))
    return user
