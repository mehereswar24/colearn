"""Full end-to-end smoke: every feature, real server, real local LLM.

Self-contained: launches its own API on :8022 with a scratch DB. Runtime is
~10 minutes (real qwen + nomic calls throughout). Prints one line per step;
exits non-zero on the first failure.

Usage: python scripts/smoke_full.py
"""
import atexit
import json
import os
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))

def _free_port() -> int:
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


PORT = _free_port()
BASE = f"http://localhost:{PORT}/api/v1"
WS_BASE = f"ws://localhost:{PORT}/api/v1/ws"
SCRATCH = Path(tempfile.mkdtemp(prefix="colearn-smokefull-"))
os.environ["DATABASE_URL"] = f"sqlite:///{SCRATCH / 'smoke.db'}"

PASSED = 0


def step(name: str) -> None:
    global PASSED
    PASSED += 1
    print(f"  [{PASSED:02d}] PASS  {name}", flush=True)


def fail(name: str, detail: str = "") -> None:
    print(f"  FAIL  {name}  {detail}", flush=True)
    raise SystemExit(1)


def start_server() -> None:
    proc = subprocess.Popen(
        [str(REPO / ".venv" / "Scripts" / "python.exe"), "-m", "uvicorn",
         "app.main:app", "--port", str(PORT), "--log-level", "warning"],
        cwd=str(REPO / "backend"), env={**os.environ},
    )
    atexit.register(proc.terminate)
    for _ in range(60):
        try:
            r = httpx.get(f"http://localhost:{PORT}/healthz", timeout=2)
            if r.json().get("ok"):
                return
        except httpx.TransportError:
            pass
        time.sleep(0.5)
    fail("server start")


def client() -> httpx.Client:
    return httpx.Client(base_url=BASE, timeout=420)


def db_session():
    from app.core.db import db_session as _s
    return _s()


def make_user(c: httpx.Client, email: str) -> dict:
    """Real signup flow: signup -> verify -> login.

    Signup returns no session and no identity payload on purpose (an existing
    address and a new one must look identical), so the session comes from an
    explicit login — the same path the web client takes.
    """
    r = c.post("/auth/signup", json={"email": email, "password": "smoketest123"})
    assert r.status_code == 201, r.text

    from sqlalchemy import select

    from app.models import User, VerificationCode
    db = db_session()
    user = db.scalar(select(User).where(User.email == email.lower()))
    assert user is not None, f"signup did not create {email}"
    code = db.get(VerificationCode, user.id).code
    db.close()

    c.post("/auth/verify", json={"email": email, "code": code}).raise_for_status()
    r = c.post("/auth/login", json={"email": email, "password": "smoketest123"})
    r.raise_for_status()
    return r.json()["me"]


def chat(c: httpx.Client, msgs: list[str], session_id: str | None = None) -> str:
    sid = session_id or c.post("/sessions", json={}).json()["id"]
    for m in msgs:
        for attempt in range(2):  # retry once: local LLM can queue under load
            try:
                with c.stream("POST", f"/sessions/{sid}/messages",
                              json={"content": m}) as r:
                    r.raise_for_status()
                    body = b"".join(r.iter_bytes())
                    assert b"event: done" in body
                break
            except (httpx.ReadTimeout, httpx.RemoteProtocolError):
                if attempt == 1:
                    raise
                time.sleep(5)
    return sid


def wait_profile(user_id: str, timeout_s: int = 180) -> bool:
    from app.models import UserProfile
    deadline = time.time() + timeout_s
    swept = False
    while time.time() < deadline:
        db = db_session()
        p = db.get(UserProfile, user_id)
        db.close()
        if p is not None and p.interest_vector:
            return True
        if not swept and time.time() > deadline - timeout_s + 45:
            # mirror the hourly sweeper: retry any failed inline snapshot
            from app.workers.snapshot import sweep_pending
            db = db_session()
            sweep_pending(db)
            db.close()
            swept = True
        time.sleep(3)
    return False


