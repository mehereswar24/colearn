"""Live matcher (D4): active-session pairing, cooldown, gates. No LLM."""
import json
from datetime import datetime, timedelta, timezone

import numpy as np

from app.models import LearningSession, TopicSnapshot, User
from app.services.embeddings import normalize, to_blob
from app.workers.live_matcher import run_live_matcher

NOW = datetime(2026, 8, 1, 12, 0, 0, tzinfo=timezone.utc)


def _vec(axis: int, noise: float = 0.0) -> np.ndarray:
    v = np.zeros(768, dtype=np.float32)
    v[axis] = 1.0
    if noise:
        v[axis + 1] = noise
    return normalize(v)


def _mk_active(db, uid, vec, labels, minutes_ago=2):
    db.add(User(id=uid, email=f"{uid}@x.com", handle=f"h-{uid}",
                email_verified=True))
    ts = (NOW - timedelta(minutes=minutes_ago)).isoformat()
    sess = LearningSession(id=f"{uid}-s", user_id=uid,
                           session_vector=to_blob(vec), last_activity_at=ts)
    db.add(sess)
    db.add(TopicSnapshot(session_id=sess.id, user_id=uid,
                         topics=json.dumps([{"label": l, "confidence": 0.9}
                                            for l in labels]),
                         embedding=to_blob(vec), created_at=ts))
    db.commit()


def test_live_match_active_pair(db):
    _mk_active(db, "a", _vec(0, 0.1), ["ml: rag"])
    _mk_active(db, "b", _vec(0, 0.15), ["ml: rag"])
    _mk_active(db, "c", _vec(0, 0.12), ["ml: rag"], minutes_ago=45)  # stale
    created = run_live_matcher(db, NOW)
    assert len(created) == 1
    assert json.loads(created[0].user_ids) == ["a", "b"]
    assert created[0].kind == "live"


def test_live_cooldown_prevents_repeat(db):
    _mk_active(db, "a", _vec(0, 0.1), ["ml: rag"])
    _mk_active(db, "b", _vec(0, 0.15), ["ml: rag"])
    first = run_live_matcher(db, NOW)
    assert len(first) == 1
    # decline it so the pair isn't "open", then rerun within cooldown
    first[0].status = "declined"
    first[0].created_at = NOW.isoformat()  # pin to the test clock
    db.commit()
    assert run_live_matcher(db, NOW + timedelta(minutes=30)) == []
    # after the 2h cooldown, eligible again (sessions still active at that time)
    for sess in db.query(LearningSession).all():
        sess.last_activity_at = (NOW + timedelta(hours=3)).isoformat()
    db.commit()
    assert len(run_live_matcher(db, NOW + timedelta(hours=3, minutes=1))) == 1


def test_live_label_overlap_required(db):
    _mk_active(db, "a", _vec(0), ["ml: rag"])
    _mk_active(db, "b", _vec(0), ["math: eigenvalues"])
    assert run_live_matcher(db, NOW) == []
