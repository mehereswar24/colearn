"""Unit tests for LLM-free logic: canonicalizer, vectors, matcher scoring."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.embeddings import from_blob, normalize, to_blob
from app.services.matching import level_compat, score_pair, shared_labels
from app.services.topics import canonicalize_label
from app.services.vectors import VectorIndex, profile_vector, session_vector


class FakeLabelSim:
    def __init__(self, sims=None):
        self.sims = sims or {}

    def sim(self, a, b):
        return self.sims.get((a, b), self.sims.get((b, a), 0.0))


def test_canonicalize_label():
    assert canonicalize_label("ML: Transformer  Attention") == "ml: transformer attention"
    assert canonicalize_label("eigenvalues") == "other: eigenvalues"
    assert canonicalize_label("bogusdomain: thing") == "other: thing"
    assert canonicalize_label("math: one two three four five six") == "math: one two three four"
    assert canonicalize_label("math:") is None


def test_blob_roundtrip():
    v = normalize(np.array([3.0, 4.0], dtype=np.float32))
    assert np.allclose(from_blob(to_blob(v)), v)
    assert abs(float(np.linalg.norm(v)) - 1.0) < 1e-6


def test_session_vector_recency_weighting():
    old = normalize(np.array([1.0, 0.0], dtype=np.float32))
    new = normalize(np.array([0.0, 1.0], dtype=np.float32))
    sv = session_vector([
        ("2026-08-01T10:00:00+00:00", to_blob(old)),
        ("2026-08-01T12:00:00+00:00", to_blob(new)),  # 2h newer, tau=30min
    ])
    # newer snapshot must dominate
    assert sv[1] > 0.95 and sv[0] < 0.3


def test_profile_vector_empty():
    assert profile_vector([]) is None


def test_vector_index_search_excludes():
    idx = VectorIndex()
    a = normalize(np.array([1.0, 0.0], dtype=np.float32))
    b = normalize(np.array([0.9, 0.1], dtype=np.float32))
    idx.load([("a", a), ("b", b)])
    got = idx.search(a, k=5, exclude_ids={"a"})
    assert [g[0] for g in got] == ["b"]


def test_shared_labels_exact_and_fuzzy():
    la = [{"label": "ml: transformer attention"}]
    lb_exact = [{"label": "ml: transformer attention"}]
    lb_fuzzy = [{"label": "ml: attention mechanisms"}]
    lb_crossdom = [{"label": "math: attention"}]
    sim = FakeLabelSim({("ml: transformer attention", "ml: attention mechanisms"): 0.9})
    assert shared_labels(la, lb_exact, sim) == ["ml: transformer attention"]
    assert shared_labels(la, lb_fuzzy, sim) == ["ml: transformer attention"]
    assert shared_labels(la, lb_crossdom, sim) == []


def test_level_compat():
    a = [{"label": "x", "level": "intro"}]
    b_same = [{"label": "x", "level": "intro"}]
    b_far = [{"label": "x", "level": "advanced"}]
    assert level_compat(a, b_same, ["x"]) == 1.0
    assert level_compat(a, b_far, ["x"]) == 0.4


def test_score_pair_weights_sum():
    la = [{"label": "ml: rag", "level": "intro"}]
    lb = [{"label": "ml: rag", "level": "intro"}]
    score, shared, parts = score_pair(1.0, la, lb, 1.0, FakeLabelSim())
    # perfect pair: 0.6 + 0.2 + 0.1 + 0.1 = 1.0
    assert abs(score - 1.0) < 1e-9
    assert shared == ["ml: rag"]
