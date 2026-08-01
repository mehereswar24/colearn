"""Rooms REST + WebSocket endpoint (E1/E2/E3)."""
import asyncio
import json
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    WebSocket,
    WebSocketDisconnect,
)
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from app.api.deps import (COOKIE_NAME, get_current_user, get_db,
                          require_not_muted)
from app.core.db import get_sessionmaker
from app.core.ratelimit import limiter
from app.core.security import hash_token
from app.core.ws import hub
from app.models import (
    AuthSession,
    Room,
    RoomMember,
    RoomMessage,
    User,
)
from app.services import facilitator

router = APIRouter(tags=["rooms"])
engine = facilitator.TriggerEngine()


def _membership(db: DbSession, user_id: str, room_id: str) -> RoomMember:
    m = db.get(RoomMember, (room_id, user_id))
    if m is None:
        raise HTTPException(404, "Room not found.")
    return m


def _msg_out(db: DbSession, m: RoomMessage) -> dict:
    handle = None
    if m.author_id:
        author = db.get(User, m.author_id)
        handle = author.handle if author else "deleted-user"
    return {
        "id": m.id, "room_id": m.room_id, "author_id": m.author_id,
        "author_handle": handle, "is_ai": m.author_id is None,
        "kind": m.kind, "content": m.content, "created_at": m.created_at,
    }


@router.get("/rooms")
def list_rooms(db: DbSession = Depends(get_db),
               user: User = Depends(get_current_user)) -> list[dict]:
    out = []
    for member in db.scalars(select(RoomMember).where(RoomMember.user_id == user.id)):
        room = db.get(Room, member.room_id)
        if room is None:
            continue
        last = db.scalar(
            select(RoomMessage).where(RoomMessage.room_id == room.id)
            .order_by(RoomMessage.created_at.desc()).limit(1)
        )
        out.append({
            "id": room.id, "kind": room.kind, "name": room.name,
            "topic_labels": json.loads(room.topic_labels or "[]"),
            "archived": room.archived_at is not None,
            "last_message": _msg_out(db, last) if last else None,
            "last_activity_at": room.last_activity_at,
        })
    out.sort(key=lambda r: r["last_activity_at"] or "", reverse=True)
    return out


@router.get("/rooms/{room_id}")
def get_room(room_id: str, db: DbSession = Depends(get_db),
             user: User = Depends(get_current_user)) -> dict:
    _membership(db, user.id, room_id)
    room = db.get(Room, room_id)
    members = []
    for m in db.scalars(select(RoomMember).where(RoomMember.room_id == room_id)):
        mu = db.get(User, m.user_id)
        members.append({"user_id": m.user_id,
                        "handle": mu.handle if mu else "deleted-user",
                        "role": m.role})
    msgs = db.scalars(select(RoomMessage)
                      .where(RoomMessage.room_id == room_id)).all()
    my_membership = db.get(RoomMember, (room_id, user.id))
    return {
        "id": room.id, "kind": room.kind, "name": room.name,
        "description": room.description,
        "topic_labels": json.loads(room.topic_labels or "[]"),
        "members": members, "archived": room.archived_at is not None,
        "online": hub.online_in_room(room_id),
        "my_role": my_membership.role,
        "eligible_for_graduation": (room.kind == "ephemeral"
                                    and graduation_eligible(msgs)),
        "invite_code": room.invite_code if room.kind == "persistent" else None,
        "match_id": room.match_id,
        "my_match_feedback": _my_match_feedback(db, room, user.id),
        "human_msg_count": sum(1 for m in msgs if m.author_id is not None),
    }


def _my_match_feedback(db: DbSession, room: Room, user_id: str) -> str | None:
    if not room.match_id:
        return None
    from app.models import MatchEvent
    ev = db.get(MatchEvent, room.match_id)
    if ev is None:
        return None
    return json.loads(ev.feedback).get(user_id)


@router.get("/rooms/{room_id}/messages")
def room_messages(room_id: str, before: str | None = None, limit: int = 50,
                  db: DbSession = Depends(get_db),
                  user: User = Depends(get_current_user)) -> list[dict]:
    _membership(db, user.id, room_id)
    q = select(RoomMessage).where(RoomMessage.room_id == room_id)
    if before:
        q = q.where(RoomMessage.created_at < before)
    msgs = db.scalars(q.order_by(RoomMessage.created_at.desc())
                      .limit(min(limit, 100))).all()
    return [_msg_out(db, m) for m in msgs[::-1]]


