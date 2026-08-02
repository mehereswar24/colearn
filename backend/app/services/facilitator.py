"""AI facilitator (E3): code-level trigger engine + prompt assembly.

The LLM never decides *whether* to speak — `TriggerEngine` does, from room
state. Facilitator context contains topic labels and room content only; private
tutor-chat text is structurally absent.
"""
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from app.models import Room, RoomMessage, User, UserProfile
from app.services.llm import complete

INTRO_SYSTEM = """You are the CoLearn facilitator, an AI participant in a small
study room that was just created because these learners were matched on shared
topics. Using ONLY the provided topic labels and levels, write a short warm
intro (max 120 words): what they share, one sentence per member about where
they seem to be, and exactly 2 concrete starter questions they could discuss.
No emojis in headers, no markdown headings."""

ANSWER_SYSTEM = """You are the CoLearn facilitator, an AI participant in a study
room of human learners. Be brief and concrete. Defer to the humans — your job is
to unblock, not to lecture. If members disagree factually, resolve it neutrally
with the correct answer. Never invent facts about members beyond the provided
topic labels. Max 150 words unless asked for depth."""

NUDGE_SYSTEM = """You are the CoLearn facilitator. The room went quiet after an
active discussion. Post ONE short nudge (max 60 words): either a natural next
question on their topic or a single quick quiz question. Do not summarize, do
not moralize."""

FACILITATOR_MSG_RATIO = 5      # <=1 AI message per 5 human messages (except @ai)
UNANSWERED_QUESTION_SECS = 120
SILENCE_NUDGE_SECS = 600
NUDGE_COOLDOWN_SECS = 7200
BURST_WINDOW_SECS = 1800
BURST_MIN_MSGS = 10


@dataclass
class RoomState:
    """Minimal facts the trigger engine needs; built from DB, testable without it."""
    now: datetime
    human_msgs_total: int = 0
    ai_msgs_total: int = 0
    last_msg_at: datetime | None = None
    last_msg_is_unanswered_question: bool = False
    last_question_at: datetime | None = None
    online_members: int = 0
    last_ai_nudge_at: datetime | None = None
    burst_msgs_last_30m: int = 0
    mentioned_ai: bool = False  # latest message contains @ai


@dataclass
class Decision:
    speak: bool
    mode: str = ""  # intro|answer|nudge
    reason: str = ""
    extra: dict = field(default_factory=dict)


class TriggerEngine:
    """Pure logic — unit-tested with a fake clock, zero LLM calls."""

    def on_message(self, st: RoomState) -> Decision:
        if st.mentioned_ai:
            return Decision(True, "answer", "mentioned")
        if not self._under_cap(st):
            return Decision(False, reason="cap")
        return Decision(False, reason="no_trigger")

    def on_tick(self, st: RoomState) -> Decision:
        """Periodic check (server timer) for time-based triggers."""
        if (st.last_msg_is_unanswered_question and st.last_question_at
                and st.online_members >= 2
                and (st.now - st.last_question_at).total_seconds() >= UNANSWERED_QUESTION_SECS
                and self._under_cap(st)):
            return Decision(True, "answer", "unanswered_question")
        if (st.last_msg_at
                and (st.now - st.last_msg_at).total_seconds() >= SILENCE_NUDGE_SECS
                and st.burst_msgs_last_30m >= BURST_MIN_MSGS
                and self._nudge_allowed(st)
                and self._under_cap(st)):
            return Decision(True, "nudge", "silence_after_burst")
        return Decision(False, reason="no_trigger")

    def _under_cap(self, st: RoomState) -> bool:
        return st.ai_msgs_total * FACILITATOR_MSG_RATIO < max(st.human_msgs_total, 1)

    def _nudge_allowed(self, st: RoomState) -> bool:
        if st.last_ai_nudge_at is None:
            return True
        return (st.now - st.last_ai_nudge_at).total_seconds() >= NUDGE_COOLDOWN_SECS


