"""Admin/mod endpoints (H2, J1): report queue with actions + audit log + stats."""
import json
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from app.api.deps import get_admin_user, get_db
from app.models import (
    AuditLog,
    LearningSession,
    MatchEvent,
    Notification,
    Report,
    Room,
    RoomMessage,
    User,
)

router = APIRouter(prefix="/admin", tags=["admin"])


def _report_out(db: DbSession, r: Report) -> dict:
    context = None
    if r.subject_type == "post":
        from app.models import Post, Thread
        post = db.get(Post, r.subject_id)
        if post:
            thread = db.get(Thread, post.thread_id)
            context = [{"id": post.id,
                        "content": f"[{thread.title if thread else 'thread'}] "
                                   f"{post.content}",
                        "author_id": post.author_id, "flagged": True}]
    if r.subject_type == "room_message":
        msg = db.get(RoomMessage, r.subject_id)
        if msg:
            around = db.scalars(
                select(RoomMessage).where(RoomMessage.room_id == msg.room_id)
                .order_by(RoomMessage.created_at)).all()
            idx = next((i for i, m in enumerate(around) if m.id == msg.id), 0)
            window = around[max(0, idx - 10): idx + 11]
            context = [{"id": m.id, "author_id": m.author_id,
                        "content": m.content, "flagged": m.id == msg.id}
                       for m in window]
    return {"id": r.id, "reporter_id": r.reporter_id,
            "system": r.reporter_id is None,
            "subject_type": r.subject_type, "subject_id": r.subject_id,
            "reason": r.reason, "note": r.note, "status": r.status,
            "context": context, "created_at": r.created_at}


@router.get("/reports")
def list_reports(status: str = "open", db: DbSession = Depends(get_db),
                 admin: User = Depends(get_admin_user)) -> list[dict]:
    reports = db.scalars(select(Report).where(Report.status == status)
                         .order_by(Report.created_at.desc()).limit(100)).all()
    return [_report_out(db, r) for r in reports]


class ActionIn(BaseModel):
    action: str  # dismiss | delete_content | warn | mute_24h | mute_7d | ban
    note: str = ""


@router.post("/reports/{report_id}/action")
def act_on_report(report_id: str, body: ActionIn,
                  db: DbSession = Depends(get_db),
                  admin: User = Depends(get_admin_user)) -> dict:
    report = db.get(Report, report_id)
    if report is None:
        raise HTTPException(404, "Report not found.")

    target_user: User | None = None
    if report.subject_type == "user":
        target_user = db.get(User, report.subject_id)
    elif report.subject_type == "room_message":
        msg = db.get(RoomMessage, report.subject_id)
        if msg and msg.author_id:
            target_user = db.get(User, msg.author_id)

    now = datetime.now(timezone.utc)
    if body.action == "dismiss":
        pass
    elif body.action == "delete_content":
        if report.subject_type != "room_message":
            raise HTTPException(422, "Only message content can be deleted.")
        msg = db.get(RoomMessage, report.subject_id)
        if msg:
            msg.content = "[removed by moderator]"
    elif body.action == "warn":
        if target_user is None:
            raise HTTPException(422, "No target user.")
        db.add(Notification(
            user_id=target_user.id, type="moderation_warning",
            payload=json.dumps({"note": body.note or
                                "A moderator reviewed your content. Please keep "
                                "CoLearn respectful."})))
    elif body.action in ("mute_24h", "mute_7d"):
        if target_user is None:
            raise HTTPException(422, "No target user.")
        days = 1 if body.action == "mute_24h" else 7
        target_user.muted_until = (now + timedelta(days=days)).isoformat()
    elif body.action == "ban":
        if target_user is None:
            raise HTTPException(422, "No target user.")
        target_user.banned = True
    else:
        raise HTTPException(422, "Unknown action.")

    report.status = "resolved"
    report.resolved_by = admin.id
    report.resolution = body.action
    db.add(AuditLog(actor_id=admin.id, action=body.action,
                    subject_type=report.subject_type, subject_id=report.subject_id,
                    detail=body.note[:500]))
    db.commit()
    return {"status": "resolved", "action": body.action}


@router.get("/stats")
def stats(db: DbSession = Depends(get_db),
          admin: User = Depends(get_admin_user)) -> dict:
    now = datetime.now(timezone.utc)
    week_ago = (now - timedelta(days=7)).isoformat()

    def count(model, *where) -> int:
        q = select(func.count()).select_from(model)
        for w in where:
            q = q.where(w)
        return db.scalar(q) or 0

    # North-star: weekly connected learners = users who sent >=1 human-to-human
    # room message this week.
    connected = len({m.author_id for m in db.scalars(
        select(RoomMessage).where(RoomMessage.created_at >= week_ago,
                                  RoomMessage.author_id != None))})  # noqa: E711
    proposed = count(MatchEvent, MatchEvent.created_at >= week_ago)
    accepted = count(MatchEvent, MatchEvent.created_at >= week_ago,
                     MatchEvent.status == "accepted")
    return {
        "users_total": count(User, User.deleted_at == None),  # noqa: E711
        "users_new_7d": count(User, User.created_at >= week_ago),
        "sessions_active_7d": count(LearningSession,
                                    LearningSession.last_activity_at >= week_ago),
        "matches_proposed_7d": proposed,
        "matches_accepted_7d": accepted,
        "match_accept_rate_7d": round(accepted / proposed, 3) if proposed else None,
        "rooms_total": count(Room),
        "room_messages_7d": count(RoomMessage, RoomMessage.created_at >= week_ago),
        "weekly_connected_learners": connected,
        "open_reports": count(Report, Report.status == "open"),
    }
