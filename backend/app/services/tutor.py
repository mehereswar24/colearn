"""Tutor service (B2/B4): context assembly, streaming reply, auto-title,
rolling summary, and snapshot triggering."""
import json
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from app.core.config import get_settings
from app.models import LearningSession, Message, TopicSnapshot
from app.services.llm import complete, stream

TUTOR_SYSTEM = """You are CoLearn's AI assistant — a capable general-purpose
assistant, like Claude or ChatGPT. Help with anything: questions, writing,
code, analysis, planning, brainstorming, debugging, math, everyday tasks.

- Be direct and concrete. Put code in fenced blocks with the language tag.
- Use markdown (headings, lists, tables) when it makes the answer clearer.
- Match depth to the ask: short question, short answer.

When the user is clearly LEARNING something (studying a topic, asking to
understand rather than just to get an answer), shift into tutor mode:
- Calibrate to their level the first time a new topic comes up.
- Examples first, then the principle. Prefer guiding questions when they're close.
- One concept per reply; slow down and simplify if they're frustrated."""

TITLE_SYSTEM = "Title this tutoring chat in at most 6 words. Return only the title, no quotes."

SUMMARY_SYSTEM = """Merge the previous summary and new messages into an updated
summary of this tutoring session in at most 200 words. Keep: topics covered,
student's level and goals, open questions. Return only the summary."""


def build_context(db: DbSession, session: LearningSession) -> list[dict]:
    msgs = db.scalars(
        select(Message)
        .where(Message.session_id == session.id)
        .order_by(Message.created_at.desc())
        .limit(12)
    ).all()[::-1]
    context: list[dict] = []
    if session.rolling_summary:
        context.append({
            "role": "user",
            "content": f"[Context — summary of our conversation so far: {session.rolling_summary}]",
        })
        context.append({"role": "assistant", "content": "Understood, continuing from there."})
    for m in msgs:
        context.append({"role": m.role, "content": m.content})
    return context


def stream_reply(db: DbSession, session: LearningSession):
    yield from stream("tutor", TUTOR_SYSTEM, build_context(db, session))


def maybe_title(db: DbSession, session: LearningSession, n_messages: int) -> None:
    if session.title_locked or n_messages not in (2, 10):
        return
    msgs = db.scalars(
        select(Message).where(Message.session_id == session.id)
        .order_by(Message.created_at).limit(6)
    ).all()
    text = "\n".join(f"{m.role}: {m.content[:300]}" for m in msgs)
    try:
        title = complete("extractor", TITLE_SYSTEM,
                         [{"role": "user", "content": text}], max_tokens=30)
        session.title = title.strip().strip('"')[:80]
        db.commit()
    except Exception:
        pass  # titles are cosmetic; never fail the chat over one


def maybe_summarize(db: DbSession, session: LearningSession, n_messages: int) -> None:
    if n_messages % 20 != 0 or n_messages == 0:
        return
    msgs = db.scalars(
        select(Message).where(Message.session_id == session.id)
        .order_by(Message.created_at.desc()).limit(20)
    ).all()[::-1]
    text = "\n".join(f"{m.role}: {m.content[:500]}" for m in msgs)
    prev = session.rolling_summary or "(none)"
    try:
        session.rolling_summary = complete(
            "extractor", SUMMARY_SYSTEM,
            [{"role": "user", "content": f"Previous summary: {prev}\n\nNew messages:\n{text}"}],
            max_tokens=300,
        ).strip()
        db.commit()
    except Exception:
        pass


def snapshot_due(db: DbSession, session: LearningSession) -> bool:
    """B5 trigger: every `snapshot_trigger_messages` new messages since the
    last snapshotted message."""
    if session.incognito:
        return False
    s = get_settings()
    last_snap = db.scalar(
        select(TopicSnapshot).where(TopicSnapshot.session_id == session.id)
        .order_by(TopicSnapshot.created_at.desc()).limit(1)
    )
    since = select(func.count()).select_from(Message).where(
        Message.session_id == session.id
    )
    if last_snap:
        anchor = db.get(Message, last_snap.last_msg_id)
        if anchor:
            since = since.where(Message.created_at > anchor.created_at)
    return (db.scalar(since) or 0) >= s.snapshot_trigger_messages


def touch(db: DbSession, session: LearningSession) -> None:
    session.last_activity_at = datetime.now(timezone.utc).isoformat()
    db.commit()


def snapshot_new_window(db: DbSession, session: LearningSession) -> int:
    """Process only messages newer than the last snapshot (incremental B5)."""
    from app.services.embeddings import embed_text, to_blob
    from app.services.topics import extract_topics
    from app.services.vectors import session_vector
    from app.workers.snapshot import window_text

    s = get_settings()
    last_snap = db.scalar(
        select(TopicSnapshot).where(TopicSnapshot.session_id == session.id)
        .order_by(TopicSnapshot.created_at.desc()).limit(1)
    )
    q = select(Message).where(Message.session_id == session.id).order_by(Message.created_at)
    msgs = db.scalars(q).all()
    if last_snap:
        anchor = db.get(Message, last_snap.last_msg_id)
        if anchor:
            msgs = [m for m in msgs if m.created_at > anchor.created_at]
    win = msgs[-s.snapshot_window_max_messages:]
    if len(win) < 2:
        return 0
    extracted = extract_topics(window_text(win))
    if not extracted or not extracted["topics"]:
        return 0
    vec = embed_text(window_text(win))
    db.add(TopicSnapshot(
        session_id=session.id, user_id=session.user_id,
        topics=json.dumps(extracted["topics"]),
        difficulty=extracted["difficulty"], language=extracted["language"],
        embedding=to_blob(vec),
        first_msg_id=win[0].id, last_msg_id=win[-1].id,
        created_at=win[-1].created_at,
    ))
    snaps = db.scalars(
        select(TopicSnapshot).where(TopicSnapshot.session_id == session.id)
    ).all()
    sv = session_vector([(sn.created_at, sn.embedding) for sn in snaps])
    if sv is not None:
        session.session_vector = to_blob(sv)
    db.commit()
    return 1
