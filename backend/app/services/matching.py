"""Async matcher core (D1): candidate generation + scoring over profile vectors.

score = 0.6*cosine + 0.2*label_overlap_ratio + 0.1*level_compat + 0.1*recency
Gate: cosine >= match_cosine_min AND >=1 shared canonical label
      (exact match, or same domain prefix with label-embedding cosine >= label_cosine_min).
"""
import json
from dataclasses import dataclass, field

import numpy as np

from app.core.config import get_settings
from app.services.embeddings import embed_texts

_LEVELS = {"intro": 0, "intermediate": 1, "advanced": 2}
_LEVEL_COMPAT = {0: 1.0, 1: 0.7, 2: 0.4}


@dataclass
class Candidate:
    user_id: str
    other_id: str
    cosine: float
    shared_labels: list[str]
    score: float
    parts: dict = field(default_factory=dict)


class LabelSimilarity:
    """Cached embedding similarity between canonical labels (same-domain fuzzy match)."""

    def __init__(self) -> None:
        self._vecs: dict[str, np.ndarray] = {}

    def _vec(self, label: str) -> np.ndarray:
        if label not in self._vecs:
            self._vecs[label] = embed_texts([label])[0]
        return self._vecs[label]

    def prime(self, labels: list[str]) -> None:
        missing = [l for l in dict.fromkeys(labels) if l not in self._vecs]
        if missing:
            for l, v in zip(missing, embed_texts(missing)):
                self._vecs[l] = v

    def sim(self, a: str, b: str) -> float:
        return float(self._vec(a) @ self._vec(b))


def shared_labels(
    labels_a: list[dict], labels_b: list[dict], label_sim: LabelSimilarity
) -> list[str]:
    """labels_*: [{label, strength, level}]. Exact label match, or same-domain
    pair whose label embeddings agree above label_cosine_min."""
    s = get_settings()
    la = [x["label"] for x in labels_a]
    lb = [x["label"] for x in labels_b]
    exact = [l for l in la if l in set(lb)]
    if exact:
        return exact
    out = []
    for a in la:
        dom_a = a.split(":", 1)[0]
        for b in lb:
            if b.split(":", 1)[0] != dom_a:
                continue
            if label_sim.sim(a, b) >= s.label_cosine_min:
                out.append(a)
                break
    return out


def level_compat(labels_a: list[dict], labels_b: list[dict], shared: list[str]) -> float:
    la = {x["label"]: _LEVELS.get(x.get("level", "intro"), 0) for x in labels_a}
    lb = {x["label"]: _LEVELS.get(x.get("level", "intro"), 0) for x in labels_b}
    diffs = [abs(la[l] - lb[l]) for l in shared if l in la and l in lb]
    if not diffs:
        return 0.7
    return float(np.mean([_LEVEL_COMPAT[d] for d in diffs]))


def score_pair(
    cosine: float,
    labels_a: list[dict],
    labels_b: list[dict],
    recency_boost: float,
    label_sim: LabelSimilarity,
) -> tuple[float, list[str], dict]:
    shared = shared_labels(labels_a, labels_b, label_sim)
    denom = max(1, min(len(labels_a), len(labels_b)))
    overlap_ratio = min(1.0, len(shared) / denom)
    lc = level_compat(labels_a, labels_b, shared)
    score = 0.6 * cosine + 0.2 * overlap_ratio + 0.1 * lc + 0.1 * recency_boost
    return score, shared, {
        "cosine": round(cosine, 4),
        "overlap_ratio": round(overlap_ratio, 3),
        "level_compat": round(lc, 3),
        "recency": round(recency_boost, 3),
    }


def profile_labels(topic_labels_json: str) -> list[dict]:
    try:
        out = json.loads(topic_labels_json)
        return out if isinstance(out, list) else []
    except json.JSONDecodeError:
        return []
