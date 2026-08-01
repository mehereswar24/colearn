"""MVP exit criterion (PLAN.md §9), live against the running API + Ollama:

Two fresh accounts each chat ~3 exchanges on adjacent topics -> snapshots
derive in the background -> matcher proposes -> double-accept -> room opens
with a facilitator intro.

Usage: python scripts/smoke_mvp.py   (API must be running on :8020)
"""
import sys
import time
import uuid
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

BASE = "http://localhost:8020/api/v1"

ALICE_MSGS = [
    "I'm learning about transformer attention. What are queries, keys and values?",
    "Why is the dot product scaled by sqrt of the key dimension?",
    "What does multi-head attention add over a single head?",
]
BOB_MSGS = [
    "Help me understand self-attention in transformers, starting from the QKV matrices.",
    "How do causal masks work in a decoder-only transformer?",
    "What is a KV cache and why does it make generation faster?",
]


def make_client() -> httpx.Client:
    return httpx.Client(base_url=BASE, timeout=300)


def signup_and_verify(client: httpx.Client, email: str) -> dict:
    r = client.post("/auth/signup", json={"email": email, "password": "smoketest123"})
    r.raise_for_status()
    me = r.json()["me"]
    # dev shortcut: read the verification code straight from the DB
    from app.core.db import db_session
    from app.models import VerificationCode
    db = db_session()
    code = db.get(VerificationCode, me["id"]).code
    db.close()
    client.post("/auth/verify", json={"email": email, "code": code}).raise_for_status()
    return me


def chat(client: httpx.Client, messages: list[str]) -> str:
    sid = client.post("/sessions", json={}).json()["id"]
    for msg in messages:
        with client.stream("POST", f"/sessions/{sid}/messages",
                           json={"content": msg}) as r:
            r.raise_for_status()
            for _ in r.iter_bytes():
                pass  # drain the SSE stream
        print(f"    replied: {msg[:48]}...")
    return sid


def wait_for_profile(user_id: str, timeout_s: int = 120) -> bool:
    from app.core.db import db_session
    from app.models import UserProfile
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        db = db_session()
        p = db.get(UserProfile, user_id)
        db.close()
        if p is not None and p.interest_vector:
            return True
        time.sleep(3)
    return False


def main() -> int:
    tag = uuid.uuid4().hex[:6]
    alice_client, bob_client = make_client(), make_client()

    print("1. Signup + verify two users")
    alice = signup_and_verify(alice_client, f"alice-{tag}@example.com")
    bob = signup_and_verify(bob_client, f"bob-{tag}@example.com")

    print("2. Alice chats about attention")
    chat(alice_client, ALICE_MSGS)
    print("3. Bob chats about attention/KV-cache")
    chat(bob_client, BOB_MSGS)

    print("4. Waiting for background snapshots + profiles")
    ok_a = wait_for_profile(alice["id"])
    ok_b = wait_for_profile(bob["id"])
    if not (ok_a and ok_b):
        print("FAIL: profiles not built (alice=%s bob=%s)" % (ok_a, ok_b))
        return 1

    print("5. Running matcher")
    from app.core.db import db_session
    from app.workers.matcher import run_matcher
    db = db_session()
    created = run_matcher(db)
    db.close()
    pair_ids = {alice["id"], bob["id"]}
    import json as _json
    ev = next((e for e in created if set(_json.loads(e.user_ids)) == pair_ids), None)
    if ev is None:
        # maybe proposed in an earlier run of this script's matcher
        matches = alice_client.get("/matches").json()
        if not matches:
            print("FAIL: matcher proposed nothing for the pair")
            return 1
        match_id = matches[0]["id"]
    else:
        match_id = ev.id
    print(f"   proposed match {match_id}")

    print("6. Identity must be hidden pre-accept")
    proposal = alice_client.get("/matches").json()[0]
    payload = _json.dumps(proposal)
    assert bob["handle"] not in payload, "identity leaked in proposal!"
    print(f"   shared topics: {proposal['shared_topics']}")

    print("7. Double accept")
    alice_client.post(f"/matches/{match_id}/respond", json={"action": "accept"}).raise_for_status()
    out = bob_client.post(f"/matches/{match_id}/respond", json={"action": "accept"}).json()
    room_id = out["room_id"]
    assert room_id, "no room created"
    assert out["their_handle"] == alice["handle"]

    print("8. Room + facilitator intro")
    msgs = bob_client.get(f"/rooms/{room_id}/messages").json()
    assert msgs and msgs[0]["is_ai"], "no facilitator intro"
    print("   --- intro ---")
    print("   " + msgs[0]["content"][:400].replace("\n", "\n   "))

    print("\nMVP SMOKE: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
