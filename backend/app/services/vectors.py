"""Session/profile vector computation (C1, C2) and brute-force k-NN.

VectorIndex is deliberately tiny: Phase 0-2 use in-memory numpy over blobs from
SQLite; the same interface later fronts sqlite-vec / pgvector.
"""
from datetime import datetime, timezone

import numpy as np

from app.core.config import get_settings
from app.services.embeddings import from_blob, normalize


def _parse(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def session_vector(snapshots: list[tuple[str, bytes]]) -> np.ndarray | None:
    """EW mean over (created_at_iso, embedding_blob); recent snapshots dominate."""
    if not snapshots:
        return None
    tau = get_settings().session_vector_tau_minutes
    latest = max(_parse(ts) for ts, _ in snapshots)
    acc, wsum = None, 0.0
    for ts, blob in snapshots:
        age_min = (latest - _parse(ts)).total_seconds() / 60.0
        w = float(np.exp(-age_min / tau))
        v = from_blob(blob) * w
        acc = v if acc is None else acc + v
        wsum += w
    return normalize(acc / wsum)


def profile_vector(
    sessions: list[tuple[str, bytes, int]], now: datetime | None = None
) -> np.ndarray | None:
    """Decayed mean over (last_activity_iso, session_vector_blob, snapshot_count)."""
    if not sessions:
        return None
    half_life = get_settings().profile_half_life_days
    now = now or datetime.now(timezone.utc)
    acc, wsum = None, 0.0
    for ts, blob, n_snaps in sessions:
        age_days = max(0.0, (now - _parse(ts)).total_seconds() / 86400.0)
        w = float(np.exp(-age_days * np.log(2) / half_life) * np.log1p(n_snaps))
        v = from_blob(blob) * w
        acc = v if acc is None else acc + v
        wsum += w
    if acc is None or wsum == 0:
        return None
    return normalize(acc / wsum)


class VectorIndex:
    """In-memory cosine k-NN over normalized vectors keyed by id."""

    def __init__(self) -> None:
        self._ids: list[str] = []
        self._mat: np.ndarray | None = None

    def load(self, items: list[tuple[str, np.ndarray]]) -> None:
        self._ids = [i for i, _ in items]
        self._mat = np.stack([v for _, v in items]) if items else None

    def search(self, query: np.ndarray, k: int = 20,
               exclude_ids: set[str] | None = None) -> list[tuple[str, float]]:
        if self._mat is None:
            return []
        sims = self._mat @ query
        order = np.argsort(-sims)
        out = []
        for idx in order:
            id_ = self._ids[idx]
            if exclude_ids and id_ in exclude_ids:
                continue
            out.append((id_, float(sims[idx])))
            if len(out) >= k:
                break
        return out
