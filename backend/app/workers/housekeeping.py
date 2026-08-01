"""Periodic maintenance: room archival (E1), account purge (A4), digests (I2)."""
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session as DbSession

from app.models import (
    Artifact,
    AuthSession,
    LearningSession,
    MatchEvent,
    Message,
    Notification,
    Room,
    RoomMember,
    RoomMessage,
    TopicSnapshot,
    User,
    UserProfile,
)
from app.services import email as email_svc

ROOM_ARCHIVE_AFTER_DAYS = 14
DELETE_GRACE_DAYS = 7


def archive_stale_rooms(db: DbSession, now: datetime | None = None) -> int:
    """Ephemeral rooms idle 14+ days archive with a farewell note artifact."""
    now = now or datetime.now(timezone.utc)
    cutoff = (now - timedelta(days=ROOM_ARCHIVE_AFTER_DAYS)).isoformat()
    n = 0
    for room in db.scalars(select(Room).where(
            Room.kind == "ephemeral", Room.archived_at == None)):  # noqa: E711
        if (room.last_activity_at or room.created_at) >= cutoff:
            continue
        room.archived_at = now.isoformat()
        summary = room.rolling_summary or "This room wound down quietly."
        db.add(Artifact(room_id=room.id, kind="note", title="Farewell summary",
                        content=json.dumps({"blocks": [{
                            "id": "farewell", "author_id": None,
                            "md": f"**This room was archived after "
                                  f"{ROOM_ARCHIVE_AFTER_DAYS} days of quiet.**\n\n"
                                  f"{summary}"}]})))
        n += 1
    db.commit()
    return n


def purge_deleted_users(db: DbSession, now: datetime | None = None) -> int:
    """Hard-delete accounts past the grace window. Room/forum messages keep
    their rows; the dangling author renders as 'deleted-user'."""
    now = now or datetime.now(timezone.utc)
    cutoff = (now - timedelta(days=DELETE_GRACE_DAYS)).isoformat()
    n = 0
    for user in db.scalars(select(User).where(
            User.delete_requested_at != None,  # noqa: E711
            User.delete_requested_at < cutoff)):
        for sess in db.scalars(select(LearningSession)
                               .where(LearningSession.user_id == user.id)):
            db.execute(delete(Message).where(Message.session_id == sess.id))
            db.delete(sess)
        db.execute(delete(TopicSnapshot).where(TopicSnapshot.user_id == user.id))
        db.execute(delete(UserProfile).where(UserProfile.user_id == user.id))
        db.execute(delete(AuthSession).where(AuthSession.user_id == user.id))
        db.execute(delete(RoomMember).where(RoomMember.user_id == user.id))
        db.execute(delete(Notification).where(Notification.user_id == user.id))
        db.delete(user)
        n += 1
    db.commit()
    return n


def send_digests(db: DbSession, cadence: str = "weekly") -> int:
    """I2: digest emails via the configured transport (disk in dev)."""
    from app.services.forums import suggested_forums
    sent = 0
    for user in db.scalars(select(User).where(
            User.deleted_at == None, User.email_verified == True)):  # noqa: E711,E712
        settings = json.loads(user.settings or "{}")
        if settings.get("digest_email", "weekly") != cadence:
            continue
        waiting = 0
        for ev in db.scalars(select(MatchEvent)
                             .where(MatchEvent.status == "proposed")):
            uids = json.loads(ev.user_ids)
            if user.id in uids and json.loads(ev.responses).get(user.id) is None:
                waiting += 1
        unread = len(db.scalars(select(Notification).where(
            Notification.user_id == user.id,
            Notification.read_at == None)).all())  # noqa: E711
        profile = db.get(UserProfile, user.id)
        topics = ([x["label"] for x in json.loads(profile.topic_labels)[:3]]
                  if profile else [])
        suggestions = suggested_forums(db, user.id)
        body = email_svc.compose_digest(
            user.handle, waiting, unread, topics,
            suggestions[0][0].name if suggestions else None)
        from app.api.auth import unsubscribe_token
        body += ("\n\nUnsubscribe: http://localhost:8020/api/v1/unsubscribe/"
                 f"{user.id}/{unsubscribe_token(user.id)}")
        email_svc.send(user.email, "Your CoLearn week", body)
        sent += 1
    return sent
