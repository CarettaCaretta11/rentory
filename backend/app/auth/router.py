"""Auth endpoints. Owner: Dat.

Already here: /me, /logout and the DEV-ONLY /dev/login-as so everyone can work before real
login exists. Dat adds: signup (email code), login (+ TOTP, + new-device email), password
reset, TOTP setup, recovery codes, re-auth, session list.
"""

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import select

from app.auth.deps import CurrentSession, CurrentUser, UntouchedSession
from app.auth.models import User
from app.auth.schemas import (
    LoginIn,
    ReauthIn,
    SignupCodeIn,
    SignupCompleteIn,
    SignupTicketOut,
    SignupVerifyIn,
    UserOut,
)
from app.auth.service import (
    FieldError,
    complete_signup,
    create_session,
    grant_reauth,
    issue_signup_code,
    log_in,
    revoke_session,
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
