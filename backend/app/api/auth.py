"""Auth endpoints (A1–A3): signup, verify, login, logout, me, settings."""
import json
from datetime import datetime, timedelta, timezone
from hmac import compare_digest

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from app.api.deps import COOKIE_NAME, get_current_user, get_db
from app.core.config import get_settings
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
me_router = APIRouter(tags=["me"])  # plan paths: /me/*, /unsubscribe/*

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
    # Secure defaults on, relaxed only when COOKIE_SECURE is explicitly
    # disabled for local http development. Hardcoding secure=False made
    # cookie safety depend on a proxy rewrite the repo does not contain.
    response.set_cookie(
        COOKIE_NAME, raw_token, httponly=True, samesite="lax",
        secure=get_settings().cookie_secure,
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
    """Signup never reveals whether an email is already registered.

    The previous version returned {"status": "check_inbox"} for an existing
    address but {"status": "check_inbox", "me": {...}} plus a Set-Cookie for a
    new one — so the response shape was itself the enumeration oracle the
    comment claimed to remove. Both branches now return an identical body and
    set no cookie; the client calls /auth/login to obtain a session.
    """
    limiter.check(f"signup:{request.client.host}", 10, 3600)
    existing = db.scalar(select(User).where(User.email == body.email.lower()))
    if existing:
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
    db.commit()
    # Dev email transport: log the code + write an .eml via the email service.
    print(f"[dev-email] verification code for {user.email}: {code}")
    from app.services.email import send
    send(user.email, "Your CoLearn verification code",
         f"Your code: {code}\nIt expires in 15 minutes.")
    from app.services.events import log
    log(db, user.id, "signup")
    return {"status": "check_inbox"}


class ResendIn(BaseModel):
    email: EmailStr


@router.post("/resend")
def resend_code(body: ResendIn, request: Request,
                db: DbSession = Depends(get_db)) -> dict:
    limiter.check(f"resend:{request.client.host}", 3, 3600)
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    if user and not user.email_verified:
        code = verification_code()
        # A fresh code resets the attempt counter along with it.
        db.merge(VerificationCode(
            user_id=user.id, code=code, attempts=0,
            expires_at=(datetime.now(timezone.utc)
                        + timedelta(minutes=15)).isoformat()))
        db.commit()
        print(f"[dev-email] verification code for {user.email}: {code}")
        from app.services.email import send
        send(user.email, "Your CoLearn verification code",
             f"Your code: {code}\nIt expires in 15 minutes.")
    return {"status": "check_inbox"}  # no enumeration either way


class HandleIn(BaseModel):
    handle: str = Field(min_length=3, max_length=24, pattern=r"^[a-z0-9-]+$")


@me_router.patch("/me/handle")
def change_handle(body: HandleIn, db: DbSession = Depends(get_db),
                  user: User = Depends(get_current_user)) -> dict:
    """A2: editable once per 30 days."""
    now = datetime.now(timezone.utc)
    if user.handle_changed_at:
        last = datetime.fromisoformat(user.handle_changed_at)
        days = (now - last).total_seconds() / 86400
        if days < 30:
            raise HTTPException(429,
                                f"Handle changes are limited to once every 30 days "
                                f"({int(30 - days) + 1} days left).")
    if body.handle != user.handle and db.scalar(
            select(User).where(User.handle == body.handle)):
        raise HTTPException(409, "That handle is taken.")
    user.handle = body.handle
    user.handle_changed_at = now.isoformat()
    db.commit()
    return _me(user)


def unsubscribe_token(user_id: str) -> str:
    import hashlib
    import hmac as hmac_mod
    from app.core.config import get_settings
    return hmac_mod.new(get_settings().secret_key.encode(), user_id.encode(),
                        hashlib.sha256).hexdigest()[:24]


@me_router.get("/unsubscribe/{user_id}/{sig}")
def unsubscribe(user_id: str, sig: str, db: DbSession = Depends(get_db)) -> dict:
    """I2: works without login via signed token in the digest email."""
    import hmac as hmac_mod
    if not hmac_mod.compare_digest(sig, unsubscribe_token(user_id)):
        raise HTTPException(404, "Invalid link.")
    user = db.get(User, user_id)
    if user:
        settings = json.loads(user.settings or "{}")
        settings["digest_email"] = "off"
        user.settings = json.dumps(settings)
        db.commit()
    return {"status": "unsubscribed",
            "note": "You will no longer receive digest emails."}


@router.post("/verify")
def verify(body: VerifyIn, request: Request, db: DbSession = Depends(get_db)) -> dict:
    """Per-IP limit plus a per-account attempt counter.

    The IP limit only shapes traffic; without an account-scoped counter a
    6-digit code stayed brute-forceable by rotating source addresses.
    """
    limiter.check(f"verify:{request.client.host}", 10, 900)
    max_attempts = get_settings().verification_max_attempts

    user = db.scalar(select(User).where(User.email == body.email.lower()))
    if not user:
        raise HTTPException(400, "Invalid code.")

    vc = db.get(VerificationCode, user.id)
    now = datetime.now(timezone.utc).isoformat()
    if not vc or vc.expires_at < now:
        raise HTTPException(400, "Invalid code.")

    if not compare_digest(vc.code, body.code):
        vc.attempts = (vc.attempts or 0) + 1
        burned = vc.attempts >= max_attempts
        if burned:
            db.delete(vc)
        db.commit()
        if burned:
            raise HTTPException(
                429, "Too many incorrect codes. Request a new one.")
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


@me_router.post("/me/export")
def export_data(db: DbSession = Depends(get_db),
                user: User = Depends(get_current_user)) -> dict:
    """A4: full data export as JSON (direct download at dev scale)."""
    limiter.check(f"export:{user.id}", 1, 86400)
    from app.models import (Artifact, LearningSession, MatchEvent, Message,
                            RoomMessage, TopicSnapshot)
    sessions = db.scalars(select(LearningSession)
                          .where(LearningSession.user_id == user.id)).all()
    out = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "account": {"email": user.email, "handle": user.handle,
                    "created_at": user.created_at,
                    "settings": json.loads(user.settings or "{}")},
        "sessions": [],
        "derived_topics": [],
        "room_messages": [],
        "artifacts_authored": [],
        "matches": [],
    }
    for s in sessions:
        msgs = db.scalars(select(Message).where(Message.session_id == s.id)
                          .order_by(Message.created_at)).all()
        out["sessions"].append({
            "id": s.id, "title": s.title, "incognito": s.incognito,
            "created_at": s.created_at,
            "messages": [{"role": m.role, "content": m.content,
                          "created_at": m.created_at} for m in msgs],
        })
    for snap in db.scalars(select(TopicSnapshot)
                           .where(TopicSnapshot.user_id == user.id)):
        out["derived_topics"].append({"session_id": snap.session_id,
                                      "topics": json.loads(snap.topics),
                                      "difficulty": snap.difficulty,
                                      "created_at": snap.created_at})
    for m in db.scalars(select(RoomMessage)
                        .where(RoomMessage.author_id == user.id)):
        out["room_messages"].append({"room_id": m.room_id, "content": m.content,
                                     "created_at": m.created_at})
    for a in db.scalars(select(Artifact).where(Artifact.created_by == user.id)):
        out["artifacts_authored"].append({"kind": a.kind, "title": a.title,
                                          "created_at": a.created_at})
    # Filter in SQL rather than loading every MatchEvent on the platform and
    # testing membership in Python — that cost grew with total activity, not
    # with this user's data. user_ids is a JSON array of ids, so match on the
    # quoted id to avoid partial-id collisions.
    needle = f'%"{user.id}"%'
    for ev in db.scalars(select(MatchEvent).where(MatchEvent.user_ids.like(needle))):
        if user.id in json.loads(ev.user_ids):   # exact check after the coarse filter
            out["matches"].append({"kind": ev.kind, "status": ev.status,
                                   "topics": json.loads(ev.topic_overlap),
                                   "created_at": ev.created_at})
    return out


@me_router.post("/me/delete")
def request_deletion(db: DbSession = Depends(get_db),
                     user: User = Depends(get_current_user)) -> dict:
    """A4: 7-day grace, then the purge worker hard-deletes. Matching stops now."""
    user.delete_requested_at = datetime.now(timezone.utc).isoformat()
    settings = json.loads(user.settings or "{}")
    settings["discoverable"] = False
    user.settings = json.dumps(settings)
    from app.models import UserProfile
    profile = db.get(UserProfile, user.id)
    if profile:
        db.delete(profile)
    db.commit()
    return {"status": "scheduled",
            "hard_delete_after": (datetime.now(timezone.utc)
                                  + timedelta(days=7)).isoformat()}


@me_router.post("/me/delete/cancel")
def cancel_deletion(db: DbSession = Depends(get_db),
                    user: User = Depends(get_current_user)) -> dict:
    user.delete_requested_at = None
    db.commit()
    return {"status": "cancelled"}


@me_router.patch("/me/settings")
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
