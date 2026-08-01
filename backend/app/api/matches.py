"""Match inbox (D2/D3), blocks (H1), reports, notifications (I1).

Identity rule (D2): a proposal payload NEVER contains the other user's handle
or id — only topic overlap, level info, and activity recency — until BOTH
users accept.
"""
import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from app.api.deps import get_current_user, get_db
from app.models import (
    Block,
    LearningSession,
    MatchEvent,
    Notification,
    Report,
    Room,
    RoomMember,
    RoomMessage,
    User,
    UserProfile,
)
from app.services import facilitator

router = APIRouter(tags=["matches"])


class RespondIn(BaseModel):
    action: str  # accept | decline


class FeedbackIn(BaseModel):
    value: str  # up | down


class ReportIn(BaseModel):
    subject_type: str
    subject_id: str
    reason: str
    note: str = ""


def _other_id(ev: MatchEvent, user_id: str) -> str:
    uids = json.loads(ev.user_ids)
    return next(u for u in uids if u != user_id)


def _activity_bucket(db: DbSession, user_id: str) -> str:
    last = db.scalar(
        select(LearningSession.last_activity_at)
        .where(LearningSession.user_id == user_id)
        .order_by(LearningSession.last_activity_at.desc()).limit(1)
    )
    if not last:
        return "recently"
    age_days = (datetime.now(timezone.utc) - datetime.fromisoformat(last)).days
    return "active today" if age_days == 0 else (
        "active this week" if age_days <= 7 else "recently")


def _proposal_out(db: DbSession, ev: MatchEvent, user_id: str) -> dict:
    other = _other_id(ev, user_id)
    shared = json.loads(ev.topic_overlap)
    profile = db.get(UserProfile, other)
    levels = {}
    if profile:
        for x in json.loads(profile.topic_labels):
            if x["label"] in shared:
                levels[x["label"]] = x.get("level", "intro")
    responses = json.loads(ev.responses)
    out = {
        "id": ev.id,
        "kind": ev.kind,
        "status": ev.status,
        "shared_topics": shared,
        "their_levels": levels,  # labels + levels only; NEVER identity (D2)
        "their_activity": _activity_bucket(db, other),
        "why": f"You've both been exploring {', '.join(shared[:2])} recently.",
        "my_response": responses.get(user_id),
        "created_at": ev.created_at,
        "expires_at": ev.expires_at,
        "room_id": ev.room_id,
    }
    if ev.status == "accepted":
        other_user = db.get(User, other)
        out["their_handle"] = other_user.handle if other_user else None
    return out


@router.get("/matches")
def list_matches(status: str | None = None, db: DbSession = Depends(get_db),
                 user: User = Depends(get_current_user)) -> list[dict]:
    out = []
    for ev in db.scalars(select(MatchEvent).order_by(MatchEvent.created_at.desc())):
        if user.id not in json.loads(ev.user_ids):
            continue
        # A decline by the other side reads as expired to this user (D2).
        visible_status = ev.status
        if ev.status == "declined" and json.loads(ev.responses).get(user.id) != "decline":
            visible_status = "expired"
        if status and visible_status != status:
            continue
        item = _proposal_out(db, ev, user.id)
        item["status"] = visible_status
        out.append(item)
    return out


def _create_match_room(db: DbSession, ev: MatchEvent,
                       member_ids: list[str] | None = None) -> Room:
    uids = member_ids or json.loads(ev.user_ids)
    room = Room(
        kind="ephemeral",
        topic_labels=ev.topic_overlap,
        match_id=ev.id,
        name=" + ".join(json.loads(ev.topic_overlap)[:2]) or "study room",
        last_activity_at=datetime.now(timezone.utc).isoformat(),
    )
    db.add(room)
    db.flush()
    for u in uids:
        db.add(RoomMember(room_id=room.id, user_id=u, role="founder"))
    db.commit()
    try:
        intro = facilitator.compose_intro(db, room)
    except Exception:
        intro = ("Welcome! You two were matched on "
                 f"{', '.join(json.loads(ev.topic_overlap)[:3])}. "
                 "Say hi and compare where you each are.")
    db.add(RoomMessage(room_id=room.id, author_id=None, content=intro))
    db.commit()
    return room


