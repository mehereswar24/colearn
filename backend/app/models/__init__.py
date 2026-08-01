import uuid
from datetime import datetime, timezone

from sqlalchemy import ForeignKey, Index, LargeBinary, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


def uid() -> str:
    return uuid.uuid4().hex


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    email: Mapped[str] = mapped_column(unique=True)
    password_hash: Mapped[str] = mapped_column(default="")
    handle: Mapped[str] = mapped_column(unique=True)
    handle_changed_at: Mapped[str | None] = mapped_column(default=None)
    email_verified: Mapped[bool] = mapped_column(default=False)
    role: Mapped[str] = mapped_column(default="user")
    settings: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[str] = mapped_column(default=utcnow)
    deleted_at: Mapped[str | None] = mapped_column(default=None)


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    token_hash: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[str] = mapped_column(default=utcnow)
    last_seen_at: Mapped[str] = mapped_column(default=utcnow)
    expires_at: Mapped[str]


class VerificationCode(Base):
    __tablename__ = "verification_codes"

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    code: Mapped[str]
    expires_at: Mapped[str]


class LearningSession(Base):
    __tablename__ = "learning_sessions"

    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str | None] = mapped_column(default=None)
    title_locked: Mapped[bool] = mapped_column(default=False)
    incognito: Mapped[bool] = mapped_column(default=False)
    rolling_summary: Mapped[str | None] = mapped_column(Text, default=None)
    session_vector: Mapped[bytes | None] = mapped_column(LargeBinary, default=None)
    last_activity_at: Mapped[str | None] = mapped_column(default=None)
    created_at: Mapped[str] = mapped_column(default=utcnow)


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (Index("ix_messages_session_created", "session_id", "created_at"),)

    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    session_id: Mapped[str] = mapped_column(ForeignKey("learning_sessions.id"))
    role: Mapped[str]  # user | assistant
    content: Mapped[str] = mapped_column(Text)
    interrupted: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[str] = mapped_column(default=utcnow)


class TopicSnapshot(Base):
    __tablename__ = "topic_snapshots"

    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    session_id: Mapped[str] = mapped_column(ForeignKey("learning_sessions.id"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    topics: Mapped[str] = mapped_column(Text)  # json [{label, confidence}]
    difficulty: Mapped[str | None] = mapped_column(default=None)
    language: Mapped[str | None] = mapped_column(default=None)
    embedding: Mapped[bytes] = mapped_column(LargeBinary)
    first_msg_id: Mapped[str | None] = mapped_column(default=None)
    last_msg_id: Mapped[str | None] = mapped_column(default=None)
    created_at: Mapped[str] = mapped_column(default=utcnow)


class UserProfile(Base):
    __tablename__ = "user_profiles"

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    interest_vector: Mapped[bytes | None] = mapped_column(LargeBinary, default=None)
    topic_labels: Mapped[str] = mapped_column(Text, default="[]")  # json [{label, strength, level}]
    updated_at: Mapped[str] = mapped_column(default=utcnow)


class MatchEvent(Base):
    __tablename__ = "match_events"

    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    kind: Mapped[str] = mapped_column(default="async")  # async|live|group
    user_ids: Mapped[str] = mapped_column(Text)  # json array, sorted
    score: Mapped[float] = mapped_column(default=0.0)
    topic_overlap: Mapped[str] = mapped_column(Text, default="[]")  # json labels
    parts: Mapped[str] = mapped_column(Text, default="{}")  # json score breakdown
    status: Mapped[str] = mapped_column(default="proposed", index=True)
    responses: Mapped[str] = mapped_column(Text, default="{}")  # json {user_id: accept|decline}
    room_id: Mapped[str | None] = mapped_column(default=None)
    feedback: Mapped[str] = mapped_column(Text, default="{}")  # json {user_id: up|down}
    created_at: Mapped[str] = mapped_column(default=utcnow)
    expires_at: Mapped[str] = mapped_column(default="")


class Room(Base):
    __tablename__ = "rooms"

    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    kind: Mapped[str] = mapped_column(default="ephemeral")  # ephemeral|persistent|thread
    name: Mapped[str | None] = mapped_column(default=None)
    description: Mapped[str | None] = mapped_column(Text, default=None)
    topic_labels: Mapped[str] = mapped_column(Text, default="[]")
    match_id: Mapped[str | None] = mapped_column(ForeignKey("match_events.id"),
                                                 unique=True, default=None)
    rolling_summary: Mapped[str | None] = mapped_column(Text, default=None)
    last_activity_at: Mapped[str | None] = mapped_column(default=None)
    archived_at: Mapped[str | None] = mapped_column(default=None)
    created_at: Mapped[str] = mapped_column(default=utcnow)


class RoomMember(Base):
    __tablename__ = "room_members"

    room_id: Mapped[str] = mapped_column(ForeignKey("rooms.id"), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    role: Mapped[str] = mapped_column(default="member")  # member|founder
    joined_at: Mapped[str] = mapped_column(default=utcnow)
    last_read_msg_id: Mapped[str | None] = mapped_column(default=None)


class RoomMessage(Base):
    __tablename__ = "room_messages"
    __table_args__ = (
        Index("ix_room_messages_room_created", "room_id", "created_at"),
        Index("uq_room_msg_client", "room_id", "author_id", "client_msg_id", unique=True),
    )

    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    room_id: Mapped[str] = mapped_column(ForeignKey("rooms.id"))
    author_id: Mapped[str | None] = mapped_column(default=None)  # None -> facilitator
    client_msg_id: Mapped[str | None] = mapped_column(default=None)
    kind: Mapped[str] = mapped_column(default="text")  # text|shared_excerpt|system
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(default=utcnow)


class Block(Base):
    __tablename__ = "blocks"

    blocker_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    blocked_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    created_at: Mapped[str] = mapped_column(default=utcnow)


class Report(Base):
    __tablename__ = "reports"

    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    reporter_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    subject_type: Mapped[str]  # user|room_message|match
    subject_id: Mapped[str]
    reason: Mapped[str]
    note: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(default="open", index=True)
    resolved_by: Mapped[str | None] = mapped_column(default=None)
    resolution: Mapped[str | None] = mapped_column(default=None)
    created_at: Mapped[str] = mapped_column(default=utcnow)


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    type: Mapped[str]
    payload: Mapped[str] = mapped_column(Text, default="{}")
    read_at: Mapped[str | None] = mapped_column(default=None)
    created_at: Mapped[str] = mapped_column(default=utcnow)


class Event(Base):
    __tablename__ = "events"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[str | None] = mapped_column(default=None)
    name: Mapped[str] = mapped_column(index=True)
    props: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[str] = mapped_column(default=utcnow)
