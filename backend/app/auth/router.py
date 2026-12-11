"""Auth endpoints. Owner: Dat.

Already here: /me, /logout and the DEV-ONLY /dev/login-as so everyone can work before real
login exists. Dat adds: signup (email code), login (+ TOTP, + new-device email), password
reset, TOTP setup, recovery codes, re-auth, session list.
"""

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.auth import devices, totp, withdrawal
from app.auth.deps import (
    CurrentSession,
    CurrentUser,
    RestrictedSession,
    RestrictedUser,
    UntouchedSession,
)
from app.auth.models import User
from app.auth.schemas import (
    LoginIn,
    LoginStepOut,
    LoginTotpIn,
    LoginVerifyIn,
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
    TrustedDeviceOut,
    UserOut,
    WithdrawalCheck,
)
from app.auth.service import (
    CODE_TTL,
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
def me(user: RestrictedUser) -> User:
    """Also answers for an account that is being deleted (`account_state`), so the app can
    show the "keep my account" page. Every other endpoint refuses such an account."""
    return user


def _cookie(response: Response, key: str, value: str, max_age: int) -> None:
    response.set_cookie(
        key=key,
        value=value,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        max_age=max_age,
        path="/",
    )


@router.post("/login", response_model=UserOut, responses={202: {"model": LoginStepOut}})
def login(body: LoginIn, request: Request, db: DbSession, response: Response):
    """Email + password. 401 with one generic message for any wrong input, 429 while the
    email is restricted after 5 failures (SEC-POLICY-11).

    200 with the user: logged in. 202 `{"step": "totp"}`: the account has two-factor
    authentication; send the app's code to POST /auth/login/totp. 202 `{"step":
    "email_code"}`: this browser is not remembered, so a 6-digit code was emailed; finish
    with POST /auth/login/verify (AUTH-SESSION-08).
    """
    user = log_in(db, body.email, body.password)
    device = devices.find_trusted_device(db, user.id, request.cookies.get(devices.TRUSTED_COOKIE))
    needs_email = settings.new_device_email_check and device is None
    needs_totp = totp.is_enabled(db, user.id)  # never skipped, also on a remembered browser
    if needs_totp or needs_email:
        token = devices.start_challenge(
            db, user, needs_totp=needs_totp, needs_email=needs_email, trusted_device=device
        )
        step = LoginStepOut(step="totp" if needs_totp else "email_code")
        pending = JSONResponse(step.model_dump(), status.HTTP_202_ACCEPTED)
        # Long enough for both steps; the server enforces each step's own 10 minutes.
        _cookie(pending, devices.PENDING_COOKIE, token, 2 * int(CODE_TTL.total_seconds()))
        return pending
    set_session_cookie(
        response, create_session(db, user, trusted_device_id=device.id if device else None)
    )
    return user


@router.post("/login/totp", response_model=UserOut, responses={202: {"model": LoginStepOut}})
def login_totp(body: LoginTotpIn, request: Request, db: DbSession, response: Response):
    """Two-factor step of a login: the 6-digit code from the authenticator app, or an 8-digit
    recovery code (each works once). 200 with the user: logged in. 202 `{"step":
    "email_code"}`: this browser is not remembered, so a code was emailed next. 400 on a wrong
    code, 401 once the pending login is over, 429 after 10 wrong codes in 10 min."""
    try:
        user, done, device_id = devices.verify_totp(
            db, request.cookies.get(devices.PENDING_COOKIE), body.code
        )
    except FieldError as e:
        raise field_error(e) from None
    if not done:
        return JSONResponse(LoginStepOut().model_dump(), status.HTTP_202_ACCEPTED)
    set_session_cookie(response, create_session(db, user, trusted_device_id=device_id))
    response.delete_cookie(devices.PENDING_COOKIE, path="/")
    return user


@router.post("/login/verify", response_model=UserOut)
def login_verify(body: LoginVerifyIn, request: Request, db: DbSession, response: Response) -> User:
    """Finish a login with the emailed code. `remember` trusts this browser for 90 days, so
    later logins from it skip the code (never the password). 400 on a wrong code, 401 once the
    pending login is over (10 min, or 5 wrong codes), 429 after 10 wrong codes in 10 min."""
    try:
        user, device, device_token = devices.verify_code(
            db, request.cookies.get(devices.PENDING_COOKIE), body.code, remember=body.remember
        )
    except FieldError as e:
        raise field_error(e) from None
    set_session_cookie(
        response, create_session(db, user, trusted_device_id=device.id if device else None)
    )
    response.delete_cookie(devices.PENDING_COOKIE, path="/")
    if device_token:
        _cookie(
            response, devices.TRUSTED_COOKIE, device_token, int(devices.TRUST_TTL.total_seconds())
        )
    return user


@router.post("/login/resend", status_code=status.HTTP_204_NO_CONTENT)
def login_resend(request: Request, db: DbSession) -> None:
    """Email a new code for the pending login; the previous one stops working. 429 within 60 s
    of the last one or after 3 codes (SEC-POLICY-06)."""
    devices.resend_code(db, request.cookies.get(devices.PENDING_COOKIE))


@router.get("/trusted-devices", response_model=list[TrustedDeviceOut])
def trusted_devices(request: Request, user: CurrentUser, db: DbSession) -> list[TrustedDeviceOut]:
    """The browsers I chose to remember, newest first."""
    here = devices.find_trusted_device(db, user.id, request.cookies.get(devices.TRUSTED_COOKIE))
    return [
        TrustedDeviceOut(
            id=d.id,
            created_at=d.created_at,
            expires_at=d.expires_at,
            current=here is not None and d.id == here.id,
        )
        for d in devices.list_devices(db, user.id)
    ]


@router.delete("/trusted-devices/{device_id}", status_code=status.HTTP_204_NO_CONTENT)
def trusted_device_revoke(
    device_id: int, sess: CurrentSession, db: DbSession, response: Response
) -> None:
    """Stop remembering a browser. Needs re-auth first: action "auth.device.revoke", target =
    the device id. The sessions started with that browser end too (AUTH-SESSION-08)."""
    if devices.revoke_device(db, sess, device_id):
        response.delete_cookie(settings.session_cookie_name, path="/")


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(sess: RestrictedSession, db: DbSession, response: Response) -> None:
    revoke_session(db, sess)  # server-side revoke, not just clearing the cookie (AUTH-SESSION-07)
    response.delete_cookie(settings.session_cookie_name, path="/")


@router.post("/reauth", status_code=status.HTTP_204_NO_CONTENT)
def reauth(body: ReauthIn, sess: UntouchedSession, db: DbSession) -> None:
    """Re-enter the password before ONE sensitive action on ONE target (SEC-POLICY-14).
    An account with two-factor authentication on also sends `totp_code`: the app's code
    or a recovery code. Without it the answer is 400 with field "totp_code".

    The grant lasts 5 minutes and is spent by `consume_reauth()` in the endpoint that does
    the action. Does not count as activity, so it never extends the session.
    """
    try:
        grant_reauth(
            db,
            sess,
            password=body.password,
            action=body.action,
            target=body.target,
            totp_code=body.totp_code,
        )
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


@router.get("/withdrawal", response_model=WithdrawalCheck)
def withdrawal_check(user: CurrentUser, db: DbSession) -> WithdrawalCheck:
    """What deleting my account would do, and what blocks it right now (AUTH-USER-15/16)."""
    return withdrawal.check(db, user)


@router.post("/withdrawal", status_code=status.HTTP_204_NO_CONTENT)
def withdrawal_request(sess: CurrentSession, db: DbSession, response: Response) -> None:
    """Delete my account. Needs re-auth first: action "auth.withdrawal", target = my user
    id. 409 while a blocker remains. Otherwise cancels my personal reservations before
    pickup, removes me from every club and provider, logs me out everywhere and starts the
    720-hour grace period (AUTH-USER-17)."""
    withdrawal.request_withdrawal(db, sess, sess.user_id)
    db.commit()
    response.delete_cookie(settings.session_cookie_name, path="/")


@router.post("/withdrawal/cancel", response_model=UserOut)
def withdrawal_cancel(sess: RestrictedSession, db: DbSession, response: Response) -> User:
    """Keep my account after all, before the deadline. The account and its personal
    organization come back; memberships and cancelled reservations don't. Ends the old
    sessions and issues a new one (AUTH-USER-19)."""
    user = withdrawal.cancel_withdrawal(db, sess.user_id)
    set_session_cookie(response, create_session(db, user))
    return user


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
