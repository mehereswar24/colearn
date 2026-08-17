"""Snapshot worker (B5): windows a session's messages, extracts topics, embeds,
persists TopicSnapshot rows, and refreshes the session vector (C1)."""
import json
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from app.core.config import get_settings
from app.models import LearningSession, Message, TopicSnapshot
from app.services.embeddings import embed_text, to_blob
from app.services.topics import extract_topics
from app.services.vectors import session_vector


def _windows(messages: list[Message]) -> list[list[Message]]:
    """Non-overlapping windows of up to `snapshot_window_max_messages`, stepping
    every `snapshot_trigger_messages` new messages (Phase 0 batch mode processes
    the whole session)."""
    s = get_settings()
    step, size = s.snapshot_trigger_messages, s.snapshot_window_max_messages
    wins, i = [], 0
    while i < len(messages):
        win = messages[i : i + size]
        if len(win) >= 2:
            wins.append(win)
        i += max(step, len(win)) if len(win) < size else step
        if len(win) < size:
            break
    return wins


def window_text(win: list[Message]) -> str:
    return "\n".join(
        f"{'Student' if m.role == 'user' else 'Tutor'}: {m.content}" for m in win
    )


def sweep_pending(db: DbSession, active_days: int = 7,
                  now: datetime | None = None) -> int:
    """Hourly retry net (B5): sessions with enough unprocessed messages whose
    inline snapshot attempt failed (e.g. one flaky LLM extraction) get another
    pass, so a user who stops chatting right at the trigger still gets profiled.

    `now` is injectable so the active-window cutoff can be tested against a
    fixed clock rather than wall time.
    """
    from datetime import timedelta, timezone

    from app.services import tutor
    from app.services.profiles import build_user_profile

    now = now or datetime.now(timezone.utc)
    cutoff = (now - timedelta(days=active_days)).isoformat()
    done = 0
    for sess in db.scalars(
        select(LearningSession).where(
            LearningSession.incognito == False,  # noqa: E712
            LearningSession.last_activity_at >= cutoff,
        )
    ):
        if tutor.snapshot_due(db, sess) and tutor.snapshot_new_window(db, sess):
            build_user_profile(db, sess.user_id)
            done += 1
    return done


def process_session(db: DbSession, session_id: str) -> int:
    """Derive snapshots for a session. Returns number of snapshots created.
    Incognito sessions never produce snapshots (B5)."""
    sess = db.get(LearningSession, session_id)
    if sess is None or sess.incognito:
        return 0
    msgs = list(
        db.scalars(
            select(Message)
            .where(Message.session_id == session_id)
            .order_by(Message.created_at)
        )
    )
    created = 0
    for win in _windows(msgs):
        text = window_text(win)
        extracted = extract_topics(text)
        if extracted is None or not extracted["topics"]:
            continue  # non-learning window or extractor failure -> no snapshot
        vec = embed_text(text)
        db.add(
            TopicSnapshot(
                session_id=session_id,
                user_id=sess.user_id,
                topics=json.dumps(extracted["topics"]),
                difficulty=extracted["difficulty"],
                language=extracted["language"],
                embedding=to_blob(vec),
                first_msg_id=win[0].id,
                last_msg_id=win[-1].id,
                created_at=win[-1].created_at,
            )
        )
        created += 1
    if created:
        snaps = db.scalars(
            select(TopicSnapshot).where(TopicSnapshot.session_id == session_id)
        ).all()
        sv = session_vector([(sn.created_at, sn.embedding) for sn in snaps])
        if sv is not None:
            sess.session_vector = to_blob(sv)
    db.commit()
    return created