@router.post("/rooms/{room_id}/leave", status_code=204)
def leave_room(room_id: str, db: DbSession = Depends(get_db),
               user: User = Depends(get_current_user)) -> None:
    member = _membership(db, user.id, room_id)
    db.delete(member)
    db.commit()


# --- graduation + invites (E4) ----------------------------------------------

GRADUATION_MIN_HUMAN_MSGS = 30
GRADUATION_MIN_USERS = 2
GRADUATION_MIN_DAYS = 2
MAX_ROOM_SIZE = 24


def graduation_eligible(msgs: list[RoomMessage]) -> bool:
    """>=30 human messages from >=2 users across >=2 distinct days (E1)."""
    human = [m for m in msgs if m.author_id is not None]
    if len(human) < GRADUATION_MIN_HUMAN_MSGS:
        return False
    if len({m.author_id for m in human}) < GRADUATION_MIN_USERS:
        return False
    return len({m.created_at[:10] for m in human}) >= GRADUATION_MIN_DAYS


class GraduateIn(BaseModel):
    name: str
    description: str = ""


@router.post("/rooms/{room_id}/graduate")
def graduate(room_id: str, body: GraduateIn, db: DbSession = Depends(get_db),
             user: User = Depends(get_current_user)) -> dict:
    _membership(db, user.id, room_id)
    room = db.get(Room, room_id)
    if room.kind != "ephemeral":
        raise HTTPException(409, "Room is already persistent.")
    msgs = db.scalars(select(RoomMessage)
                      .where(RoomMessage.room_id == room_id)).all()
    if not graduation_eligible(msgs):
        raise HTTPException(409, "Room isn't active enough to graduate yet.")
    room.kind = "persistent"
    room.name = body.name.strip()[:80] or room.name
    room.description = body.description.strip()[:500]
    db.commit()
    return {"status": "graduated", "kind": room.kind, "name": room.name}


