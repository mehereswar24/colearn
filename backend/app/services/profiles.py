"""Profile builder (C2/C3): aggregates a user's sessions into interest_vector
and topic_labels [{label, strength, level}]."""
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from app.models import LearningSession, TopicSnapshot, UserProfile
from app.services.embeddings import to_blob
from app.services.vectors import profile_vector


def build_user_profile(db: DbSession, user_id: str) -> UserProfile | None:
    sessions = db.scalars(
        select(LearningSession).where(
            LearningSession.user_id == user_id,
            LearningSession.incognito == False,  # noqa: E712
            LearningSession.session_vector != None,  # noqa: E711
        )
    ).all()
    snaps = db.scalars(
        select(TopicSnapshot).where(TopicSnapshot.user_id == user_id)
    ).all()
    snap_count = Counter(s.session_id for s in snaps)

    vec = profile_vector(
        [
            (s.last_activity_at or s.created_at, s.session_vector, snap_count[s.id])
            for s in sessions
            if snap_count[s.id]
        ]
    )
    if vec is None:
        return None

    strength: dict[str, float] = defaultdict(float)
    levels: dict[str, Counter] = defaultdict(Counter)
    now = datetime.now(timezone.utc)
    for snap in snaps:
        ts = datetime.fromisoformat(snap.created_at)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        age_days = max(0.0, (now - ts).total_seconds() / 86400.0)
        recency = 0.5 ** (age_days / 7.0)
        for t in json.loads(snap.topics):
            strength[t["label"]] += t.get("confidence", 0.5) * recency
            levels[t["label"]][snap.difficulty or "intro"] += 1

    labels = [
        {
            "label": label,
            "strength": round(s, 4),
            "level": levels[label].most_common(1)[0][0],
        }
        for label, s in sorted(strength.items(), key=lambda kv: -kv[1])[:20]
    ]

    profile = db.get(UserProfile, user_id) or UserProfile(user_id=user_id)
    profile.interest_vector = to_blob(vec)
    profile.topic_labels = json.dumps(labels)
    profile.updated_at = now.isoformat()
    db.merge(profile)
    db.commit()
    return profile
