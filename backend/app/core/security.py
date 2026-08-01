"""Password hashing (argon2id) and opaque session tokens (A1)."""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

_ph = PasswordHasher(time_cost=3, memory_cost=64 * 1024, parallelism=2)

SESSION_TTL_DAYS = 30


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _ph.verify(password_hash, password)
    except VerifyMismatchError:
        return False
    except Exception:
        return False


def new_session_token() -> tuple[str, str]:
    """Return (raw_token_for_cookie, sha256_hash_for_db)."""
    raw = secrets.token_urlsafe(32)
    return raw, hash_token(raw)


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def session_expiry() -> str:
    return (datetime.now(timezone.utc) + timedelta(days=SESSION_TTL_DAYS)).isoformat()


def verification_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


_ADJECTIVES = [
    "curious", "quiet", "bright", "gentle", "steady", "amber", "mellow",
    "wandering", "silent", "coral", "rustic", "velvet", "bold", "lively",
    "calm", "swift", "clever", "sunny", "misty", "cobalt",
]
_NOUNS = [
    "heron", "otter", "falcon", "lynx", "crane", "finch", "ibis", "tern",
    "plum", "sparrow", "moth", "cedar", "willow", "comet", "ember", "delta",
    "harbor", "meadow", "summit", "reef",
]


def generate_handle() -> str:
    adj = secrets.choice(_ADJECTIVES)
    noun = secrets.choice(_NOUNS)
    return f"{adj}-{noun}-{secrets.randbelow(90) + 10}"
