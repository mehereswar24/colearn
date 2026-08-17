"""Tests for the hardening round: verification brute-force, rate-limiter
bookkeeping, session-write throttling, and the production config guard.

Each of these guards something that failed *silently* — a burned code that was
never burned, a limiter dict that only grew, a write on every request — so the
tests assert the mechanism, not just the happy path.
"""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select


def _code_for(db, email):
    """Return (user_id, code) as plain values.

    Deliberately not the ORM objects: these tests expire and delete the row
    under test, so a live instance would re-query (or fail) on attribute access.
    """
    from app.models import User, VerificationCode
    user = db.scalar(select(User).where(User.email == email))
    return user.id, db.get(VerificationCode, user.id).code


# ── verification codes ───────────────────────────────────────────────────────

def test_wrong_codes_burn_the_code(client, db):
    """A 6-digit code must not survive unlimited guesses.

    The per-IP limit shapes traffic only; rotating source addresses defeats it,
    so the counter has to live on the account.
    """
    from app.core.config import get_settings
    from app.models import VerificationCode

    from tests.conftest import make_user

    make_user(client, "burn@example.com")
    uid, code = _code_for(db, "burn@example.com")
    limit = get_settings().verification_max_attempts

    wrong = "000000" if code != "000000" else "111111"
    for attempt in range(1, limit):
        r = client.post("/api/v1/auth/verify",
                        json={"email": "burn@example.com", "code": wrong})
        assert r.status_code == 400, r.text
        db.expire_all()
        assert db.get(VerificationCode, uid).attempts == attempt

    r = client.post("/api/v1/auth/verify",
                    json={"email": "burn@example.com", "code": wrong})
    assert r.status_code == 429
    db.expire_all()
    assert db.get(VerificationCode, uid) is None

    # The real code is gone too — a burned code cannot be redeemed afterwards.
    r = client.post("/api/v1/auth/verify",
                    json={"email": "burn@example.com", "code": code})
    assert r.status_code == 400
    assert client.get("/api/v1/auth/me").json()["email_verified"] is False


def test_resend_resets_the_attempt_counter(client, db):
    from app.models import VerificationCode

    from tests.conftest import make_user

    make_user(client, "reset@example.com")
    uid, code = _code_for(db, "reset@example.com")

    wrong = "000000" if code != "000000" else "111111"
    client.post("/api/v1/auth/verify",
                json={"email": "reset@example.com", "code": wrong})
    db.expire_all()
    assert db.get(VerificationCode, uid).attempts == 1

    client.post("/api/v1/auth/resend", json={"email": "reset@example.com"})
    db.expire_all()
    fresh = db.get(VerificationCode, uid)
    assert fresh.attempts == 0
    fresh_code = fresh.code

    r = client.post("/api/v1/auth/verify",
                    json={"email": "reset@example.com", "code": fresh_code})
    assert r.status_code == 200


def test_expired_code_is_rejected_without_consuming_attempts(client, db):
    from app.models import VerificationCode

    from tests.conftest import make_user

    make_user(client, "stale@example.com")
    uid, code = _code_for(db, "stale@example.com")
    row = db.get(VerificationCode, uid)
    row.expires_at = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    db.commit()

    r = client.post("/api/v1/auth/verify",
                    json={"email": "stale@example.com", "code": code})
    assert r.status_code == 400
    db.expire_all()
    assert db.get(VerificationCode, uid).attempts == 0


# ── rate limiter ─────────────────────────────────────────────────────────────

@pytest.fixture()
def clock(monkeypatch):
    """Drive the limiter from a fake monotonic clock."""
    import app.core.ratelimit as rl

    t = [1_000.0]
    monkeypatch.setattr(rl.time, "monotonic", lambda: t[0])
    return t


def test_limiter_reclaims_drained_keys(clock):
    """Keys embed caller-supplied input (the login key holds an email), so a
    dict that only grows is a memory-exhaustion vector."""
    import app.core.ratelimit as rl

    limiter = rl.RateLimiter()
    for i in range(50):
        limiter.check(f"login:1.2.3.4:{i}@example.com", 5, 60)
    assert limiter.tracked_keys == 50

    # Past every window and past the sweep interval: the next check reclaims.
    clock[0] += 200
    limiter.check("someone-else", 5, 60)
    assert limiter.tracked_keys == 1


