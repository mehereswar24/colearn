"""Live matching (D4): pair users whose *sessions* are active right now.

Runs every ~60s. Session vectors (not profiles) so it matches what someone is
learning at this moment. Cooldown: max 1 live prompt per user per 2h.
"""
import itertools
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from app.core.config import get_settings
from app.models import (
    Block,
    LearningSession,
    MatchEvent,
    Notification,
    TopicSnapshot,
    User,
)
from app.services.embeddings import from_blob

ACTIVE_WINDOW_MIN = 10
LIVE_COOLDOWN_HOURS = 2


def _latest_labels(db: DbSession, session_id: str) -> set[str]:
    snap = db.scalar(select(TopicSnapshot)
                     .where(TopicSnapshot.session_id == session_id)
                     .order_by(TopicSnapshot.created_at.desc()).limit(1))
    if snap is None:
        return set()
    return {t["label"] for t in json.loads(snap.topics)}


def run_live_matcher(db: DbSession, now: datetime | None = None) -> list[MatchEvent]:
    s = get_settings()
    now = now or datetime.now(timezone.utc)
    active_cutoff = (now - timedelta(minutes=ACTIVE_WINDOW_MIN)).isoformat()
    cooldown_cutoff = (now - timedelta(hours=LIVE_COOLDOWN_HOURS)).isoformat()

    # one most-recent active session per eligible user
    by_user: dict[str, LearningSession] = {}
    for sess in db.scalars(select(LearningSession).where(
            LearningSession.last_activity_at >= active_cutoff,
            LearningSession.incognito == False,  # noqa: E712
            LearningSession.session_vector != None)):  # noqa: E711
        user = db.get(User, sess.user_id)
        if user is None or not user.email_verified or user.deleted_at:
            continue
        if not json.loads(user.settings or "{}").get("discoverable", True):
            continue
        cur = by_user.get(sess.user_id)
        if cur is None or (sess.last_activity_at or "") > (cur.last_activity_at or ""):
            by_user[sess.user_id] = sess
    if len(by_user) < 2:
        return []

    blocked = {frozenset((b.blocker_id, b.blocked_id))
               for b in db.scalars(select(Block))}
    on_cooldown: set[str] = set()
    open_pairs: set[frozenset] = set()
    for ev in db.scalars(select(MatchEvent)):
        uids = json.loads(ev.user_ids)
        if ev.kind == "live" and ev.created_at >= cooldown_cutoff:
            on_cooldown.update(uids)
        if ev.status in ("proposed", "accepted"):
            open_pairs.add(frozenset(uids[:2]))

    created = []
    for a, b in itertools.combinations(sorted(by_user), 2):
        if a in on_cooldown or b in on_cooldown:
            continue
        pair = frozenset((a, b))
        if pair in blocked or pair in open_pairs:
            continue
        cos = float(from_blob(by_user[a].session_vector)
                    @ from_blob(by_user[b].session_vector))
        if cos < s.live_cosine_min:
            continue
        shared = _latest_labels(db, by_user[a].id) & _latest_labels(db, by_user[b].id)
        if not shared:
            continue
        ev = MatchEvent(kind="live", user_ids=json.dumps(sorted([a, b])),
                        score=round(cos, 4), topic_overlap=json.dumps(sorted(shared)),
                        expires_at=(now + timedelta(hours=1)).isoformat())
        db.add(ev)
        db.flush()
        for u in (a, b):
            on_cooldown.add(u)
            db.add(Notification(user_id=u, type="live_match",
                                payload=json.dumps({"match_id": ev.id,
                                                    "topics": sorted(shared)})))
        created.append(ev)
    db.commit()
    return created
