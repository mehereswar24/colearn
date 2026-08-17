import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_tmpdir = tempfile.mkdtemp(prefix="colearn-test-")
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_tmpdir) / 'test.db'}"


@pytest.fixture()
def db():
    from app.core.db import create_all, db_session, get_engine

    create_all()
    session = db_session()
    yield session
    session.close()
    # wipe between tests
    from app.core.db import Base
    Base.metadata.drop_all(get_engine())


@pytest.fixture()
def client(db, monkeypatch):
    """TestClient with all LLM/embedding calls stubbed out."""
    from fastapi.testclient import TestClient

    import numpy as np

    from app.core.ratelimit import limiter
    from app.services import facilitator, tutor

    limiter.reset()

    monkeypatch.setattr(tutor, "stream_reply",
                        lambda _db, _s: iter(["Hello ", "student!"]))
    monkeypatch.setattr(tutor, "maybe_title", lambda *a, **k: None)
    monkeypatch.setattr(tutor, "maybe_summarize", lambda *a, **k: None)
    monkeypatch.setattr(tutor, "snapshot_due", lambda *a, **k: False)
    monkeypatch.setattr(facilitator, "compose_intro",
                        lambda _db, _room: "Welcome to your study room!")
    monkeypatch.setattr(facilitator, "compose_answer",
                        lambda _db, _room: "AI answer.")

    from app.main import app
    with TestClient(app) as tc:
        yield tc


def make_user(client, email="a@example.com", password="hunter2secret"):
    """Create an account and return an authenticated session.

    Signup deliberately returns no session and no `me` payload — doing so was
    an account-enumeration oracle, since the response shape differed for an
    email that already existed. So the helper logs in afterwards, which is
    also what the real client does.
    """
    r = client.post("/api/v1/auth/signup", json={"email": email, "password": password})
    assert r.status_code == 201, r.text
    assert "me" not in r.json(), "signup must not leak an account payload"

    r = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.json()
