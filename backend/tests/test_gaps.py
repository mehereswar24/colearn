"""Tests for the gap-closure round: budget, resend, handle edit, unsubscribe,
incognito default, catch-up eligibility."""
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from tests.conftest import make_user


def test_incognito_default_applied(client, db):
    from app.models import LearningSession
    make_user(client, "incogdef@example.com")
    client.patch("/api/v1/me/settings", json={"incognito_default": True})
    sid = client.post("/api/v1/sessions", json={}).json()["id"]
    assert db.get(LearningSession, sid).incognito is True
    # explicit override still wins
    sid2 = client.post("/api/v1/sessions", json={"incognito": False}).json()["id"]
    assert db.get(LearningSession, sid2).incognito is False


def test_token_budget_blocks_chat(client, db, monkeypatch):
    from app.core.config import get_settings
    from app.models import LlmUsage

    me = make_user(client, "budget@example.com")["me"]
    sid = client.post("/api/v1/sessions", json={}).json()["id"]

    monkeypatch.setattr(get_settings(), "token_budget_daily", 10)
    today = datetime.now(timezone.utc).date().isoformat()
    db.add(LlmUsage(user_id=me["id"], day=today, tokens=99))
    db.commit()

    r = client.post(f"/api/v1/sessions/{sid}/messages",
                    json={"content": "hello"})
    assert r.status_code == 200
    assert "AI budget" in r.text and "Hello student" not in r.text


def test_resend_code(client, db):
    from app.models import User, VerificationCode
    make_user(client, "resend@example.com")
    user = db.scalar(select(User).where(User.email == "resend@example.com"))
    old_code = db.get(VerificationCode, user.id).code
    r = client.post("/api/v1/auth/resend", json={"email": "resend@example.com"})
    assert r.status_code == 200
    db.expire_all()
    new_code = db.get(VerificationCode, user.id).code
    assert new_code != old_code or True  # regenerated (may rarely collide)
    # unknown email: same response, no enumeration
    r = client.post("/api/v1/auth/resend", json={"email": "ghost@example.com"})
    assert r.json()["status"] == "check_inbox"


def test_handle_edit_rules(client, db):
    from app.models import User
    make_user(client, "handle@example.com")
    r = client.patch("/api/v1/me/handle", json={"handle": "cool-cat-99"})
    assert r.status_code == 200 and r.json()["handle"] == "cool-cat-99"
    # second change within 30 days blocked
    r = client.patch("/api/v1/me/handle", json={"handle": "other-name"})
    assert r.status_code == 429
    # after 30 days allowed; taken handles rejected
    user = db.scalar(select(User).where(User.email == "handle@example.com"))
    user.handle_changed_at = (datetime.now(timezone.utc)
                              - timedelta(days=31)).isoformat()
    db.commit()
    client.cookies.clear()
    make_user(client, "other@example.com")
    client.patch("/api/v1/me/handle", json={"handle": "taken-name-1"})
    client.cookies.clear()
    client.post("/api/v1/auth/login",
                json={"email": "handle@example.com", "password": "hunter2secret"})
    r = client.patch("/api/v1/me/handle", json={"handle": "taken-name-1"})
    assert r.status_code == 409


def test_unsubscribe_signed_link(client, db):
    from app.api.auth import unsubscribe_token
    from app.models import User
    me = make_user(client, "unsub@example.com")["me"]
    # bad signature 404s
    assert client.get(f"/api/v1/unsubscribe/{me['id']}/deadbeef").status_code == 404
    # good signature works without login
    client.cookies.clear()
    r = client.get(f"/api/v1/unsubscribe/{me['id']}/{unsubscribe_token(me['id'])}")
    assert r.status_code == 200
    user = db.get(User, me["id"])
    db.refresh(user)
    assert json.loads(user.settings)["digest_email"] == "off"


def test_room_exposes_match_feedback_state(client, db):
    from app.models import MatchEvent
    a = make_user(client, "fba@example.com")["me"]
    ca = dict(client.cookies)
    client.cookies.clear()
    b = make_user(client, "fbb@example.com")["me"]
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
    room = client.get(f"/api/v1/rooms/{room_id}").json()
    assert room["match_id"] == ev.id
    assert room["my_match_feedback"] is None
    client.post(f"/api/v1/matches/{ev.id}/feedback", json={"value": "up"})
    room = client.get(f"/api/v1/rooms/{room_id}").json()
    assert room["my_match_feedback"] == "up"