@router.post("/rooms/{room_id}/invite")
def create_invite(room_id: str, db: DbSession = Depends(get_db),
                  user: User = Depends(get_current_user)) -> dict:
    import secrets
    _membership(db, user.id, room_id)
    room = db.get(Room, room_id)
    if room.kind != "persistent":
        raise HTTPException(409, "Only persistent rooms can be joined by invite.")
    room.invite_code = secrets.token_urlsafe(8)
    room.invite_expires_at = (
        datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
    db.commit()
    return {"invite_code": room.invite_code,
            "expires_at": room.invite_expires_at}


@router.delete("/rooms/{room_id}/invite", status_code=204)
def revoke_invite(room_id: str, db: DbSession = Depends(get_db),
                  user: User = Depends(get_current_user)) -> None:
    _membership(db, user.id, room_id)
    room = db.get(Room, room_id)
    room.invite_code = None
    room.invite_expires_at = None
    db.commit()


async def send_catchup_bg(room_id: str, joiner_id: str) -> None:
    """E3 trigger 4: catch-up summary DM'd to the joiner (a notification, not
    room noise), only for rooms with >=10 messages."""
    db = get_sessionmaker()()
    try:
        room = db.get(Room, room_id)
        if room is None:
            return
        n = len(db.scalars(select(RoomMessage)
                           .where(RoomMessage.room_id == room_id)).all())
        if n < 10:
            return
        summary = await asyncio.to_thread(_compose_catchup, db, room)
        from app.models import Notification
        db.add(Notification(user_id=joiner_id, type="room_catchup",
                            payload=json.dumps({"room_id": room_id,
                                                "name": room.name,
                                                "summary": summary[:800]})))
        db.commit()
        await hub.send_to_user(joiner_id, {"t": "notify", "notification": {
            "type": "room_catchup", "room_id": room_id, "summary": summary[:800]}})
    except Exception:
        pass
    finally:
        db.close()


def _compose_catchup(db: DbSession, room: Room) -> str:
    from app.services.llm import complete
    transcript = facilitator.recent_transcript(db, room.id, limit=30)
    return complete(
        "extractor",
        "Summarize this study-room discussion for someone who just joined, in "
        "max 100 words: what's been covered, where the group is now, and one "
        "way to jump in. Return only the summary.",
        [{"role": "user", "content": transcript}], max_tokens=250)


@router.post("/join/{code}")
async def join_by_invite(code: str, db: DbSession = Depends(get_db),
                         user: User = Depends(get_current_user)) -> dict:
    room = db.scalar(select(Room).where(Room.invite_code == code))
    now = datetime.now(timezone.utc).isoformat()
    if (room is None or room.archived_at
            or (room.invite_expires_at and room.invite_expires_at < now)):
        raise HTTPException(404, "Invite not found or expired.")
    n_members = len(db.scalars(select(RoomMember)
                               .where(RoomMember.room_id == room.id)).all())
    if n_members >= MAX_ROOM_SIZE:
        raise HTTPException(409, "Room is full — look for the topic forum instead.")
    if db.get(RoomMember, (room.id, user.id)) is None:
        db.add(RoomMember(room_id=room.id, user_id=user.id))
        db.commit()
        asyncio.create_task(send_catchup_bg(room.id, user.id))
    return {"room_id": room.id, "name": room.name}


@router.delete("/rooms/{room_id}/members/{member_id}", status_code=204)
async def remove_member(room_id: str, member_id: str,
                        db: DbSession = Depends(get_db),
                        user: User = Depends(get_current_user)) -> None:
    me = _membership(db, user.id, room_id)
    if me.role != "founder":
        raise HTTPException(403, "Only founders can remove members.")
    if member_id == user.id:
        raise HTTPException(422, "Use leave instead.")
    target = db.get(RoomMember, (room_id, member_id))
    if target is None:
        raise HTTPException(404, "Not a member.")
    db.delete(target)
    db.commit()
    await hub.unsubscribe(member_id, [room_id])


# --- message persistence + facilitator hook (shared by WS and REST) ----------

def persist_room_message(db: DbSession, room: Room, user: User, content: str,
                         client_msg_id: str | None) -> RoomMessage | None:
    """Idempotent on (room, author, client_msg_id). Returns None on duplicate."""
    if client_msg_id:
        dup = db.scalar(
            select(RoomMessage).where(
                RoomMessage.room_id == room.id,
                RoomMessage.author_id == user.id,
                RoomMessage.client_msg_id == client_msg_id,
            )
        )
        if dup:
            return None
    msg = RoomMessage(room_id=room.id, author_id=user.id,
                      client_msg_id=client_msg_id, content=content)
    db.add(msg)
    room.last_activity_at = datetime.now(timezone.utc).isoformat()
    db.commit()
    return msg


async def screen_message_bg(msg_id: str, content: str) -> None:
    """H3: async toxicity screen; high scores auto-report, never auto-delete."""
    from app.services.safety import screen_and_report
    db = get_sessionmaker()()
    try:
        await asyncio.to_thread(screen_and_report, db, "room_message", msg_id, content)
    except Exception:
        pass  # screening must never break chat
    finally:
        db.close()


async def capture_urls_bg(room_id: str, content: str, author_id: str,
                          msg_id: str) -> None:
    """G3: auto-capture URLs posted in rooms into the resource library."""
    from app.services.artifacts import URL_RE, scan_message_for_urls
    if not URL_RE.search(content):
        return
    db = get_sessionmaker()()
    try:
        room = db.get(Room, room_id)
        if room:
            n = await asyncio.to_thread(
                scan_message_for_urls, db, room, content, author_id, msg_id)
            if n:
                await hub.broadcast_room(room_id, {"t": "artifact",
                                                   "kind": "resource"},
                                         buffer=False)
    finally:
        db.close()


async def maybe_facilitate(room_id: str) -> None:
    """Run trigger engine after a human message; speak if policy says so."""
    db = get_sessionmaker()()
    try:
        room = db.get(Room, room_id)
        if room is None or room.archived_at or room.kind == "dm":
            return  # no facilitator in DMs (E5)
        state = facilitator.build_room_state(
            db, room, online_members=len(hub.online_in_room(room_id)))
        decision = engine.on_message(state)
        if not decision.speak:
            return
        text = await asyncio.to_thread(facilitator.compose_answer, db, room)
        ai_msg = RoomMessage(room_id=room.id, author_id=None, content=text)
        db.add(ai_msg)
        db.commit()
        await hub.broadcast_room(room_id, {"t": "msg", "message": _msg_out(db, ai_msg)})
    finally:
        db.close()


async def facilitator_tick() -> None:
    """Periodic time-based triggers (unanswered questions, silence nudges)."""
    db = get_sessionmaker()()
    try:
        cutoff = datetime.now(timezone.utc).isoformat()[:10]  # rooms active today
        rooms = db.scalars(
            select(Room).where(Room.archived_at == None,  # noqa: E711
                               Room.kind != "dm",
                               Room.last_activity_at >= cutoff)
        ).all()
        for room in rooms:
            online = len(hub.online_in_room(room.id))
            state = facilitator.build_room_state(db, room, online_members=online)
            decision = engine.on_tick(state)
            if not decision.speak:
                continue
            compose = (facilitator.compose_nudge if decision.mode == "nudge"
                       else facilitator.compose_answer)
            text = await asyncio.to_thread(compose, db, room)
            ai_msg = RoomMessage(
                room_id=room.id, author_id=None, content=text,
                kind="system" if decision.mode == "nudge" else "text",
            )
            db.add(ai_msg)
            db.commit()
            await hub.broadcast_room(room.id, {"t": "msg",
                                               "message": _msg_out(db, ai_msg)})
    finally:
        db.close()


# --- WebSocket ---------------------------------------------------------------

def _ws_user(db: DbSession, ws: WebSocket) -> User | None:
    raw = ws.cookies.get(COOKIE_NAME)
    if not raw:
        return None
    sess = db.get(AuthSession, hash_token(raw))
    if sess is None or sess.expires_at < datetime.now(timezone.utc).isoformat():
        return None
    return db.get(User, sess.user_id)


@router.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    db = get_sessionmaker()()
    try:
        user = _ws_user(db, ws)
        if user is None:
            await ws.close(code=4401)
            return
        await ws.accept()
        await hub.connect(user.id, ws)
        try:
            while True:
                raw = await ws.receive_text()
                try:
                    event = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                t = event.get("t")
                if t == "sub":
                    rooms = [
                        rid for rid in event.get("rooms", [])
                        if db.get(RoomMember, (rid, user.id))
                    ]
                    await hub.subscribe(user.id, rooms)
                elif t == "unsub":
                    await hub.unsubscribe(user.id, event.get("rooms", []))
                elif t == "resume":
                    for rid in event.get("rooms", []):
                        if db.get(RoomMember, (rid, user.id)):
                            await hub.replay(user.id, rid,
                                             int(event.get("last_event_id", 0)))
                elif t == "typing":
                    rid = event.get("room_id")
                    if rid and db.get(RoomMember, (rid, user.id)):
                        await hub.broadcast_room(
                            rid, {"t": "typing", "user_id": user.id,
                                  "handle": user.handle},
                            buffer=False)
                elif t == "msg":
                    rid = event.get("room_id")
                    content = str(event.get("content", ""))[:4000].strip()
                    if not rid or not content:
                        continue
                    if not db.get(RoomMember, (rid, user.id)):
                        continue
                    try:
                        require_not_muted(user)
                        limiter.check(f"roommsg:{user.id}:{rid}", 10, 10)
                    except HTTPException:
                        await ws.send_text(json.dumps(
                            {"t": "error", "code": 429,
                             "detail": "Slow down a little."}))
                        continue
                    room = db.get(Room, rid)
                    if room is None or room.archived_at:
                        continue
                    msg = persist_room_message(
                        db, room, user, content, event.get("client_msg_id"))
                    if msg is None:
                        continue  # duplicate delivery
                    await hub.broadcast_room(rid, {"t": "msg",
                                                   "message": _msg_out(db, msg)})
                    asyncio.create_task(maybe_facilitate(rid))
                    asyncio.create_task(capture_urls_bg(rid, content, user.id, msg.id))
                    asyncio.create_task(screen_message_bg(msg.id, content))
                elif t in ("note_lock", "note_unlock"):
                    from app.api.artifacts import note_lock, note_unlock
                    art_id = event.get("artifact_id")
                    block_id = event.get("block_id")
                    rid = event.get("room_id")
                    if not (art_id and block_id and rid):
                        continue
                    if not db.get(RoomMember, (rid, user.id)):
                        continue
                    if t == "note_lock":
                        if note_lock(art_id, block_id, user.id):
                            await hub.broadcast_room(
                                rid, {"t": "note_locked", "artifact_id": art_id,
                                      "block_id": block_id, "user_id": user.id},
                                buffer=False)
                    else:
                        note_unlock(art_id, block_id, user.id)
                        await hub.broadcast_room(
                            rid, {"t": "note_unlocked", "artifact_id": art_id,
                                  "block_id": block_id, "user_id": user.id},
                            buffer=False)
        except WebSocketDisconnect:
            pass
        finally:
            await hub.disconnect(user.id, ws)
    finally:
        db.close()
