"""Matcher worker (D1): fixture vectors, blocks, caps, idempotency. No LLM."""
import json
from datetime import datetime, timezone

import numpy as np
import pytest

from app.models import Block, LearningSession, User, UserProfile
from app.services.embeddings import normalize, to_blob
from app.workers import matcher

NOW = datetime(2026, 8, 1, 12, 0, 0, tzinfo=timezone.utc)


def _mk_user(db, uid, vec, labels, discoverable=True):
    db.add(User(id=uid, email=f"{uid}@x.com", handle=f"h-{uid}",
                email_verified=True,
                settings=json.dumps({"discoverable": discoverable})))
    db.add(LearningSession(id=f"{uid}-s", user_id=uid,
                           last_activity_at=NOW.isoformat()))
    db.add(UserProfile(user_id=uid, interest_vector=to_blob(vec),
                       topic_labels=json.dumps(labels)))
    db.commit()


def _vec(seed_axis: int, noise: float = 0.0) -> np.ndarray:
    v = np.zeros(768, dtype=np.float32)
    v[seed_axis] = 1.0
    if noise:
        v[seed_axis + 1] = noise
    return normalize(v)


LABELS_RAG = [{"label": "ml: rag", "strength": 1.0, "level": "intro"}]
LABELS_EIG = [{"label": "math: eigenvalues", "strength": 1.0, "level": "intro"}]


@pytest.fixture(autouse=True)
def no_label_embeddings(monkeypatch):
    """Exact-label overlap only; fuzzy path is covered in test_pure_logic."""
    from app.services.matching import LabelSimilarity
    monkeypatch.setattr(LabelSimilarity, "prime", lambda self, labels: None)
    monkeypatch.setattr(LabelSimilarity, "sim", lambda self, a, b: 0.0)


def test_matches_similar_pair_not_dissimilar(db):
    _mk_user(db, "a", _vec(0, 0.3), LABELS_RAG)
    _mk_user(db, "b", _vec(0, 0.25), LABELS_RAG)
    _mk_user(db, "c", _vec(400), LABELS_EIG)
    created = matcher.run_matcher(db, NOW)
    pairs = [json.loads(e.user_ids) for e in created]
    assert ["a", "b"] in pairs
    assert all("c" not in p for p in pairs)


def test_label_overlap_required_even_at_high_cosine(db):
    _mk_user(db, "a", _vec(0), LABELS_RAG)
    _mk_user(db, "b", _vec(0), LABELS_EIG)  # identical vectors, no shared label
    assert matcher.run_matcher(db, NOW) == []


def test_blocked_pair_never_matched(db):
    _mk_user(db, "a", _vec(0), LABELS_RAG)
    _mk_user(db, "b", _vec(0), LABELS_RAG)
    db.add(Block(blocker_id="a", blocked_id="b"))
    db.commit()
    assert matcher.run_matcher(db, NOW) == []


def test_undiscoverable_excluded(db):
    _mk_user(db, "a", _vec(0), LABELS_RAG)
    _mk_user(db, "b", _vec(0), LABELS_RAG, discoverable=False)
    assert matcher.run_matcher(db, NOW) == []


def test_idempotent_rerun_no_duplicates(db):
    _mk_user(db, "a", _vec(0), LABELS_RAG)
    _mk_user(db, "b", _vec(0), LABELS_RAG)
    first = matcher.run_matcher(db, NOW)
    assert len(first) == 1
    assert matcher.run_matcher(db, NOW) == []


def test_daily_cap(db):
    # hub user "a" similar to b, c, d, e — cap is 3/day
    _mk_user(db, "a", _vec(0), LABELS_RAG)
    for uid in ("b", "c", "d", "e"):
        _mk_user(db, uid, _vec(0, 0.01), LABELS_RAG)
    created = matcher.run_matcher(db, NOW)
    per_user: dict[str, int] = {}
    for ev in created:
        for u in json.loads(ev.user_ids):
            per_user[u] = per_user.get(u, 0) + 1
    assert all(v <= 3 for v in per_user.values())


def test_expiry(db):
    from app.models import MatchEvent
    db.add(MatchEvent(user_ids=json.dumps(["a", "b"]),
                      expires_at="2020-01-01T00:00:00+00:00"))
    db.commit()
    assert matcher.expire_matches(db, NOW) == 1
    ev = db.query(MatchEvent).first()
    assert ev.status == "expired"
