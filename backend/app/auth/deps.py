"""`CurrentUser`: the dependency every protected endpoint uses. Owner: Dat.

Usage in any router:

    from app.auth.deps import CurrentUser

    @router.get("/things")
    def list_things(user: CurrentUser, db: DbSession): ...

Requests sent by background polling should carry `X-Rentory-Background: 1` so they do not
count as user activity (SEC-POLICY-13, INT-COMM-06). The frontend sets it when you call
`api.get(path, { background: true })`.
"""

from typing import Annotated

from fastapi import Depends, HTTPException, Request, status

from app.auth.models import User, UserSession
from app.auth.service import resolve_session
from app.core.config import settings
from app.core.db import DbSession

BACKGROUND_HEADER = "x-rentory-background"


def get_current_session(request: Request, db: DbSession) -> UserSession:
    token = request.cookies.get(settings.session_cookie_name)
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    touch = request.headers.get(BACKGROUND_HEADER) != "1"
    sess = resolve_session(db, token, touch=touch)
    if sess is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expired or invalid")
    return sess


def get_current_user(
    sess: Annotated[UserSession, Depends(get_current_session)], db: DbSession
) -> User:
    user = db.get(User, sess.user_id)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    return user


CurrentSession = Annotated[UserSession, Depends(get_current_session)]
CurrentUser = Annotated[User, Depends(get_current_user)]


def get_untouched_session(request: Request, db: DbSession) -> UserSession:
    """Like get_current_session, but never counts as activity (re-auth: AUTH-SESSION-12)."""
    token = request.cookies.get(settings.session_cookie_name)
    sess = resolve_session(db, token, touch=False) if token else None
    if sess is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    return sess


UntouchedSession = Annotated[UserSession, Depends(get_untouched_session)]


def get_restricted_session(request: Request, db: DbSession) -> UserSession:
    """Like get_current_session, but also lets in an account that is Withdrawal pending.

    Only for the endpoints such an account may still use (AUTH-USER-18): /auth/me, logout,
    and cancelling the withdrawal. Everything else keeps `CurrentUser`, which answers 401."""
    token = request.cookies.get(settings.session_cookie_name)
    touch = request.headers.get(BACKGROUND_HEADER) != "1"
    sess = resolve_session(db, token, touch=touch, restricted=True) if token else None
    if sess is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    return sess


def get_restricted_user(
    sess: Annotated[UserSession, Depends(get_restricted_session)], db: DbSession
) -> User:
    return db.get(User, sess.user_id)


RestrictedSession = Annotated[UserSession, Depends(get_restricted_session)]
RestrictedUser = Annotated[User, Depends(get_restricted_user)]
