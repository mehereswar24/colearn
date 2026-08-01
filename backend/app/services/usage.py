"""Per-user daily LLM token budget (B3). Rough estimate: 1 token ≈ 4 chars."""
from datetime import datetime, timezone

from sqlalchemy.orm import Session as DbSession

from app.core.config import get_settings
from app.models import LlmUsage

BUDGET_NOTICE = ("You've reached today's AI budget on CoLearn. It resets at "
                 "midnight UTC — until then you can still read everything, "
                 "chat in rooms, and review your flashcards.")


def est_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def get_usage(db: DbSession, user_id: str) -> LlmUsage:
    usage = db.get(LlmUsage, (user_id, _today()))
    if usage is None:
        usage = LlmUsage(user_id=user_id, day=_today(), tokens=0)
        db.add(usage)
        db.commit()
    return usage


def over_budget(db: DbSession, user_id: str) -> bool:
    return get_usage(db, user_id).tokens >= get_settings().token_budget_daily


def add_usage(db: DbSession, user_id: str, *texts: str) -> None:
    usage = get_usage(db, user_id)
    usage.tokens += sum(est_tokens(t) for t in texts if t)
    db.commit()
