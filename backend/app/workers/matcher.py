"""Async matcher worker (D1): hourly pass over discoverable users' profiles.

Idempotent: skips pairs with an existing non-expired match event, respects
blocks, per-user daily proposal cap, and discoverability/verification gates.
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
    User,
    UserProfile,
)
from app.services.embeddings import from_blob
from app.services.matching import LabelSimilarity, profile_labels, score_pair


def _pair_key(a: str, b: str) -> str:
    return json.dumps(sorted([a, b]))


def _eligible_users(db: DbSession) -> dict[str, UserProfile]:
    """Verified + discoverable + active in the last 7 days, with a profile."""
    week_ago = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    out: dict[str, UserProfile] = {}
    for user in db.scalars(select(User).where(User.email_verified == True,  # noqa: E712
                                              User.deleted_at == None)):  # noqa: E711
        settings = json.loads(user.settings or "{}")
        if not settings.get("discoverable", True):
            continue
        active = db.scalar(
            select(LearningSession.id)
            .where(LearningSession.user_id == user.id,
                   LearningSession.last_activity_at >= week_ago)
            .limit(1)
        )
        if not active:
            continue
        profile = db.get(UserProfile, user.id)
        if profile and profile.interest_vector:
            out[user.id] = profile
    return out


def run_matcher(db: DbSession, now: datetime | None = None) -> list[MatchEvent]:
    s = get_settings()
    now = now or datetime.now(timezone.utc)
    today = now.date().isoformat()

    profiles = _eligible_users(db)
    if len(profiles) < 2:
        return []

    blocked: set[frozenset] = {
        frozenset((b.blocker_id, b.blocked_id))
        for b in db.scalars(select(Block))
    }
    existing_pairs: set[str] = set()
    proposals_today: dict[str, int] = {}
    for ev in db.scalars(select(MatchEvent)):
        uids = json.loads(ev.user_ids)
        if ev.status in ("proposed", "accepted") or ev.expires_at > now.isoformat():
            existing_pairs.add(_pair_key(*uids[:2]))
        if ev.created_at[:10] == today and ev.status == "proposed":
            for u in uids:
                proposals_today[u] = proposals_today.get(u, 0) + 1

    label_sim = LabelSimilarity()
    labels_by_user = {u: profile_labels(p.topic_labels) for u, p in profiles.items()}
    label_sim.prime([x["label"] for labels in labels_by_user.values() for x in labels])

    candidates = []
    for a, b in itertools.combinations(sorted(profiles), 2):
        if frozenset((a, b)) in blocked or _pair_key(a, b) in existing_pairs:
            continue
        cos = float(from_blob(profiles[a].interest_vector)
                    @ from_blob(profiles[b].interest_vector))
        if cos < s.match_cosine_min:
            continue
        score, shared, parts = score_pair(
            cos, labels_by_user[a], labels_by_user[b],
            recency_boost=1.0, label_sim=label_sim,
        )
        if shared:
            candidates.append((score, a, b, shared, parts))

    created: list[MatchEvent] = []
    for score, a, b, shared, parts in sorted(candidates, reverse=True):
        if (proposals_today.get(a, 0) >= s.match_daily_cap
                or proposals_today.get(b, 0) >= s.match_daily_cap):
            continue
        ev = MatchEvent(
            kind="async",
            user_ids=json.dumps(sorted([a, b])),
            score=round(score, 4),
            topic_overlap=json.dumps(shared),
            parts=json.dumps(parts),
            expires_at=(now + timedelta(days=s.match_expiry_days)).isoformat(),
        )
        db.add(ev)
        db.flush()
        for u in (a, b):
            proposals_today[u] = proposals_today.get(u, 0) + 1
            db.add(Notification(user_id=u, type="match_proposed",
                                payload=json.dumps({"match_id": ev.id,
                                                    "topics": shared})))
        created.append(ev)
    db.commit()
    return created


def expire_matches(db: DbSession, now: datetime | None = None) -> int:
    now_iso = (now or datetime.now(timezone.utc)).isoformat()
    n = 0
    for ev in db.scalars(select(MatchEvent).where(MatchEvent.status == "proposed")):
        if ev.expires_at < now_iso:
            ev.status = "expired"
            n += 1
    db.commit()
    return n