@router.post("/matches/{match_id}/respond")
def respond(match_id: str, body: RespondIn, db: DbSession = Depends(get_db),
            user: User = Depends(get_current_user)) -> dict:
    ev = db.get(MatchEvent, match_id)
    if ev is None or user.id not in json.loads(ev.user_ids):
        raise HTTPException(404, "Match not found.")
    late_group_response = ev.status == "accepted" and ev.kind == "group"
    if ev.status != "proposed" and not late_group_response:
        raise HTTPException(409, "Match already resolved.")
    if body.action not in ("accept", "decline"):
        raise HTTPException(422, "action must be accept|decline.")

    responses = json.loads(ev.responses)
    if responses.get(user.id):
        raise HTTPException(409, "You already responded.")
    responses[user.id] = body.action
    ev.responses = json.dumps(responses)
    uids = json.loads(ev.user_ids)

    if ev.kind == "group":
        # D5: room opens at the 2nd accept; later acceptors join it.
        accepted = [u for u in uids if responses.get(u) == "accept"]
        if body.action == "accept":
            if ev.room_id:
                if db.get(RoomMember, (ev.room_id, user.id)) is None:
                    db.add(RoomMember(room_id=ev.room_id, user_id=user.id))
            elif len(accepted) >= 2:
                ev.status = "accepted"
                db.commit()
                room = _create_match_room(db, ev, member_ids=accepted)
                ev.room_id = room.id
                for u in accepted:
                    db.add(Notification(user_id=u, type="match_accepted",
                                        payload=json.dumps({"match_id": ev.id,
                                                            "room_id": room.id})))
        elif all(responses.get(u) == "decline" for u in uids):
            ev.status = "declined"
    elif body.action == "decline":
        ev.status = "declined"
    else:
        if all(responses.get(u) == "accept" for u in uids):
            ev.status = "accepted"
            db.commit()
            room = _create_match_room(db, ev)
            ev.room_id = room.id
            for u in uids:
                db.add(Notification(user_id=u, type="match_accepted",
                                    payload=json.dumps({"match_id": ev.id,
                                                        "room_id": room.id})))
    db.commit()
    return _proposal_out(db, ev, user.id)


@router.post("/matches/{match_id}/feedback")
def feedback(match_id: str, body: FeedbackIn, db: DbSession = Depends(get_db),
             user: User = Depends(get_current_user)) -> dict:
    ev = db.get(MatchEvent, match_id)
    if ev is None or user.id not in json.loads(ev.user_ids):
        raise HTTPException(404, "Match not found.")
    if body.value not in ("up", "down"):
        raise HTTPException(422, "value must be up|down.")
    fb = json.loads(ev.feedback)
    if user.id in fb:
        raise HTTPException(409, "Feedback already recorded.")
    fb[user.id] = body.value
    ev.feedback = json.dumps(fb)
    db.commit()
    return {"status": "recorded"}


@router.post("/users/{user_id}/block", status_code=201)
def block_user(user_id: str, db: DbSession = Depends(get_db),
               user: User = Depends(get_current_user)) -> dict:
    if user_id == user.id or db.get(User, user_id) is None:
        raise HTTPException(404, "User not found.")
    if not db.get(Block, (user.id, user_id)):
        db.add(Block(blocker_id=user.id, blocked_id=user_id))
        db.commit()
    return {"status": "blocked"}


@router.delete("/users/{user_id}/block", status_code=204)
def unblock_user(user_id: str, db: DbSession = Depends(get_db),
                 user: User = Depends(get_current_user)) -> None:
    existing = db.get(Block, (user.id, user_id))
    if existing:
        db.delete(existing)
        db.commit()


@router.post("/reports", status_code=201)
def create_report(body: ReportIn, db: DbSession = Depends(get_db),
                  user: User = Depends(get_current_user)) -> dict:
    db.add(Report(reporter_id=user.id, subject_type=body.subject_type,
                  subject_id=body.subject_id, reason=body.reason,
                  note=body.note[:2000]))
    db.commit()
    return {"status": "reported"}


# --- DMs (E5) ----------------------------------------------------------------

def _dm_allowed(db: DbSession, me: User, target: User) -> bool:
    if db.get(Block, (me.id, target.id)) or db.get(Block, (target.id, me.id)):
        return False
    policy = json.loads(target.settings or "{}").get("dm_policy", "matches_only")
    if policy == "nobody":
        return False
    has_match = any(
        me.id in json.loads(ev.user_ids) and target.id in json.loads(ev.user_ids)
        for ev in db.scalars(select(MatchEvent)
                             .where(MatchEvent.status == "accepted")))
    if policy == "matches_only":
        return has_match
    # room_members: shared room OR accepted match
    my_rooms = {m.room_id for m in db.scalars(
        select(RoomMember).where(RoomMember.user_id == me.id))}
    their_rooms = {m.room_id for m in db.scalars(
        select(RoomMember).where(RoomMember.user_id == target.id))}
    return has_match or bool(my_rooms & their_rooms)


