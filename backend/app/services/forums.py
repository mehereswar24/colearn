"""Community formation (F1) + AI seeding (F3).

Clustering: k-NN graph (cosine >= threshold) over profile vectors, connected
components via union-find. Deliberately simple — swaps for Leiden/HDBSCAN when
the user count justifies it; the worker contract stays the same.
"""
import json
from collections import Counter

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from app.models import Forum, Post, Thread, UserProfile
from app.services.embeddings import from_blob, normalize, to_blob
from app.services.llm import complete_json

CLUSTER_EDGE_COSINE = 0.75
CLUSTER_MIN_MEMBERS = 3          # plan says 5; 3 while the user base is tiny
FORUM_MATCH_CENTROID_COSINE = 0.90
SEEDING_STOPS_AT_WEEKLY_HUMAN_POSTS = 5

NAMER_SYSTEM = """You name a learning community from its members' topic labels.
Return ONLY JSON:
{"name": "...", "description": "...", "welcome": "...",
 "threads": [{"title": "...", "body": "..."}]}
Rules: name is 2-4 words, title-case, no emoji. description is one sentence.
welcome is a short pinned post (max 80 words) saying what this community covers
and inviting intros. threads is EXACTLY 3 starter threads: one open discussion
question, one resource-roundup ask, one "share your project/goal" prompt.
Bodies max 60 words each."""


def cluster_profiles(
    items: list[tuple[str, np.ndarray]],
    edge_cosine: float = CLUSTER_EDGE_COSINE,
    min_members: int = CLUSTER_MIN_MEMBERS,
) -> list[list[str]]:
    """Connected components of the cosine>=threshold graph. Pure, testable."""
    n = len(items)
    if n < min_members:
        return []
    ids = [i for i, _ in items]
    mat = np.stack([v for _, v in items])
    sims = mat @ mat.T
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i in range(n):
        for j in range(i + 1, n):
            if sims[i, j] >= edge_cosine:
                parent[find(i)] = find(j)

    groups: dict[int, list[str]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(ids[i])
    return [sorted(g) for g in groups.values() if len(g) >= min_members]


def cluster_top_labels(db: DbSession, user_ids: list[str], k: int = 5) -> list[str]:
    counts: Counter = Counter()
    for uid_ in user_ids:
        profile = db.get(UserProfile, uid_)
        if profile:
            for x in json.loads(profile.topic_labels)[:8]:
                counts[x["label"]] += x.get("strength", 0.5)
    return [label for label, _ in counts.most_common(k)]


def centroid_of(db: DbSession, user_ids: list[str]) -> np.ndarray | None:
    vecs = []
    for uid_ in user_ids:
        profile = db.get(UserProfile, uid_)
        if profile and profile.interest_vector:
            vecs.append(from_blob(profile.interest_vector))
    if not vecs:
        return None
    return normalize(np.mean(np.stack(vecs), axis=0))


def find_matching_forum(db: DbSession, centroid: np.ndarray) -> Forum | None:
    best, best_cos = None, FORUM_MATCH_CENTROID_COSINE
    for forum in db.scalars(select(Forum)):
        if forum.centroid is None:
            continue
        cos = float(from_blob(forum.centroid) @ centroid)
        if cos >= best_cos:
            best, best_cos = forum, cos
    return best


def create_forum_with_seeding(db: DbSession, labels: list[str],
                              centroid: np.ndarray) -> Forum:
    """F3: a brand-new forum is never empty — AI welcome + 3 starter threads,
    all visibly AI-authored (author_id=None)."""
    out = complete_json(
        "facilitator", NAMER_SYSTEM,
        [{"role": "user", "content": "Member topic labels: " + ", ".join(labels)}],
        max_tokens=800,
    ) or {}
    name = str(out.get("name") or (labels[0].split(":")[-1].title() if labels
                                   else "New Community"))[:60]
    forum = Forum(name=name, description=str(out.get("description", ""))[:300],
                  topic_labels=json.dumps(labels), centroid=to_blob(centroid))
    db.add(forum)
    db.flush()
    welcome = Thread(forum_id=forum.id, author_id=None,
                     title=f"Welcome to {name}", pinned=True)
    db.add(welcome)
    db.flush()
    db.add(Post(thread_id=welcome.id, author_id=None,
                content=str(out.get("welcome",
                                    f"A community for {', '.join(labels[:3])}. "
                                    "Introduce yourself!"))[:1000]))
    threads = out.get("threads") or []
    for t in threads[:3]:
        if not isinstance(t, dict) or not t.get("title"):
            continue
        th = Thread(forum_id=forum.id, author_id=None,
                    title=str(t["title"])[:120])
        db.add(th)
        db.flush()
        db.add(Post(thread_id=th.id, author_id=None,
                    content=str(t.get("body", ""))[:1000]))
    db.commit()
    return forum


def suggested_forums(db: DbSession, user_id: str,
                     min_cosine: float = 0.75) -> list[tuple[Forum, float]]:
    """Forums the user isn't in whose centroid matches their profile. Never
    auto-joined (F1) — these are suggestion cards only."""
    from app.models import ForumMember
    profile = db.get(UserProfile, user_id)
    if profile is None or not profile.interest_vector:
        return []
    vec = from_blob(profile.interest_vector)
    joined = {m.forum_id for m in db.scalars(
        select(ForumMember).where(ForumMember.user_id == user_id))}
    out = []
    for forum in db.scalars(select(Forum)):
        if forum.id in joined or forum.centroid is None:
            continue
        cos = float(from_blob(forum.centroid) @ vec)
        if cos >= min_cosine:
            out.append((forum, cos))
    return sorted(out, key=lambda x: -x[1])