def test_limiter_does_not_reclaim_keys_that_still_count(clock):
    import app.core.ratelimit as rl

    limiter = rl.RateLimiter()
    for i in range(10):
        limiter.check(f"k{i}", 5, 3600)

    clock[0] += 120  # sweep runs, but no window has drained
    limiter.check("k-new", 5, 3600)
    assert limiter.tracked_keys == 11


def test_limiter_caps_total_keys(clock, monkeypatch):
    import app.core.ratelimit as rl

    monkeypatch.setattr(rl, "MAX_TRACKED_KEYS", 20)
    limiter = rl.RateLimiter()
    for i in range(200):
        limiter.check(f"k{i}", 5, 3600)
    assert limiter.tracked_keys <= 20


def test_blocked_key_survives_the_sweep(clock):
    """Being rate-limited must expire with the window, not with the cache."""
    import app.core.ratelimit as rl

    limiter = rl.RateLimiter()
    for _ in range(3):
        limiter.check("victim", 3, 3600)
    with pytest.raises(rl.HTTPException):
        limiter.check("victim", 3, 3600)

    # Traffic on short-lived keys drains and gets swept; the block holds.
    for i in range(100):
        limiter.check(f"noise{i}", 5, 1)
    clock[0] += 120
    limiter.check("bystander", 5, 60)
    assert limiter.tracked_keys == 2  # victim + bystander

    with pytest.raises(rl.HTTPException):
        limiter.check("victim", 3, 3600)

    # ...and it does lift once the window has actually passed.
    clock[0] += 3600
    limiter.check("victim", 3, 3600)


def test_multiprocess_warning(monkeypatch, caplog):
    from app.core.ratelimit import warn_if_multiprocess

    monkeypatch.setenv("WEB_CONCURRENCY", "4")
    with caplog.at_level("WARNING", logger="colearn"):
        warn_if_multiprocess()
    assert "multiplied by 4" in caplog.text

    caplog.clear()
    monkeypatch.setenv("WEB_CONCURRENCY", "1")
    with caplog.at_level("WARNING", logger="colearn"):
        warn_if_multiprocess()
    assert caplog.text == ""


# ── session write throttling ─────────────────────────────────────────────────

def test_last_seen_is_not_written_on_every_request(client, db):
    """This write used to sit in the hot path of every authenticated request —
    on SQLite, where writers serialise, that was the throughput ceiling."""
    from app.api.deps import LAST_SEEN_REFRESH_SECONDS
    from app.models import AuthSession

    from tests.conftest import make_user

    make_user(client, "hot@example.com")
    sess = db.scalars(select(AuthSession)).one()
    first = sess.last_seen_at

    for _ in range(5):
        assert client.get("/api/v1/auth/me").status_code == 200
    db.expire_all()
    assert db.scalars(select(AuthSession)).one().last_seen_at == first

    # Once the stored value is stale, the next request does refresh it.
    stale = (datetime.now(timezone.utc)
             - timedelta(seconds=LAST_SEEN_REFRESH_SECONDS + 60)).isoformat()
    sess = db.scalars(select(AuthSession)).one()
    sess.last_seen_at = stale
    db.commit()

    client.get("/api/v1/auth/me")
    db.expire_all()
    assert db.scalars(select(AuthSession)).one().last_seen_at > stale


# ── production config guard ──────────────────────────────────────────────────

def test_dev_mode_off_refuses_placeholder_secret():
    from app.core.config import Settings, _assert_production_safe

    with pytest.raises(RuntimeError) as e:
        _assert_production_safe(Settings(dev_mode=False))
    assert "secret_key" in str(e.value)
    assert "cookie_secure" in str(e.value)


def test_dev_mode_off_accepts_a_real_configuration():
    from app.core.config import Settings, _assert_production_safe

    _assert_production_safe(Settings(dev_mode=False, cookie_secure=True,
                                     secret_key="x" * 64))


def test_dev_mode_on_never_blocks_local_defaults():
    from app.core.config import Settings, _assert_production_safe

    _assert_production_safe(Settings())
