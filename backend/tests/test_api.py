"""API integration tests: auth flow, sessions, incognito, matches, identity rules."""
import json

from sqlalchemy import select

from tests.conftest import make_user


def _cookies(client):
    return dict(client.cookies)


def test_signup_login_me_flow(client, db):
    from app.models import User, VerificationCode

    out = make_user(client, "flow@example.com")
    assert out["me"]["handle"]
    me = client.get("/api/v1/auth/me").json()
    assert me["email"] == "flow@example.com"
    assert me["email_verified"] is False

    user = db.scalar(select(User).where(User.email == "flow@example.com"))
    code = db.get(VerificationCode, user.id).code
    r = client.post("/api/v1/auth/verify",
                    json={"email": "flow@example.com", "code": code})
    assert r.status_code == 200
    assert client.get("/api/v1/auth/me").json()["email_verified"] is True

    # wrong password rejected
    client.cookies.clear()
    r = client.post("/api/v1/auth/login",
                    json={"email": "flow@example.com", "password": "wrongwrong1"})
    assert r.status_code == 401
    r = client.post("/api/v1/auth/login",
                    json={"email": "flow@example.com", "password": "hunter2secret"})
    assert r.status_code == 200


def test_signup_no_enumeration(client):
    make_user(client, "dup@example.com")
    client.cookies.clear()
    r = client.post("/api/v1/auth/signup",
                    json={"email": "dup@example.com", "password": "hunter2secret"})
    assert r.status_code == 201
    assert "me" not in r.json()  # silent no-op, no enumeration


def test_session_crud_and_chat(client):
    make_user(client, "chat@example.com")
    sid = client.post("/api/v1/sessions", json={}).json()["id"]
    assert client.get("/api/v1/sessions").json()[0]["id"] == sid

    r = client.post(f"/api/v1/sessions/{sid}/messages",
                    json={"content": "What is attention?"})
    assert r.status_code == 200
    body = r.text
    assert "Hello" in body and "event: done" in body

    msgs = client.get(f"/api/v1/sessions/{sid}/messages").json()
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[1]["content"] == "Hello student!"


def test_incognito_toggle_deletes_snapshots(client, db):
    import numpy as np

    from app.models import LearningSession, TopicSnapshot
    from app.services.embeddings import to_blob

    make_user(client, "incog@example.com")
    sid = client.post("/api/v1/sessions", json={}).json()["id"]
    vec = np.ones(768, dtype=np.float32) / np.sqrt(768)
    sess = db.get(LearningSession, sid)
    db.add(TopicSnapshot(session_id=sid, user_id=sess.user_id,
                         topics=json.dumps([{"label": "ml: rag", "confidence": 0.9}]),
                         embedding=to_blob(vec)))
    db.commit()

    client.patch(f"/api/v1/sessions/{sid}", json={"incognito": True})
    remaining = db.scalars(
        select(TopicSnapshot).where(TopicSnapshot.session_id == sid)).all()
    assert remaining == []


def test_match_flow_identity_hidden_until_double_accept(client, db):
    """The D2 acceptance criterion: no handle in proposal payload."""
    from app.models import MatchEvent, User

    a = make_user(client, "alice@example.com")["me"]
    cookies_a = _cookies(client)
    client.cookies.clear()
    b = make_user(client, "bob@example.com")["me"]
    cookies_b = _cookies(client)

    ev = MatchEvent(user_ids=json.dumps(sorted([a["id"], b["id"]])),
                    score=0.9, topic_overlap=json.dumps(["ml: rag"]),
                    expires_at="2099-01-01T00:00:00+00:00")
    db.add(ev)
    db.commit()

    client.cookies.clear()
    client.cookies.update(cookies_a)
    proposals = client.get("/api/v1/matches").json()
    assert len(proposals) == 1
    payload = json.dumps(proposals[0])
    assert b["handle"] not in payload and b["id"] not in payload  # identity hidden
    assert proposals[0]["shared_topics"] == ["ml: rag"]

    r = client.post(f"/api/v1/matches/{ev.id}/respond", json={"action": "accept"})
    assert r.status_code == 200
    assert r.json()["status"] == "proposed"  # still waiting on the other side

    client.cookies.clear()
    client.cookies.update(cookies_b)
    r = client.post(f"/api/v1/matches/{ev.id}/respond", json={"action": "accept"})
    assert r.status_code == 200
    out = r.json()
    assert out["status"] == "accepted"
    assert out["room_id"]
    assert out["their_handle"] == a["handle"]  # revealed only now

    # room exists with facilitator intro and both members
    room = client.get(f"/api/v1/rooms/{out['room_id']}").json()
    assert len(room["members"]) == 2
    msgs = client.get(f"/api/v1/rooms/{out['room_id']}/messages").json()
    assert msgs[0]["is_ai"] and "Welcome" in msgs[0]["content"]


def test_decline_reads_as_expired_to_other_user(client, db):
    from app.models import MatchEvent

    a = make_user(client, "carol@example.com")["me"]
    cookies_a = _cookies(client)
    client.cookies.clear()
    b = make_user(client, "dave@example.com")["me"]
    cookies_b = _cookies(client)

    ev = MatchEvent(user_ids=json.dumps(sorted([a["id"], b["id"]])),
                    topic_overlap=json.dumps(["math: eigenvalues"]),
                    expires_at="2099-01-01T00:00:00+00:00")
    db.add(ev)
    db.commit()

    client.cookies.clear()
    client.cookies.update(cookies_a)
    client.post(f"/api/v1/matches/{ev.id}/respond", json={"action": "decline"})

    client.cookies.clear()
    client.cookies.update(cookies_b)
    listed = client.get("/api/v1/matches").json()
    assert listed[0]["status"] == "expired"  # never "declined" (D2)


def test_email_never_leaks_outside_me(client, db):
    """A2 acceptance criterion, enforced against real payloads."""
    import json as _json

    from app.models import MatchEvent

    a = make_user(client, "leak-a@example.com")["me"]
    cookies_a = _cookies(client)
    client.cookies.clear()
    b = make_user(client, "leak-b@example.com")["me"]

    ev = MatchEvent(user_ids=_json.dumps(sorted([a["id"], b["id"]])),
                    topic_overlap=_json.dumps(["ml: rag"]),
                    expires_at="2099-01-01T00:00:00+00:00")
    db.add(ev)
    db.commit()
    for u_cookies in (cookies_a,):
        client.cookies.clear()
        client.cookies.update(u_cookies)
        client.post(f"/api/v1/matches/{ev.id}/respond", json={"action": "accept"})

    client.cookies.clear()
    client.cookies.update(cookies_a)
    for path in ("/api/v1/matches", "/api/v1/rooms", "/api/v1/sessions",
                 "/api/v1/notifications"):
        body = client.get(path).text
        assert "leak-b@example.com" not in body, path
