"""Phase 2/3 logic + API tests. LLM calls stubbed in conftest/client fixture."""
import json

import numpy as np
import pytest
from sqlalchemy import select

from app.services.embeddings import normalize
from tests.conftest import make_user


def _vec(axis: int, noise: float = 0.0) -> np.ndarray:
    v = np.zeros(768, dtype=np.float32)
    v[axis] = 1.0
    if noise:
        v[axis + 1] = noise
    return normalize(v)


# --- clustering (F1) ---------------------------------------------------------

def test_cluster_profiles_components():
    from app.services.forums import cluster_profiles
    items = [("a", _vec(0)), ("b", _vec(0, 0.2)), ("c", _vec(0, 0.3)),
             ("d", _vec(400)), ("e", _vec(400, 0.1)), ("f", _vec(700))]
    groups = cluster_profiles(items, edge_cosine=0.75, min_members=3)
    assert ["a", "b", "c"] in groups
    assert all("f" not in g for g in groups)  # singleton never becomes a forum
    assert all("d" not in g for g in groups)  # pair below min_members


def test_cluster_too_few_users():
    from app.services.forums import cluster_profiles
    assert cluster_profiles([("a", _vec(0)), ("b", _vec(0))]) == []


# --- graduation (E4) ---------------------------------------------------------

class FakeMsg:
    def __init__(self, author, day):
        self.author_id = author
        self.created_at = f"2026-08-{day:02d}T10:00:00+00:00"


def test_graduation_criteria():
    from app.api.rooms import graduation_eligible
    two_users_two_days = ([FakeMsg("a", 1)] * 15 + [FakeMsg("b", 2)] * 15)
    assert graduation_eligible(two_users_two_days)
    assert not graduation_eligible([FakeMsg("a", 1)] * 30)          # one user
    assert not graduation_eligible(
        [FakeMsg("a", 1)] * 15 + [FakeMsg("b", 1)] * 15)            # one day
    assert not graduation_eligible(
        [FakeMsg("a", 1)] * 10 + [FakeMsg("b", 2)] * 10)            # too few
    ai_padding = [FakeMsg(None, 1)] * 20
    assert not graduation_eligible(
        ai_padding + [FakeMsg("a", 1)] * 10 + [FakeMsg("b", 2)] * 10)  # AI doesn't count


# --- group cliques (D5) ------------------------------------------------------

def test_find_group_cliques():
    from app.workers.matcher import find_group_cliques
    users = ["a", "b", "c", "d"]
    sims = {frozenset(p): 0.9 for p in
            [("a", "b"), ("a", "c"), ("b", "c")]}
    sims[frozenset(("a", "d"))] = 0.5
    sims[frozenset(("b", "d"))] = 0.5
    sims[frozenset(("c", "d"))] = 0.5
    cliques = find_group_cliques(sims, users)
    assert cliques == [["a", "b", "c"]]


# --- quizzes (G2) ------------------------------------------------------------

QUIZ = {"questions": [
    {"q": "Q1", "options": ["a", "b", "c", "d"], "answer_idx": 1,
     "explanation": "because"},
    {"q": "Q2", "options": ["a", "b", "c", "d"], "answer_idx": 2,
     "explanation": "since"},
]}


def _room_with_quiz(client, db):
    from app.models import Artifact, MatchEvent

    a = make_user(client, "qa@example.com")["me"]
    ca = dict(client.cookies)
    client.cookies.clear()
    b = make_user(client, "qb@example.com")["me"]
    cb = dict(client.cookies)

    ev = MatchEvent(user_ids=json.dumps(sorted([a["id"], b["id"]])),
                    topic_overlap=json.dumps(["ml: rag"]),
                    expires_at="2099-01-01T00:00:00+00:00")
    db.add(ev)
    db.commit()
    for cookies in (ca, cb):
        client.cookies.clear()
        client.cookies.update(cookies)
        room_id = client.post(f"/api/v1/matches/{ev.id}/respond",
                              json={"action": "accept"}).json().get("room_id")
    quiz = Artifact(room_id=room_id, kind="quiz", title="Quiz",
                    content=json.dumps(QUIZ))
    db.add(quiz)
    db.commit()
    return room_id, quiz.id, ca, cb


def test_quiz_attempt_aggregate_and_reviews(client, db):
    from app.models import ReviewItem

    room_id, quiz_id, ca, cb = _room_with_quiz(client, db)

    client.cookies.clear()
    client.cookies.update(ca)
    # answers hidden before attempting
    got = client.get(f"/api/v1/artifacts/{quiz_id}").json()
    assert "answer_idx" not in json.dumps(got["content"])
    # aggregate blocked before attempting
    assert client.get(f"/api/v1/artifacts/{quiz_id}/aggregate").status_code == 403

    r = client.post(f"/api/v1/artifacts/{quiz_id}/attempt",
                    json={"answers": [1, 0]})  # one right, one wrong
    assert r.json()["score"] == 0.5
    # second attempt rejected
    assert client.post(f"/api/v1/artifacts/{quiz_id}/attempt",
                       json={"answers": [1, 2]}).status_code == 409
    # wrong answer fed the review queue
    items = db.scalars(select(ReviewItem)).all()
    assert len(items) == 1 and json.loads(items[0].question)["q"] == "Q2"
    # aggregate now visible
    agg = client.get(f"/api/v1/artifacts/{quiz_id}/aggregate").json()
    assert agg["attempts"] == 1
    assert agg["per_question"][1]["wrong"] == 1