class Ws:
    """Minimal sync WS helper with an event buffer."""

    def __init__(self, cookie: str):
        from websockets.sync.client import connect
        self.conn = connect(WS_BASE, additional_headers={
            "Cookie": f"colearn_session={cookie}"})
        self.buf: list[dict] = []

    def send(self, obj: dict) -> None:
        self.conn.send(json.dumps(obj))

    def drain(self, seconds: float = 2.0) -> list[dict]:
        deadline = time.time() + seconds
        while time.time() < deadline:
            try:
                raw = self.conn.recv(timeout=max(0.1, deadline - time.time()))
                self.buf.append(json.loads(raw))
            except Exception:
                break
        return self.buf

    def wait_for(self, pred, seconds: float = 90.0) -> dict | None:
        for e in self.buf:
            if pred(e):
                return e
        deadline = time.time() + seconds
        while time.time() < deadline:
            try:
                raw = self.conn.recv(timeout=max(0.1, deadline - time.time()))
            except Exception:
                return None
            e = json.loads(raw)
            self.buf.append(e)
            if pred(e):
                return e
        return None

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:
            pass


def main() -> int:
    tag = uuid.uuid4().hex[:5]
    print(f"Isolated server :{PORT}  db={SCRATCH}")
    start_server()
    step("server healthy (db + ollama)")

    # ---------- auth ----------
    alice_c, bob_c, carol_c, dave_c = client(), client(), client(), client()
    alice = make_user(alice_c, f"alice-{tag}@example.com")
    bob = make_user(bob_c, f"bob-{tag}@example.com")
    step("signup + verify (code via resend path exists)")

    r = alice_c.post("/auth/resend", json={"email": f"alice-{tag}@example.com"})
    assert r.status_code == 200
    step("resend code endpoint")

    r = alice_c.patch("/me/handle", json={"handle": f"alice-{tag}"})
    assert r.status_code == 200 and r.json()["handle"] == f"alice-{tag}"
    assert alice_c.patch("/me/handle",
                         json={"handle": "second-name"}).status_code == 429
    step("handle edit + 30-day rule")

    r = alice_c.patch("/me/settings", json={"digest_email": "daily"})
    assert r.json()["settings"]["digest_email"] == "daily"
    step("settings patch")

    meta = alice_c.get("/meta").json()
    assert meta["llm_provider"] == "ollama" and meta["local"] is True
    step(f"meta endpoint (model={meta['chat_model']}, local)")

    # ---------- chat (general assistant) ----------
    alice_sid = chat(alice_c, [
        "I'm learning transformer attention. What are queries, keys and values?",
        "Why is the dot product scaled by sqrt of the key dimension?",
        "What does multi-head attention add over a single head?",
    ])
    step("alice: 3 streamed chat exchanges")

    r = alice_c.patch(f"/sessions/{alice_sid}", json={"title": "attention deep dive"})
    assert r.json()["title"] == "attention deep dive"
    step("session rename")

    with alice_c.stream("POST", f"/sessions/{alice_sid}/regenerate") as r:
        assert r.status_code == 200
        body = b"".join(r.iter_bytes())
        assert b"event: done" in body
    msgs = alice_c.get(f"/sessions/{alice_sid}/messages").json()
    assert msgs[-1]["role"] == "assistant"
    step("regenerate replaces last reply")

    priv = alice_c.post("/sessions", json={"incognito": True}).json()
    chat(alice_c, ["Just between us: what's a good gift for a plant lover?"],
         session_id=priv["id"])
    from app.models import TopicSnapshot
    from sqlalchemy import select
    db = db_session()
    n_priv = len(db.scalars(select(TopicSnapshot).where(
        TopicSnapshot.session_id == priv["id"])).all())
    db.close()
    assert n_priv == 0
    step("private session produced zero snapshots")

    bob_sid = chat(bob_c, [
        "Help me understand transformer attention, starting from the QKV matrices.",
        "In transformer attention, what does the softmax over scores do?",
        "Why separate projections per head in multi-head attention?",
    ])
    step("bob: 3 streamed chat exchanges")

    # ---------- profiles + transparency ----------
    assert wait_profile(alice["id"]) and wait_profile(bob["id"])
    learning = alice_c.get("/me/learning").json()
    assert learning["topics"], "no topics derived"
    step(f"profiles built; transparency shows {len(learning['topics'])} topics")

    # ---------- matching ----------
    from app.workers.matcher import run_matcher
    db = db_session()
    created = run_matcher(db)
    db.close()
    pair = {alice["id"], bob["id"]}
    ev = next((e for e in created if set(json.loads(e.user_ids)) == pair), None)
    assert ev is not None, "alice-bob not proposed"
    step(f"async matcher proposed alice-bob ({json.loads(ev.topic_overlap)[:2]})")

    proposals = alice_c.get("/matches").json()
    assert bob["handle"] not in json.dumps(proposals)
    step("identity hidden pre-accept")

    alice_c.post(f"/matches/{ev.id}/respond", json={"action": "accept"}).raise_for_status()
    out = bob_c.post(f"/matches/{ev.id}/respond", json={"action": "accept"}).json()
    room_id = out["room_id"]
    assert room_id and out["their_handle"] == f"alice-{tag}"
    step("double accept -> room created, identity revealed")

    room_msgs = bob_c.get(f"/rooms/{room_id}/messages").json()
    assert room_msgs and room_msgs[0]["is_ai"]
    step("facilitator intro posted")

    # ---------- websocket room ----------
    aws = Ws(alice_c.cookies.get("colearn_session"))
    bws = Ws(bob_c.cookies.get("colearn_session"))
    aws.send({"t": "sub", "rooms": [room_id]})
    bws.send({"t": "sub", "rooms": [room_id]})
    time.sleep(1)
    cmid = uuid.uuid4().hex
    aws.send({"t": "msg", "room_id": room_id, "client_msg_id": cmid,
              "content": "hey! I keep mixing up keys and queries."})
    got = bws.wait_for(lambda e: e.get("t") == "msg"
                       and not e.get("message", {}).get("is_ai"), 15)
    assert got, "bob did not receive alice's message"
    step("WS message delivery")

    aws.send({"t": "msg", "room_id": room_id, "client_msg_id": cmid,
              "content": "hey! I keep mixing up keys and queries."})
    time.sleep(2)
    texts = [m["content"] for m in bob_c.get(f"/rooms/{room_id}/messages").json()
             if not m["is_ai"]]
    assert texts.count("hey! I keep mixing up keys and queries.") == 1
    step("duplicate client_msg_id deduplicated")

    aws.send({"t": "typing", "room_id": room_id})
    got = bws.wait_for(lambda e: e.get("t") == "typing", 10)
    assert got
    step("typing indicator")

    bws.send({"t": "msg", "room_id": room_id,
              "client_msg_id": uuid.uuid4().hex,
              "content": "@ai can you give us a one-line mnemonic for Q, K and V?"})
    got = aws.wait_for(lambda e: e.get("t") == "msg"
                       and e.get("message", {}).get("is_ai"), 120)
    assert got, "facilitator did not answer @ai"
    step("@ai mention -> facilitator reply")

    # replay: a fresh connection resumes past events
    aws2 = Ws(alice_c.cookies.get("colearn_session"))
    aws2.send({"t": "sub", "rooms": [room_id]})
    aws2.send({"t": "resume", "rooms": [room_id], "last_event_id": 0})
    got = aws2.wait_for(lambda e: e.get("t") == "msg", 10)
    assert got, "replay produced nothing"
    aws2.close()
    step("reconnect replay from ring buffer")

    # ---------- slash commands + artifacts ----------
    r = alice_c.post(f"/rooms/{room_id}/commands",
                     json={"command": "summarize", "args": ""})
    assert r.status_code == 200
    note = alice_c.get(f"/rooms/{room_id}/note").json()
    assert note["content"]["blocks"], "summary block missing"
    step("/summarize -> note block")

    quiz_id = None
    for _ in range(2):
        r = alice_c.post(f"/rooms/{room_id}/commands",
                         json={"command": "quiz", "args": "3"})
        if r.status_code == 200:
            quiz_id = r.json()["artifact_id"]
            break
    assert quiz_id, "quiz generation failed twice"
    step("/quiz -> quiz artifact")

    got_q = bob_c.get(f"/artifacts/{quiz_id}").json()
    qs = got_q["content"]["questions"]
    assert "answer_idx" not in json.dumps(got_q["content"])
    assert alice_c.get(f"/artifacts/{quiz_id}/aggregate").status_code == 403
    r = bob_c.post(f"/artifacts/{quiz_id}/attempt",
                   json={"answers": [0] * len(qs)})
    assert r.status_code == 200
    assert bob_c.post(f"/artifacts/{quiz_id}/attempt",
                      json={"answers": [0] * len(qs)}).status_code == 409
    step("quiz: answers hidden, gated aggregate, single attempt")

    reviews = bob_c.get("/me/reviews").json()
    if reviews:  # only exists if bob got something wrong
        rr = bob_c.post(f"/me/reviews/{reviews[0]['id']}/answer?answer_idx=0").json()
        assert "correct" in rr
        step("review queue + SM-2 answer")
    else:
        step("review queue (bob aced the quiz - queue empty, endpoint ok)")

    r = alice_c.post(f"/rooms/{room_id}/commands",
                     json={"command": "explain", "args": "softmax intuitively"})
    assert r.status_code == 200
    step("/explain -> facilitator message")

    r = alice_c.post(f"/rooms/{room_id}/commands", json={"command": "path"})
    assert r.status_code == 200, "path generation failed"
    path_art = r.json()["artifact_id"]
    path = alice_c.get(f"/artifacts/{path_art}").json()
    step_id = path["content"]["steps"][0]["id"]
    alice_c.patch(f"/artifacts/{path_art}", json={"toggle_step": step_id}).raise_for_status()
    path = alice_c.get(f"/artifacts/{path_art}").json()
    assert step_id in path["content"]["progress"][alice["id"]]
    step("/path -> learning path + progress toggle")

    r = alice_c.post(f"/rooms/{room_id}/resources",
                     json={"url": "https://example.com/attention-guide"})
    assert r.status_code == 201
    res_id = r.json()["id"]
    alice_c.post(f"/artifacts/{res_id}/vote").raise_for_status()
    res = alice_c.get(f"/artifacts/{res_id}").json()
    assert alice["id"] in res["content"]["votes"]
    step("resource add + vote")

    # note block edit + lock conflict
    r = alice_c.patch(f"/artifacts/{note['id']}", json={"add_block": "shared insight"})
    block_id = r.json()["content"]["blocks"][-1]["id"]
    aws.send({"t": "note_lock", "room_id": room_id,
              "artifact_id": note["id"], "block_id": block_id})
    time.sleep(1)
    r = bob_c.patch(f"/artifacts/{note['id']}",
                    json={"block_id": block_id, "md": "stomp"})
    assert r.status_code == 409, "lock not enforced"
    aws.send({"t": "note_unlock", "room_id": room_id,
              "artifact_id": note["id"], "block_id": block_id})
    step("note block lock enforced over WS")

    r = alice_c.post(f"/rooms/{room_id}/share",
                     json={"content": "Attention(Q,K,V) = softmax(QK^T/sqrt(d))V"})
    assert r.status_code == 201
    step("share-to-room excerpt")

    # ---------- graduation + invites + catch-up ----------
    from app.models import RoomMessage
    db = db_session()
    d1 = (datetime.now(timezone.utc) - timedelta(days=1))
    for i in range(30):
        author = alice["id"] if i % 2 == 0 else bob["id"]
        day = d1 if i < 15 else datetime.now(timezone.utc)
        db.add(RoomMessage(room_id=room_id, author_id=author,
                           content=f"study message {i}",
                           created_at=(day + timedelta(seconds=i)).isoformat()))
    db.commit()
    db.close()
    detail = alice_c.get(f"/rooms/{room_id}").json()
    assert detail["eligible_for_graduation"]
    r = alice_c.post(f"/rooms/{room_id}/graduate",
                     json={"name": "Attention Crew", "description": "qkv forever"})
    assert r.json()["kind"] == "persistent"
    step("graduation criteria + graduate")

    code = alice_c.post(f"/rooms/{room_id}/invite").json()["invite_code"]
    carol = make_user(carol_c, f"carol-{tag}@example.com")
    r = carol_c.post(f"/join/{code}")
    assert r.status_code == 200 and r.json()["room_id"] == room_id
    step("invite link join")

    deadline = time.time() + 120
    catchup = None
    while time.time() < deadline and not catchup:
        notifs = carol_c.get("/notifications").json()
        catchup = next((n for n in notifs if n["type"] == "room_catchup"), None)
        if not catchup:
            time.sleep(4)
    assert catchup, "no catch-up notification for joiner"
    step("joiner catch-up summary notification")

    alice_c.delete(f"/rooms/{room_id}/invite").raise_for_status()
    assert carol_c.post(f"/join/{code}").status_code == 404
    step("invite revocation")

    alice_c.request("DELETE", f"/rooms/{room_id}/members/{carol['id']}").raise_for_status()
    assert carol_c.get(f"/rooms/{room_id}").status_code == 404
    step("founder removes member; access revoked")

    # ---------- DMs ----------
    r = alice_c.post(f"/users/{bob['id']}/dm")
    assert r.status_code == 201
    dm_room = r.json()["room_id"]
    assert alice_c.post(f"/users/{bob['id']}/dm").json()["room_id"] == dm_room
    assert carol_c.post(f"/users/{bob['id']}/dm").status_code == 403
    step("DM open + reuse + policy denies stranger")

    # ---------- moderation ----------
    r = carol_c.post("/reports", json={"subject_type": "user",
                                       "subject_id": bob["id"],
                                       "reason": "test", "note": "smoke"})
    assert r.status_code == 201
    dave = make_user(dave_c, f"dave-{tag}@example.com")
    from app.models import User
    db = db_session()
    db.get(User, dave["id"]).role = "mod"
    db.commit()
    db.close()
    reports = dave_c.get("/admin/reports").json()
    rep = next((x for x in reports if x["subject_id"] == bob["id"]), None)
    assert rep, "report not in queue"
    dave_c.post(f"/admin/reports/{rep['id']}/action",
                json={"action": "mute_24h"}).raise_for_status()
    db = db_session()
    assert db.get(User, bob["id"]).muted_until is not None
    db.close()
    stats = dave_c.get("/admin/stats").json()
    assert "weekly_connected_learners" in stats
    step("report -> mod queue -> mute + admin stats")

    assert alice_c.post(f"/users/{carol['id']}/block").status_code == 201
    alice_c.request("DELETE", f"/users/{carol['id']}/block").raise_for_status()
    step("block + unblock")

    # ---------- forums (clustering) ----------
    chat(carol_c, [
        "Teach me about transformer attention and QKV, please.",
        "How does scaled dot product attention avoid saturation?",
        "What is multi-head attention doing differently per head?",
    ])
    assert wait_profile(carol["id"])
    from app.workers.cluster_worker import run_clustering
    db = db_session()
    results = run_clustering(db)
    db.close()
    assert results, "no forum formed from 3 similar learners"
    step(f"clustering formed forum: {results[0]['forum']}")

    suggested = carol_c.get("/forums?suggested=true").json()
    assert suggested, "no suggestion card"
    forum_id = suggested[0]["id"]
    carol_c.post(f"/forums/{forum_id}/join").raise_for_status()
    threads = carol_c.get(f"/forums/{forum_id}/threads").json()
    assert len(threads) >= 3 and any(t["pinned"] for t in threads)
    step("forum suggested + joined; AI-seeded threads present")

    t = carol_c.post(f"/forums/{forum_id}/threads",
                     json={"title": "My QKV mnemonic",
                           "body": "Queries ask, Keys index, Values answer."}).json()
    alice_c.post(f"/forums/{forum_id}/join").raise_for_status()
    p = alice_c.post(f"/threads/{t['id']}/posts",
                     json={"content": "Love it — stealing this."}).json()
    alice_c.post(f"/posts/{p['id']}/react?emoji=👍").raise_for_status()
    full = carol_c.get(f"/threads/{t['id']}").json()
    assert any(x["reactions"].get("👍") for x in full["posts"])
    notifs = carol_c.get("/notifications").json()
    assert any(n["type"] == "thread_reply" for n in notifs)
    step("thread + reply + reaction + watcher notification")

    # ---------- live matcher ----------
    from app.workers.live_matcher import run_live_matcher
    db = db_session()
    live = run_live_matcher(db)
    db.close()
    step(f"live matcher ran ({len(live)} live proposal(s))")

    # ---------- data controls ----------
    export = alice_c.post("/me/export").json()
    assert export["sessions"] and export["matches"]
    step("data export")

    carol_c.post("/me/delete").raise_for_status()
    from app.models import UserProfile
    db = db_session()
    assert db.get(UserProfile, carol["id"]) is None
    db.close()
    carol_c.post("/me/delete/cancel").raise_for_status()
    step("delete request wipes profile + cancel works")

    # ---------- digests + unsubscribe ----------
    from app.workers.housekeeping import send_digests
    db = db_session()
    sent = send_digests(db, "daily")
    db.close()
    assert sent >= 1
    from app.core.config import REPO_ROOT
    emails = sorted((REPO_ROOT / "var" / "emails").glob("*.eml"),
                    key=lambda p: p.stat().st_mtime)
    body = emails[-1].read_text(encoding="utf-8")
    assert "Unsubscribe" in body
    link = [l for l in body.splitlines() if "unsubscribe" in l.lower()][0]
    path = link.split("/api/v1")[1].strip()
    assert httpx.get(f"{BASE}{path}", timeout=10).status_code == 200
    step("daily digest .eml + signed unsubscribe link")

    # ---------- budget ----------
    from app.core.config import get_settings
    from app.models import LlmUsage
    db = db_session()
    db.merge(LlmUsage(user_id=alice["id"],
                      day=datetime.now(timezone.utc).date().isoformat(),
                      tokens=get_settings().token_budget_daily + 1))
    db.commit()
    db.close()
    with alice_c.stream("POST", f"/sessions/{alice_sid}/messages",
                        json={"content": "one more thing"}) as r:
        body = b"".join(r.iter_bytes()).decode()
    assert "AI budget" in body
    step("daily token budget notice")

    # ---------- archive ----------
    from app.models import Room
    from app.workers.housekeeping import archive_stale_rooms
    db = db_session()
    db.add(Room(id="stale-room", kind="ephemeral",
                last_activity_at=(datetime.now(timezone.utc)
                                  - timedelta(days=20)).isoformat()))
    db.commit()
    n = archive_stale_rooms(db)
    db.close()
    assert n == 1
    step("stale room archived with farewell note")

    aws.close()
    bws.close()
    print(f"\nFULL SMOKE: PASS — {PASSED} steps green")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
