"""Shared FastAPI dependencies: DB session, current user (A1/E-auth)."""
from collections.abc import Generator
from datetime import datetime, timezone

from fastapi import Cookie, Depends, HTTPException
from sqlalchemy.orm import Session as DbSession

from app.core.db import get_sessionmaker
from app.core.security import hash_token
from app.models import AuthSession, User

COOKIE_NAME = "colearn_session"


def get_db() -> Generator[DbSession, None, None]:
    db = get_sessionmaker()()
    try:
        yield db
    finally:
        db.close()


def get_current_user(
    db: DbSession = Depends(get_db),
    colearn_session: str | None = Cookie(default=None, alias=COOKIE_NAME),
) -> User:
    if not colearn_session:
        raise HTTPException(401, "Not authenticated.")
    sess = db.get(AuthSession, hash_token(colearn_session))
    now = datetime.now(timezone.utc).isoformat()
    if sess is None or sess.expires_at < now:
        raise HTTPException(401, "Session expired.")
    user = db.get(User, sess.user_id)
    if user is None or user.deleted_at:
        raise HTTPException(401, "Account unavailable.")
    if user.banned:
        raise HTTPException(403, "Account suspended.")
    sess.last_seen_at = now
    db.commit()
    return user


def require_not_muted(user: User) -> None:
    if user.muted_until and user.muted_until > datetime.now(timezone.utc).isoformat():
        raise HTTPException(403, "You are temporarily muted.")


def get_verified_user(user: User = Depends(get_current_user)) -> User:
    if not user.email_verified:
        raise HTTPException(403, "Email verification required.")
    return user


def get_admin_user(user: User = Depends(get_current_user)) -> User:
    if user.role not in ("admin", "mod"):
        raise HTTPException(403, "Moderator access required.")
    return user