def test_review_sm2_progression(client, db):
    from datetime import datetime, timezone

    from app.models import ReviewItem

    me = make_user(client, "rev@example.com")["me"]
    now = datetime.now(timezone.utc).isoformat()
    item = ReviewItem(user_id=me["id"], question=json.dumps(QUIZ["questions"][0]),
                      due_at=now)
    db.add(item)
    db.commit()

    due = client.get("/api/v1/me/reviews").json()
    assert len(due) == 1 and "answer_idx" not in json.dumps(due)

    # correct -> interval 1 (3 days), not due anymore
    r = client.post(f"/api/v1/me/reviews/{item.id}/answer?answer_idx=1").json()
    assert r["correct"] is True and r["graduated"] is False
    assert client.get("/api/v1/me/reviews").json() == []
    db.refresh(item)
    assert item.interval_idx == 1

    # wrong resets to interval 0
    item.due_at = now
    db.commit()
    r = client.post(f"/api/v1/me/reviews/{item.id}/answer?answer_idx=0").json()
    assert r["correct"] is False
    db.refresh(item)
    assert item.interval_idx == 0


# --- notes (G1) --------------------------------------------------------------

def test_note_blocks_lww_and_lock(client, db):
    from app.api.artifacts import _note_locks, note_lock
    room_id, _, ca, cb = _room_with_quiz(client, db)
    _note_locks.clear()

    client.cookies.clear()
    client.cookies.update(ca)
    note = client.get(f"/api/v1/rooms/{room_id}/note").json()
    r = client.patch(f"/api/v1/artifacts/{note['id']}",
                     json={"add_block": "hello"})
    assert r.status_code == 200
    block_id = r.json()["content"]["blocks"][-1]["id"]

    # user B holds the lock -> A's edit 409s
    b_id = "someone-else"
    assert note_lock(note["id"], block_id, b_id)
    r = client.patch(f"/api/v1/artifacts/{note['id']}",
                     json={"block_id": block_id, "md": "stomp"})
    assert r.status_code == 409


# --- DM policy (E5) ----------------------------------------------------------

def test_dm_policy(client, db):
    room_id, _, ca, cb = _room_with_quiz(client, db)  # a and b share a room+match
    from app.models import User
    b_user = db.scalar(select(User).where(User.email == "qb@example.com"))

    client.cookies.clear()
    client.cookies.update(ca)
    r = client.post(f"/api/v1/users/{b_user.id}/dm")
    assert r.status_code == 201
    dm_room = r.json()["room_id"]
    # idempotent: same DM room reused
    assert client.post(f"/api/v1/users/{b_user.id}/dm").json()["room_id"] == dm_room

    # target sets dm_policy=nobody -> denied
    settings = json.loads(b_user.settings or "{}")
    settings["dm_policy"] = "nobody"
    b_user.settings = json.dumps(settings)
    db.commit()
    # existing room still reused is fine; but policy denies is checked first
    r = client.post(f"/api/v1/users/{b_user.id}/dm")
    assert r.status_code == 403


# --- moderation (H2) ---------------------------------------------------------

def test_mod_actions_mute_and_ban(client, db):
    from app.models import Report, RoomMessage, User

    target = make_user(client, "target@example.com")["me"]
    client.cookies.clear()
    mod = make_user(client, "mod@example.com")["me"]
    mod_user = db.get(User, mod["id"])
    mod_user.role = "mod"
    db.commit()

    report = Report(reporter_id=None, subject_type="user",
                    subject_id=target["id"], reason="toxicity_auto",
                    note="score=0.91")
    db.add(report)
    db.commit()

    r = client.post(f"/api/v1/admin/reports/{report.id}/action",
                    json={"action": "mute_24h"})
    assert r.status_code == 200
    target_user = db.get(User, target["id"])
    db.refresh(target_user)
    assert target_user.muted_until is not None

    r = client.post(f"/api/v1/admin/reports/{report.id}/action",
                    json={"action": "ban"})
    db.refresh(target_user)
    assert target_user.banned is True

    # banned user is locked out
    client.cookies.clear()
    r = client.post("/api/v1/auth/login",
                    json={"email": "target@example.com",
                          "password": "hunter2secret"})
    assert r.status_code == 200  # login ok, but…
    assert client.get("/api/v1/auth/me").status_code == 403


def test_admin_stats_requires_role(client):
    make_user(client, "pleb@example.com")
    assert client.get("/api/v1/admin/stats").status_code == 403


# --- housekeeping ------------------------------------------------------------

def test_archive_stale_rooms(db):
    from datetime import datetime, timedelta, timezone

    from app.models import Artifact, Room
    from app.workers.housekeeping import archive_stale_rooms

    old = (datetime.now(timezone.utc) - timedelta(days=20)).isoformat()
    fresh = datetime.now(timezone.utc).isoformat()
    db.add(Room(id="stale", kind="ephemeral", last_activity_at=old))
    db.add(Room(id="active", kind="ephemeral", last_activity_at=fresh))
    db.add(Room(id="persist", kind="persistent", last_activity_at=old))
    db.commit()

    assert archive_stale_rooms(db) == 1
    assert db.get(Room, "stale").archived_at is not None
    assert db.get(Room, "active").archived_at is None
    assert db.get(Room, "persist").archived_at is None
    farewell = db.scalar(select(Artifact).where(Artifact.room_id == "stale"))
    assert farewell is not None and "archived" in farewell.content
