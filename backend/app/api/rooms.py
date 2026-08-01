"""Rooms REST + WebSocket endpoint (E1/E2/E3)."""
import asyncio
import json
from datetime import datetime, timezone

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    WebSocket,
    WebSocketDisconnect,
)
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from app.api.deps import COOKIE_NAME, get_current_user, get_db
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
    return {
        "id": room.id, "kind": room.kind, "name": room.name,
        "description": room.description,
        "topic_labels": json.loads(room.topic_labels or "[]"),
        "members": members, "archived": room.archived_at is not None,
        "online": hub.online_in_room(room_id),
    }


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


async def maybe_facilitate(room_id: str) -> None:
    """Run trigger engine after a human message; speak if policy says so."""
    db = get_sessionmaker()()
    try:
        room = db.get(Room, room_id)
        if room is None or room.archived_at:
            return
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
        except WebSocketDisconnect:
            pass
        finally:
            await hub.disconnect(user.id, ws)
    finally:
        db.close()