@router.post("/users/{user_id}/dm", status_code=201)
def open_dm(user_id: str, db: DbSession = Depends(get_db),
            user: User = Depends(get_current_user)) -> dict:
    target = db.get(User, user_id)
    if target is None or target.deleted_at or user_id == user.id:
        raise HTTPException(404, "User not found.")
    if not _dm_allowed(db, user, target):
        raise HTTPException(403, "This user isn't accepting DMs from you.")
    # reuse an existing DM room between the pair
    my_dms = [m.room_id for m in db.scalars(
        select(RoomMember).where(RoomMember.user_id == user.id))]
    for room in db.scalars(select(Room).where(Room.kind == "dm",
                                              Room.id.in_(my_dms))):
        if db.get(RoomMember, (room.id, target.id)):
            return {"room_id": room.id, "existing": True}
    room = Room(kind="dm", name=f"{user.handle} ↔ {target.handle}",
                last_activity_at=datetime.now(timezone.utc).isoformat())
    db.add(room)
    db.flush()
    db.add(RoomMember(room_id=room.id, user_id=user.id))
    db.add(RoomMember(room_id=room.id, user_id=target.id))
    db.add(Notification(user_id=target.id, type="dm_opened",
                        payload=json.dumps({"room_id": room.id,
                                            "from": user.handle})))
    db.commit()
    return {"room_id": room.id, "existing": False}


# --- spaced repetition (G2 ext) ----------------------------------------------

SM2_LITE_DAYS = [1, 3, 7, 14]


@router.get("/me/reviews")
def due_reviews(db: DbSession = Depends(get_db),
                user: User = Depends(get_current_user)) -> list[dict]:
    from app.models import ReviewItem
    now = datetime.now(timezone.utc).isoformat()
    items = db.scalars(
        select(ReviewItem).where(ReviewItem.user_id == user.id,
                                 ReviewItem.due_at <= now)
        .order_by(ReviewItem.due_at).limit(5)).all()
    out = []
    for item in items:
        q = json.loads(item.question)
        out.append({"id": item.id, "q": q["q"], "options": q["options"],
                    "interval_idx": item.interval_idx})
    return out


@router.post("/me/reviews/{item_id}/answer")
def answer_review(item_id: str, answer_idx: int,
                  db: DbSession = Depends(get_db),
                  user: User = Depends(get_current_user)) -> dict:
    from datetime import timedelta

    from app.models import ReviewItem
    item = db.get(ReviewItem, item_id)
    if item is None or item.user_id != user.id:
        raise HTTPException(404, "Review item not found.")
    q = json.loads(item.question)
    correct = answer_idx == q["answer_idx"]
    now = datetime.now(timezone.utc)
    graduated = False
    if correct:
        item.interval_idx += 1
        if item.interval_idx >= len(SM2_LITE_DAYS):
            db.delete(item)
            graduated = True
        else:
            item.due_at = (now + timedelta(
                days=SM2_LITE_DAYS[item.interval_idx])).isoformat()
    else:
        item.interval_idx = 0
        item.due_at = (now + timedelta(days=SM2_LITE_DAYS[0])).isoformat()
    db.commit()
    return {"correct": correct, "graduated": graduated,
            "answer_idx": q["answer_idx"],
            "explanation": q.get("explanation", "")}


@router.get("/notifications")
def list_notifications(unread: bool = False, db: DbSession = Depends(get_db),
                       user: User = Depends(get_current_user)) -> list[dict]:
    q = select(Notification).where(Notification.user_id == user.id)
    if unread:
        q = q.where(Notification.read_at == None)  # noqa: E711
    return [
        {"id": n.id, "type": n.type, "payload": json.loads(n.payload),
         "read_at": n.read_at, "created_at": n.created_at}
        for n in db.scalars(q.order_by(Notification.created_at.desc()).limit(100))
    ]


@router.post("/notifications/read")
def mark_read(ids: list[str], db: DbSession = Depends(get_db),
              user: User = Depends(get_current_user)) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    for n in db.scalars(select(Notification).where(Notification.user_id == user.id,
                                                   Notification.id.in_(ids))):
        n.read_at = now
    db.commit()
    return {"status": "ok"}
