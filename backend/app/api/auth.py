"""Auth endpoints (A1–A3): signup, verify, login, logout, me, settings."""
import json
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from app.api.deps import COOKIE_NAME, get_current_user, get_db
from app.core.ratelimit import limiter
from app.core.security import (
    generate_handle,
    hash_password,
    hash_token,
    new_session_token,
    session_expiry,
    verification_code,
    verify_password,
)
from app.models import AuthSession, User, VerificationCode

router = APIRouter(prefix="/auth", tags=["auth"])

DEFAULT_SETTINGS = {
    "discoverable": True,
    "incognito_default": False,
    "timezone": "UTC",
    "languages": ["en"],
    "digest_email": "weekly",
    "dm_policy": "matches_only",
}


class SignupIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class VerifyIn(BaseModel):
    email: EmailStr
    code: str


class SettingsIn(BaseModel):
    discoverable: bool | None = None
    incognito_default: bool | None = None
    timezone: str | None = None
    languages: list[str] | None = None
    digest_email: str | None = None
    dm_policy: str | None = None


def _set_cookie(response: Response, raw_token: str) -> None:
    response.set_cookie(
        COOKIE_NAME, raw_token, httponly=True, samesite="lax",
        secure=False,  # BFF/proxy sets Secure in production
        max_age=30 * 86400, path="/",
    )


def _me(user: User) -> dict:
    return {
        "id": user.id,
        "email": user.email,  # /me is the ONLY endpoint that exposes email (A2)
        "handle": user.handle,
        "email_verified": user.email_verified,
        "role": user.role,
        "settings": {**DEFAULT_SETTINGS, **json.loads(user.settings or "{}")},
    }


@router.post("/signup", status_code=201)
def signup(body: SignupIn, request: Request, response: Response,
           db: DbSession = Depends(get_db)) -> dict:
    limiter.check(f"signup:{request.client.host}", 10, 3600)
    existing = db.scalar(select(User).where(User.email == body.email.lower()))
    if existing:
        # No account enumeration: act as if it worked.
        return {"status": "check_inbox"}
    handle = generate_handle()
    while db.scalar(select(User).where(User.handle == handle)):
        handle = generate_handle()
    user = User(
        email=body.email.lower(),
        password_hash=hash_password(body.password),
        handle=handle,
        settings=json.dumps(DEFAULT_SETTINGS),
    )
    db.add(user)
    db.flush()
    code = verification_code()
    db.merge(VerificationCode(
        user_id=user.id, code=code,
        expires_at=(datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat(),
    ))
    raw, token_hash = new_session_token()
    db.add(AuthSession(token_hash=token_hash, user_id=user.id,
                       expires_at=session_expiry()))
    db.commit()
    _set_cookie(response, raw)
    # Dev email transport: log the code. Swapped for email service (I2) later.
    print(f"[dev-email] verification code for {user.email}: {code}")
    return {"status": "check_inbox", "me": _me(user)}


@router.post("/verify")
def verify(body: VerifyIn, request: Request, db: DbSession = Depends(get_db)) -> dict:
    limiter.check(f"verify:{request.client.host}", 10, 900)
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    if not user:
        raise HTTPException(400, "Invalid code.")
    vc = db.get(VerificationCode, user.id)
    now = datetime.now(timezone.utc).isoformat()
    if not vc or vc.code != body.code or vc.expires_at < now:
        raise HTTPException(400, "Invalid code.")
    user.email_verified = True
    db.delete(vc)
    db.commit()
    return {"status": "verified"}


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response,
          db: DbSession = Depends(get_db)) -> dict:
    limiter.check(f"login:{request.client.host}:{body.email.lower()}", 5, 900)
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    if not user or user.deleted_at or not verify_password(body.password, user.password_hash):
        raise HTTPException(401, "Invalid email or password.")
    raw, token_hash = new_session_token()
    db.add(AuthSession(token_hash=token_hash, user_id=user.id,
                       expires_at=session_expiry()))
    db.commit()
    _set_cookie(response, raw)
    return {"me": _me(user)}


@router.post("/logout")
def logout(response: Response, db: DbSession = Depends(get_db),
           user: User = Depends(get_current_user),
           request: Request = None) -> dict:
    raw = request.cookies.get(COOKIE_NAME, "") if request else ""
    if raw:
        sess = db.get(AuthSession, hash_token(raw))
        if sess:
            db.delete(sess)
            db.commit()
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"status": "logged_out"}


@router.get("/me")
def me(user: User = Depends(get_current_user)) -> dict:
    return _me(user)


@router.patch("/me/settings")
def patch_settings(body: SettingsIn, db: DbSession = Depends(get_db),
                   user: User = Depends(get_current_user)) -> dict:
    if body.digest_email is not None and body.digest_email not in ("off", "daily", "weekly"):
        raise HTTPException(422, "digest_email must be off|daily|weekly.")
    if body.dm_policy is not None and body.dm_policy not in (
            "matches_only", "room_members", "nobody"):
        raise HTTPException(422, "Invalid dm_policy.")
    settings = {**DEFAULT_SETTINGS, **json.loads(user.settings or "{}")}
    settings.update({k: v for k, v in body.model_dump().items() if v is not None})
    user.settings = json.dumps(settings)
    db.commit()
    return _me(user)