def level_cards(db: DbSession, room: Room) -> str:
    """Member cards from topic labels ONLY (privacy: no chat excerpts)."""
    from app.models import RoomMember
    lines = []
    room_labels = set(json.loads(room.topic_labels or "[]"))
    for member in db.scalars(select(RoomMember).where(RoomMember.room_id == room.id)):
        user = db.get(User, member.user_id)
        profile = db.get(UserProfile, member.user_id)
        labels = json.loads(profile.topic_labels) if profile else []
        relevant = [x for x in labels
                    if x["label"] in room_labels or not room_labels][:4]
        desc = ", ".join(f"{x['label']} ({x.get('level', 'intro')})" for x in relevant)
        lines.append(f"- {user.handle}: {desc or 'no topic data yet'}")
    return "\n".join(lines)


def recent_transcript(db: DbSession, room_id: str, limit: int = 20) -> str:
    msgs = db.scalars(
        select(RoomMessage).where(RoomMessage.room_id == room_id)
        .order_by(RoomMessage.created_at.desc()).limit(limit)
    ).all()[::-1]
    lines = []
    for m in msgs:
        if m.author_id is None:
            lines.append(f"Facilitator: {m.content}")
        else:
            user = db.get(User, m.author_id)
            lines.append(f"{user.handle if user else 'member'}: {m.content}")
    return "\n".join(lines)


def compose_intro(db: DbSession, room: Room) -> str:
    shared = ", ".join(json.loads(room.topic_labels or "[]")) or "your shared topics"
    prompt = (f"Shared topics: {shared}\n\nMembers:\n{level_cards(db, room)}")
    return complete("facilitator", INTRO_SYSTEM,
                    [{"role": "user", "content": prompt}], max_tokens=350)


def compose_answer(db: DbSession, room: Room) -> str:
    context = (
        f"Room topics: {', '.join(json.loads(room.topic_labels or '[]'))}\n"
        f"Room summary so far: {room.rolling_summary or '(new room)'}\n\n"
        f"Members:\n{level_cards(db, room)}\n\n"
        f"Recent messages:\n{recent_transcript(db, room.id)}"
    )
    return complete("facilitator", ANSWER_SYSTEM,
                    [{"role": "user", "content": context}], max_tokens=400)


def compose_nudge(db: DbSession, room: Room) -> str:
    context = (
        f"Room topics: {', '.join(json.loads(room.topic_labels or '[]'))}\n"
        f"Recent messages:\n{recent_transcript(db, room.id, limit=10)}"
    )
    return complete("facilitator", NUDGE_SYSTEM,
                    [{"role": "user", "content": context}], max_tokens=120)


def build_room_state(db: DbSession, room: Room, online_members: int,
                     now: datetime | None = None) -> RoomState:
    now = now or datetime.now(timezone.utc)
    msgs = db.scalars(
        select(RoomMessage).where(RoomMessage.room_id == room.id)
        .order_by(RoomMessage.created_at)
    ).all()
    human = [m for m in msgs if m.author_id is not None]
    ai = [m for m in msgs if m.author_id is None]
    # The automated welcome intro doesn't count toward the talkativeness cap —
    # otherwise a young room's first question goes unanswered.
    if msgs and msgs[0].author_id is None:
        ai = ai[1:]

    def ts(m: RoomMessage) -> datetime:
        dt = datetime.fromisoformat(m.created_at)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

    last = msgs[-1] if msgs else None
    last_is_q = bool(last is not None and last.author_id is not None
                     and last.content.rstrip().endswith("?"))
    burst = sum(1 for m in human
                if (now - ts(m)).total_seconds() <= BURST_WINDOW_SECS)
    nudges = [m for m in ai if m.kind == "system"]
    return RoomState(
        now=now,
        human_msgs_total=len(human),
        ai_msgs_total=len(ai),
        last_msg_at=ts(last) if last else None,
        last_msg_is_unanswered_question=last_is_q,
        last_question_at=ts(last) if last_is_q else None,
        online_members=online_members,
        last_ai_nudge_at=ts(nudges[-1]) if nudges else None,
        burst_msgs_last_30m=burst,
        mentioned_ai=bool(last is not None and last.author_id is not None
                          and "@ai" in last.content.lower()),
    )
