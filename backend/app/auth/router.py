"""Auth endpoints. Owner: Dat.

Already here: /me, /logout and the DEV-ONLY /dev/login-as so everyone can work before real
login exists. Dat adds: signup (email code), login (+ TOTP, + new-device email), password
reset, TOTP setup, recovery codes, re-auth, session list.
"""

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import select

from app.auth.deps import CurrentSession, CurrentUser
from app.auth.models import User
from app.auth.schemas import UserOut
from app.auth.service import create_session, revoke_session
from app.core.config import settings
from app.core.db import DbSession

router = APIRouter(prefix="/auth", tags=["auth"])
dev_router = APIRouter(prefix="/dev", tags=["dev only"])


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


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(sess: CurrentSession, db: DbSession, response: Response) -> None:
    revoke_session(db, sess)  # server-side revoke, not just clearing the cookie (AUTH-SESSION-07)
    response.delete_cookie(settings.session_cookie_name, path="/")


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
